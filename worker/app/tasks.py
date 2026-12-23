from __future__ import annotations

from collections import deque
import json
import functools
import math
import os
import queue
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import logging
import sys
import uuid
from pathlib import Path
from typing import Dict, Optional
from redis import Redis

from shared.subprocess_utils import ffmpeg_input_security_args, hidden_process_kwargs
from shared.concurrency import (
    AdaptiveConcurrencyGate,
    JobCancellationRequested,
    configured_worker_concurrency,
)

from .celery_app import celery_app
from .constants import (
    CPU_FALLBACK, CPU_ENCODERS, HW_ENCODERS,
    LIBAOM_AV1, SVT_AV1, LIBX264, LIBX265,
    AMF_ENCODERS, MF_ENCODERS, QSV_ENCODERS, VAAPI_ENCODERS,
    VIDEOTOOLBOX_ENCODERS,
)
from .utils import ffprobe_info, calc_bitrates
from .auto_resolution import choose_auto_resolution
from .hw_detect import get_hw_info, map_codec_to_hw, choose_best_codec, refresh_hw_info
from .ffmpeg_helpers import (
    COLOR_METADATA_OPTIONS,
    cpu_filter_chain,
    ffmpeg_rejected_color_metadata,
    remove_option_pairs,
    replace_bitrate_args,
)
from .media_metadata import is_hdr_metadata
from .startup_tests import run_startup_tests
from .progress import parse_ffmpeg_out_time, parse_time_string
from .qsv_filters import (
    hardware_input_pixel_format,
    hardware_profile_flags,
    qsv_hardware_decode_supported,
    qsv_input_filter,
    qsv_scaled_dimensions,
    qsv_vpp_filter,
    source_is_10bit,
    source_color_metadata_args,
)

logger = logging.getLogger(__name__)

REDIS = None
_REDIS_PID: int | None = None
_REDIS_LOCK = threading.RLock()
# Cache encoder test results to avoid slow init tests on every job
ENCODER_TEST_CACHE: Dict[str, bool] = {}
_ENCODER_TEST_CACHE_LOCK = threading.RLock()
_AV1_CUVID_PROBE_CACHE: dict[str, bool] = {}
_AV1_CUVID_PROBE_LOCK = threading.RLock()
_LAST_PUBLISH_WARNING_TS = 0.0
_ENCODE_GATE: AdaptiveConcurrencyGate | None = None


def _reset_task_locks_after_fork() -> None:
    """Recreate process-local locks and drop inherited Redis socket after fork."""
    global _ENCODER_TEST_CACHE_LOCK, _REDIS_LOCK, _AV1_CUVID_PROBE_LOCK, REDIS, _REDIS_PID
    _ENCODER_TEST_CACHE_LOCK = threading.RLock()
    _REDIS_LOCK = threading.RLock()
    _AV1_CUVID_PROBE_LOCK = threading.RLock()
    REDIS = None
    _REDIS_PID = None


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_reset_task_locks_after_fork)

_PROGRESS_KEYS = frozenset({
    "frame", "fps", "stream_0_0_q", "bitrate", "total_size",
    "out_time_us", "out_time_ms", "out_time", "dup_frames",
    "drop_frames", "speed", "progress",
})

_COMPATIBLE_MP4_AUDIO = frozenset({"aac", "mp3", "alac"})
_COMPATIBLE_MKV_AUDIO = frozenset({"aac", "opus", "mp3", "vorbis", "flac", "ac3", "eac3"})
_COMPATIBLE_AUDIO_ONLY = {
    ".m4a": frozenset({"aac", "alac"}),
    ".mp3": frozenset({"mp3"}),
    ".opus": frozenset({"opus"}),
    ".ogg": frozenset({"opus", "vorbis"}),
    ".flac": frozenset({"flac"}),
}

_CUDA_H264_PIX_FMTS = frozenset({"yuv420p", "yuvj420p", "nv12"})
_CUDA_HEVC_PIX_FMTS = frozenset({"yuv420p", "yuvj420p", "nv12", "yuv420p10le", "p010le"})

_ERROR_HINTS: tuple[tuple[str, str], ...] = (
    ("no space left", "Disk is full — free space on the output/temp drive and retry."),
    ("openencodesessionex", "NVIDIA NVENC session limit reached — lower worker concurrency or close other GPU encoders."),
    ("not divisible by 2", "Output dimensions must be even (divisible by 2) for this codec."),
    ("invalid data found", "Input file appears corrupt or contains an unreadable stream."),
)


def friendly_ffmpeg_error_hint(stderr_lines: list[str] | deque[str] | tuple[str, ...]) -> str | None:
    """Map common FFmpeg failure signatures to concise user-facing hints."""
    joined = "\n".join(str(line) for line in stderr_lines).lower()
    for needle, hint in _ERROR_HINTS:
        if needle in joined:
            return hint
    return None


def _strip_profile_flag(flags: list[str]) -> list[str]:
    return remove_option_pairs(flags, frozenset({"-profile:v"}))


def _set_profile_flag(flags: list[str], profile: str) -> list[str]:
    return [*_strip_profile_flag(flags), "-profile:v", profile]


def container_mux_overhead(output_path: str, fast_mp4_finalize: bool = False) -> float:
    """Return fractional container overhead allowance for target-size math."""
    lower = str(output_path).lower()
    if lower.endswith(".mp4"):
        return 0.04 if fast_mp4_finalize else 0.025
    return 0.02


def compute_initial_vbv_and_safety(
    actual_encoder: str,
    bitrate_mode: bool,
) -> tuple[float, float, float]:
    """Return ``(maxrate_mult, bufsize_mult, bitrate_safety)`` for pass 1.

    1-pass hardware VBR encoders routinely overshoot ``-b:v`` by 1–7% when
    given loose ``1.5x/2.5x`` VBV headroom, triggering full retries that double
    encode time. Empirically tuned across real AV1 ShadowPlay clips and
    synthetic 1080p60/720p60 clips on both Turing (RTX 4000) and Blackwell
    (RTX 5070 Ti): ``(1.10, 1.50, 0.95)`` achieved 0/18 overshoots (down from
    12/18) while filling ~92–99% of target.
    """
    is_hw = str(actual_encoder or "").endswith(
        ("_nvenc", "_qsv", "_vaapi", "_amf", "_mf", "_videotoolbox")
    )
    if is_hw and not bitrate_mode:
        return 1.10, 1.50, 0.95
    return 1.50, 2.50, 1.00


def compute_retry_vbv_multipliers(
    retry_idx: int,
    maxrate_mult: float,
    bufsize_mult: float,
) -> tuple[float, float]:
    """Tighten VBV ceilings progressively on target-size retries."""
    if retry_idx <= 1:
        return min(float(maxrate_mult), 1.05), min(float(bufsize_mult), 1.25)
    return min(float(maxrate_mult), 1.00), min(float(bufsize_mult), 1.15)


def compute_effective_audio_budget(
    requested_audio_kbps: int,
    audio_codec: str | None,
    has_audio: bool,
    *,
    target_size_mb: float,
    duration_s: float,
    bitrate_mode: bool,
    mux_overhead: float = 0.025,
    fixed_overhead_bytes: int = 65536,
    min_video_kbps: float = 48.0,
) -> tuple[int, bool]:
    """Return ``(effective_audio_kbps, force_mono)`` before video bitrate math."""
    if not has_audio or not audio_codec or str(audio_codec).lower() == "none":
        return 0, False
    req = max(32, int(requested_audio_kbps or 128))
    if bitrate_mode or duration_s <= 0 or target_size_mb <= 0:
        return req, req <= 48

    target_bytes = float(target_size_mb) * 1024.0 * 1024.0
    usable_bytes = max(0.0, target_bytes * (1.0 - max(0.0, mux_overhead)) - max(0, fixed_overhead_bytes))
    total_kbps = (usable_bytes * 8.0) / (duration_s * 1000.0)
    if total_kbps <= 0:
        return 32, True

    candidates = [req]
    for step in (128, 96, 64, 48, 32):
        if step < req and step not in candidates:
            candidates.append(step)

    chosen = candidates[-1]
    for cand in candidates:
        if cand <= total_kbps * 0.25 and (total_kbps - cand) >= min_video_kbps:
            chosen = cand
            break
    else:
        for cand in candidates:
            if (total_kbps - cand) >= min_video_kbps:
                chosen = cand
                break
    return chosen, chosen <= 48


def compute_gop_size(fps: float | None) -> int:
    """Return a balanced ~5s GOP clamped to [60, 300] frames."""
    eff_fps = float(fps) if fps and math.isfinite(float(fps)) and float(fps) > 0 else 30.0
    return min(max(int(round(eff_fps * 5.0)), 60), 300)


def compute_cpu_threads(active_jobs: int = 1) -> int:
    logical = os.cpu_count() or 2
    divisor = max(1, int(active_jobs))
    return max(2, logical // divisor)


def build_audio_only_command(
    input_path: str,
    output_path: str,
    audio_temp_path: str,
    audio_codec: str,
    audio_bitrate_kbps: int,
    *,
    input_opts: list[str] | None = None,
    duration_opts: list[str] | None = None,
    target_size_mb: float | None = None,
    duration_s: float = 0.0,
    bitrate_mode: bool = False,
) -> tuple[list[str], str, int]:
    """Build a safe audio-only extraction FFmpeg command with no dangling flags."""
    ext = Path(output_path).suffix.lower()
    a_codec = "aac" if ext == ".m4a" else (audio_codec if audio_codec and audio_codec != "none" else "aac")
    eff_kbps = max(32, int(audio_bitrate_kbps or 128))
    if not bitrate_mode and target_size_mb and target_size_mb > 0 and duration_s > 0:
        cap_kbps = max(32, int((float(target_size_mb) * 8192.0 * 0.96) / duration_s))
        eff_kbps = min(eff_kbps, cap_kbps)
    cmd = [
        "ffmpeg", "-hide_banner", "-y",
        *(input_opts or []),
        *ffmpeg_input_security_args(),
        "-i", input_path,
        *(duration_opts or []),
        "-vn",
        "-c:a", a_codec,
        "-b:a", f"{eff_kbps}k",
    ]
    if ext == ".m4a":
        cmd += ["-movflags", "+faststart"]
    cmd += ["-progress", "pipe:2", audio_temp_path]
    return cmd, a_codec, eff_kbps


def build_encoder_preset_and_rc_flags(
    actual_encoder: str,
    preset_val: str,
    tune_val: str,
    *,
    bitrate_mode: bool,
    svt_preset_map: dict[str, str],
    aom_cpu_used_map: dict[str, str],
    svtav1_params: list[str],
    fps: float | None = None,
    cpu_threads: int | None = None,
) -> tuple[list[str], list[str], bool]:
    """Return ``(preset_flags, tune_flags, use_two_pass)`` without CRF/CQ conflicts.

    In target-size mode (``not bitrate_mode``), ``extraquality`` maps strictly
    to highest-efficiency rate-controlled flags — never ``-crf``, ``-cq:v``, or
    a duplicate ``-b:v 0``.
    """
    p = (preset_val or "p4").lower()
    t = (tune_val or "hq").lower()
    gop = ["-g", str(compute_gop_size(fps))]
    preset_flags: list[str] = []
    tune_flags: list[str] = []
    use_two_pass = False

    if actual_encoder.endswith("_nvenc"):
        if p == "extraquality" and not bitrate_mode:
            preset_flags = [
                "-preset", "p7",
                "-rc", "vbr",
                "-multipass", "fullres",
                "-rc-lookahead", "32",
                "-spatial-aq", "1",
                "-temporal-aq", "1",
                "-aq-strength", "8",
                *gop,
            ]
            tune_flags = ["-tune", "hq"]
        else:
            eff_p = "p6" if (p == "extraquality" and bitrate_mode) else p
            if eff_p in {"p6", "p7"}:
                preset_flags = [
                    "-preset", eff_p,
                    "-rc", "vbr",
                    "-multipass", "fullres",
                    "-rc-lookahead", "32",
                    "-spatial-aq", "1",
                    "-temporal-aq", "1",
                    "-aq-strength", "8",
                    *gop,
                ]
            elif eff_p == "p5":
                preset_flags = [
                    "-preset", eff_p,
                    "-rc", "vbr",
                    "-multipass", "qres",
                    "-rc-lookahead", "16",
                    "-spatial-aq", "1",
                    "-temporal-aq", "1",
                    "-aq-strength", "8",
                    *gop,
                ]
            elif eff_p in {"p3", "p4"}:
                # Default/balanced presets stay fast (matching v142 throughput)
                # without heavy lookahead, multipass, or temporal-AQ overhead.
                preset_flags = [
                    "-preset", eff_p,
                    "-rc", "vbr",
                    "-multipass", "disabled",
                    "-spatial-aq", "1",
                    *gop,
                ]
            else:
                # p1/p2 prioritize maximum encoding speed.
                preset_flags = [
                    "-preset", eff_p,
                    "-rc", "vbr",
                    "-multipass", "disabled",
                    *gop,
                ]
            tune_flags = ["-tune", t]
    elif actual_encoder in QSV_ENCODERS:
        qsv_preset_map = {
            "p1": "veryfast", "p2": "faster", "p3": "fast",
            "p4": "medium", "p5": "slow", "p6": "slower", "p7": "veryslow",
        }
        qsv_preset = "slow" if (p == "extraquality" and not bitrate_mode) else qsv_preset_map.get(p, "medium")
        preset_flags = ["-preset", qsv_preset]
        if p in {"p5", "p6", "p7", "extraquality"}:
            preset_flags.extend(["-extbrc", "1"])
        preset_flags.extend(gop)
    elif actual_encoder in VAAPI_ENCODERS:
        preset_flags = ["-rc_mode", "VBR", *gop]
    elif actual_encoder in AMF_ENCODERS:
        amf_quality = (
            "speed" if p in {"p1", "p2"}
            else ("balanced" if p in {"p3", "p4"} else "quality")
        )
        preset_flags = ["-quality", amf_quality, "-rc", "vbr_peak", "-vbaq", "1", *gop]
    elif actual_encoder in (MF_ENCODERS | VIDEOTOOLBOX_ENCODERS):
        preset_flags = [*gop]
    elif actual_encoder in ("libx264", "libx265"):
        cpu_preset_map = {
            "p1": "ultrafast", "p2": "superfast", "p3": "veryfast",
            "p4": "faster", "p5": "fast", "p6": "medium", "p7": "slow",
        }
        cpu_preset = "slower" if (p == "extraquality" and not bitrate_mode) else cpu_preset_map.get(p, "medium")
        threads = cpu_threads if cpu_threads is not None else compute_cpu_threads()
        preset_flags = ["-preset", cpu_preset, "-threads", str(threads), *gop]
        if actual_encoder == "libx264":
            tune_flags = ["-tune", "film"]
        use_two_pass = not bitrate_mode
    elif actual_encoder == SVT_AV1:
        svt_preset = "4" if (p == "extraquality" and not bitrate_mode) else svt_preset_map.get(p, "8")
        threads = cpu_threads if cpu_threads is not None else compute_cpu_threads()
        preset_flags = ["-preset", svt_preset, "-threads", str(threads), *gop, *svtav1_params]
    elif actual_encoder == "libaom-av1":
        cpu_used = "0" if (p == "extraquality" and not bitrate_mode) else aom_cpu_used_map.get(p, "4")
        preset_flags = ["-cpu-used", cpu_used, "-row-mt", "1", *gop]

    return preset_flags, tune_flags, use_two_pass


def cuda_decode_allowed(in_codec: str | None, pix_fmt: str | None, rot_deg: int) -> bool:
    """Gate CUDA HW decode on upright sources with supported pixel formats."""
    if rot_deg % 360 != 0:
        return False
    pf = str(pix_fmt or "").strip().lower()
    if in_codec == "h264":
        return pf in _CUDA_H264_PIX_FMTS
    if in_codec == "hevc":
        return pf in _CUDA_HEVC_PIX_FMTS
    return False


def _resolve_cuda_scale_filter(filters_inventory: str) -> str | None:
    """Prefer ``scale_cuda``; fall back to ``scale_npp`` only if ``scale_cuda`` is absent."""
    text = str(filters_inventory or "")
    if "scale_cuda" in text:
        return "scale_cuda"
    if "scale_npp" in text:
        return "scale_npp"
    return None


def _build_two_pass_commands(
    base_cmd: list[str],
    passlog_prefix: str,
    encoder: str,
    output_path: str,
) -> tuple[list[str], list[str]]:
    """Construct pass-1 and pass-2 FFmpeg commands for libx264/libx265."""
    # Strip trailing ['-progress', 'pipe:2', output_path] and audio/container tail
    strip_flags = {"-progress", "-movflags", "-tag:v", "-c:a", "-b:a", "-ac", "-ar", "-an"}
    pass1: list[str] = []
    i = 0
    end = len(base_cmd) - 1  # omit output_path
    while i < end:
        tok = base_cmd[i]
        if tok == "-an":
            i += 1
            continue
        if tok in strip_flags and i + 1 < end:
            i += 2
            continue
        pass1.append(tok)
        i += 1
    if encoder == LIBX265:
        stats_path = f"{passlog_prefix}.log".replace("\\", "/").replace(":", "\\:")
        pass1 += ["-x265-params", f"pass=1:stats={stats_path}", "-an", "-f", "null", os.devnull]
    else:
        pass1 += ["-pass", "1", "-passlogfile", passlog_prefix, "-an", "-f", "null", os.devnull]

    pass2 = list(base_cmd[:-1])
    if encoder == LIBX265:
        stats_path = f"{passlog_prefix}.log".replace("\\", "/").replace(":", "\\:")
        pass2 += ["-x265-params", f"pass=2:stats={stats_path}", output_path]
    else:
        pass2 += ["-pass", "2", "-passlogfile", passlog_prefix, output_path]
    return pass1, pass2


def _cleanup_passlog_files(passlog_prefix: str) -> None:
    prefix_path = Path(passlog_prefix)
    parent = prefix_path.parent
    stem = prefix_path.name
    try:
        for candidate in parent.glob(f"{stem}*"):
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass

_ENCODER_TELEMETRY_KEYS = (
    "requested_encoder",
    "resolved_encoder",
    "actual_encoder",
    "hardware_used",
    "hardware_type",
    "hardware_device",
    "render_device",
    "fallback_occurred",
    "fallback_stage",
    "fallback_reason",
    "decoder",
)


def replace_encoder_test_cache(cache: Dict[str, bool]) -> None:
    """Atomically replace the process-local probe snapshot."""
    with _ENCODER_TEST_CACHE_LOCK:
        ENCODER_TEST_CACHE.clear()
        ENCODER_TEST_CACHE.update(cache or {})


def encoder_test_cache_snapshot() -> Dict[str, bool]:
    with _ENCODER_TEST_CACHE_LOCK:
        return dict(ENCODER_TEST_CACHE)


def _encode_gate() -> AdaptiveConcurrencyGate:
    """Return the process/runtime-wide adaptive encode gate."""
    global _ENCODE_GATE
    if _ENCODE_GATE is not None:
        return _ENCODE_GATE
    configured = configured_worker_concurrency()
    local_runtime = os.getenv("LOCAL_RUNTIME", "").strip().lower() in {"1", "true", "yes", "on"}
    redis_client = None
    if not local_runtime:
        try:
            redis_client = _redis()
            redis_client.ping()
        except Exception as exc:
            logger.warning("adaptive concurrency: Redis gate unavailable; using process-local gate: %s", exc)
            redis_client = None
    _ENCODE_GATE = AdaptiveConcurrencyGate(configured, redis_client=redis_client)
    return _ENCODE_GATE


def effective_trim_duration(source_duration: float, start_time: str | None, end_time: str | None) -> float:
    """Return the duration used for target-size bitrate math after trimming."""
    source = float(source_duration or 0.0)
    if source <= 0 and not (start_time or end_time):
        return source
    start = parse_time_string(start_time) if start_time else 0.0
    end = parse_time_string(end_time) if end_time else source
    if not math.isfinite(start) or start < 0:
        raise ValueError('start time must be non-negative')
    if not math.isfinite(end) or end <= 0:
        raise ValueError('end time must be positive')
    if source > 0 and start >= source:
        raise ValueError('start time is beyond the input duration')
    if end <= start:
        raise ValueError('end time must be greater than start time')
    actual_end = min(end, source) if source > 0 else end
    return max(actual_end - start, 0.0)


def _format_ffmpeg_seconds(seconds: float) -> str:
    """Format a validated non-negative float as plain decimal seconds for FFmpeg."""
    formatted = f"{seconds:.6f}".rstrip("0").rstrip(".")
    return formatted or "0"


def build_trim_options(
    start_time: str | None,
    end_time: str | None,
) -> tuple[list[str], list[str], float | None, float | None]:
    """Validate and normalize ``start_time``/``end_time`` into FFmpeg trim flags.

    Returns ``(input_opts, duration_opts, start_sec, end_sec)`` using canonical
    decimal seconds so raw user strings are never forwarded directly to FFmpeg.
    """
    input_opts: list[str] = []
    duration_opts: list[str] = []
    start_sec: float | None = None
    end_sec: float | None = None

    if start_time:
        try:
            start_sec = parse_time_string(start_time)
            if not math.isfinite(start_sec) or start_sec < 0:
                raise ValueError("start time must be non-negative")
        except Exception as exc:
            raise RuntimeError(f"Invalid start time: {exc}") from exc
        input_opts = ["-ss", _format_ffmpeg_seconds(start_sec)]

    if end_time:
        try:
            end_sec = parse_time_string(end_time)
            if not math.isfinite(end_sec) or end_sec <= 0:
                raise ValueError("end time must be positive")
        except Exception as exc:
            raise RuntimeError(f"Invalid end time: {exc}") from exc

        if start_sec is not None:
            if end_sec <= start_sec:
                raise RuntimeError(
                    "Invalid trim range: end time must be greater than start time, and both must be non-negative"
                )
            duration_opts = ["-t", _format_ffmpeg_seconds(end_sec - start_sec)]
        else:
            duration_opts = ["-to", _format_ffmpeg_seconds(end_sec)]

    return input_opts, duration_opts, start_sec, end_sec


def mp4_video_tag_args(output_path: str, encoder: str) -> list[str]:
    """Use Apple's compatible HEVC sample-entry tag for MP4 outputs.

    ``hev1`` is a valid ISO-BMFF tag, but Apple/iOS playback commonly expects
    ``hvc1`` for HEVC in MP4. This does not change the encoded bitstream; it
    only makes the container metadata advertise the stream in the broadly
    compatible form. Other codecs and non-MP4 containers keep FFmpeg's
    default tag.
    """
    if str(output_path).lower().endswith('.mp4') and (
        encoder == 'libx265' or 'hevc' in str(encoder).lower()
    ):
        return ['-tag:v', 'hvc1']
    return []

# libsvtav1: SVT-AV1's LevelOfParallelism (``lp``) is a library tuning level,
# not a core count. Older releases forced ``lp=6`` for throughput, but that
# can overcommit small VMs and has caused encoder crashes. Let SVT choose a
# safe level by default; operators with a known-good host can opt in with
# ``SVTAV1_LP=0..6``.
def _svtav1_params() -> list[str]:
    value = os.getenv("SVTAV1_LP", "auto").strip().lower()
    if value in {"", "auto", "default"}:
        return []
    try:
        level = max(0, min(6, int(value)))
    except ValueError:
        logger.warning("Invalid SVTAV1_LP=%r; using SVT automatic parallelism", value)
        return []
    return ["-svtav1-params", f"lp={level}"]


def _cpu_fallback_for(
    encoder: str,
    available_cpu_encoders: set[str] | None = None,
) -> tuple[str, list[str]]:
    """Return (cpu_encoder, v_flags) to use when a hardware encoder fails.

    Uses CPU_FALLBACK from constants so AV1 falls back to SVT-AV1 (FFmpeg's
    ``libsvtav1`` token).  libaom-av1 is intentionally not an automatic
    fallback: if SVT-AV1 is absent, failing clearly is safer than silently
    turning a fast hardware request into a very slow encode.
    """
    fb = CPU_FALLBACK.get(encoder)
    if fb is None:
        # Bare codec name fallbacks
        if "h264" in encoder:
            fb = LIBX264
        elif "hevc" in encoder or "h265" in encoder:
            fb = LIBX265
        elif "av1" in encoder:
            fb = SVT_AV1
        else:
            fb = LIBX264
    if available_cpu_encoders is not None and fb not in available_cpu_encoders:
        if fb == SVT_AV1:
            raise RuntimeError(
                "SVT-AV1 is required for the CPU AV1 fallback, but this FFmpeg build "
                "does not expose libsvtav1"
            )
        logger.warning(
            "Configured CPU fallback %s for %s is not in the FFmpeg inventory",
            fb,
            encoder,
        )
    if fb == LIBX264:
        flags = ["-pix_fmt", "yuv420p", "-profile:v", "high"]
    else:
        flags = ["-pix_fmt", "yuv420p"]
    logger.debug("_cpu_fallback_for(%s) -> (%s, %s)", encoder, fb, flags)
    return fb, flags


def get_gpu_env():
    """
    Get environment with NVIDIA GPU variables and library paths for subprocess calls.
    Includes LD_LIBRARY_PATH locations needed for CUDA on WSL2 and NVIDIA toolkit.
    """
    # Keep jobs, detection, and startup probes on one environment builder.
    from .hw_detect import get_gpu_env as _get_gpu_env

    return _get_gpu_env()


def _is_hardware_encoder(encoder: str) -> bool:
    return encoder in HW_ENCODERS


def _encoder_display_label(encoder: str) -> str:
    """Return a truthful short label for worker log messages."""
    value = str(encoder or "").lower()
    if value.endswith("_qsv"):
        return "Intel Quick Sync"
    if value.endswith("_vaapi"):
        return "VAAPI hardware"
    if value.endswith("_nvenc"):
        return "NVIDIA NVENC"
    if value.endswith("_amf"):
        return "AMD AMF"
    if value.endswith("_mf"):
        return "Windows Media Foundation"
    if value.endswith("_videotoolbox"):
        return "Apple VideoToolbox"
    if value.startswith("lib"):
        return "CPU/software"
    return "software"



def _redis() -> Redis:
    global REDIS, _REDIS_PID
    pid = os.getpid()
    with _REDIS_LOCK:
        if REDIS is None or _REDIS_PID != pid:
            if os.getenv("LOCAL_RUNTIME", "").strip().lower() in {"1", "true", "yes", "on"}:
                from shared.local_runtime import get_sync_redis

                REDIS = get_sync_redis()
            else:
                REDIS = Redis.from_url(os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"), decode_responses=True)
            _REDIS_PID = pid
        return REDIS


def _publish(task_id: str, event: Dict) -> bool:
    global _LAST_PUBLISH_WARNING_TS
    event.setdefault("task_id", task_id)
    try:
        # Pub/Sub is intentionally transient, so mirror structured encoder
        # telemetry and job lifecycle state into the durable queue record
        # before publishing it. This keeps /api/queue/status fast (pure MGET)
        # and makes reconnect/status authoritative even for short encodes.
        kind = event.get("type")
        if kind == "telemetry":
            _persist_job_telemetry(task_id, event.get("telemetry") or {})
        elif kind in {"progress", "done", "error", "canceled"}:
            _persist_job_event(task_id, event)
        _redis().publish(f"progress:{task_id}", json.dumps(event))
        if os.getenv("LOCAL_RUNTIME", "").strip().lower() in {"1", "true", "yes", "on"}:
            from shared.local_runtime import record_worker_event

            record_worker_event(task_id, event)
        return True
    except Exception as exc:
        # Progress is best-effort. Redis can briefly restart or lose a pub/sub
        # connection; that must not turn a successful FFmpeg encode into a
        # failed job. The queue/status metadata remains the source of truth.
        now = time.monotonic()
        if now - _LAST_PUBLISH_WARNING_TS >= 10.0:
            _LAST_PUBLISH_WARNING_TS = now
            logger.warning("progress publish failed for %s: %s", task_id[:8], exc)
        return False


def _is_cancelled(task_id: str) -> bool:
    try:
        val = _redis().get(f"cancel:{task_id}")
        return str(val) == '1'
    except Exception:
        return False


def _persist_job_event(task_id: str, event: Dict) -> None:
    """Mirror progress and terminal lifecycle fields into Redis job:{task_id}."""
    kind = event.get("type")
    now = time.time()
    try:
        redis_client = _redis()
        raw = redis_client.get(f"job:{task_id}")
        if not raw:
            return
        job = json.loads(raw)
        if not isinstance(job, dict):
            return
        changed = False
        if kind == "progress":
            if job.get("state") in {"queued", "running", None}:
                job["state"] = "running"
                job.setdefault("started_at", now)
                if event.get("progress") is not None:
                    job["progress"] = float(event["progress"])
                if event.get("phase"):
                    job["phase"] = str(event["phase"])
                job["last_progress_update"] = now
                if event.get("eta_seconds") is not None:
                    try:
                        job["estimated_completion_time"] = now + max(0.0, float(event["eta_seconds"]))
                    except (TypeError, ValueError):
                        pass
                changed = True
        elif kind == "done":
            stats = event.get("stats") if isinstance(event.get("stats"), dict) else {}
            job["state"] = "completed"
            job["progress"] = 100.0
            job["phase"] = "done"
            job["completed_at"] = now
            job["last_progress_update"] = now
            if stats.get("output_path"):
                job["output_path"] = stats["output_path"]
            if stats.get("final_size_mb") is not None:
                job["final_size_mb"] = stats["final_size_mb"]
            for key in _ENCODER_TELEMETRY_KEYS:
                if stats.get(key) is not None:
                    job[key] = stats[key]
            changed = True
        elif kind == "error":
            job["state"] = "failed"
            job["phase"] = "done"
            job["completed_at"] = now
            job["last_progress_update"] = now
            if event.get("message"):
                job["error"] = str(event["message"])
            changed = True
        elif kind == "canceled":
            job["state"] = "canceled"
            job["phase"] = "canceled"
            job["completed_at"] = now
            job["last_progress_update"] = now
            job["error"] = None
            changed = True
        if changed:
            redis_client.setex(f"job:{task_id}", 86400, json.dumps(job))
    except Exception as exc:
        logger.debug("job event persistence failed for %s: %s", task_id[:8], exc)


def _persist_job_telemetry(task_id: str, telemetry: Dict) -> None:
    """Persist telemetry in the existing Redis job record when available."""
    updates = {
        key: telemetry.get(key)
        for key in _ENCODER_TELEMETRY_KEYS
        if telemetry.get(key) is not None
    }
    if not updates:
        return
    try:
        redis_client = _redis()
        raw = redis_client.get(f"job:{task_id}")
        if not raw:
            return
        job = json.loads(raw)
        if not isinstance(job, dict):
            return
        job.update(updates)
        redis_client.setex(f"job:{task_id}", 86400, json.dumps(job))
    except Exception as exc:
        # Celery metadata remains a second durable source; telemetry persistence
        # must never turn a successful encode into a failed task.
        logger.debug("job telemetry persistence failed for %s: %s", task_id[:8], exc)


def _check_cancelled(task_id: str, phase: str) -> None:
    """Raise the single cooperative cancellation signal used by a task."""
    if task_id != "?" and _is_cancelled(task_id):
        raise JobCancellationRequested(f"Job canceled during {phase}")


def _history_filename(job_id: str, input_path: str) -> str:
    """Recover the user-facing name from the UUID-prefixed staging path."""
    name = Path(input_path).name
    prefix = f"{job_id}_"
    if name.startswith(prefix) and len(name) > len(prefix):
        return name[len(prefix):]
    return name


def _force_stop_ffmpeg(proc: subprocess.Popen) -> None:
    """Hard-stop ffmpeg. libsvtav1 can keep CPU busy until SIGKILL if we only SIGTERM
    from a loop that was blocked on stderr; also kill the process group on POSIX when
    start_new_session was used."""
    if proc.poll() is not None:
        return
    try:
        proc.kill()
    except Exception:
        pass
    if sys.platform != "win32" and proc.pid:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass


def cleanup_transient_input(input_path: str | Path | None, transient_input: bool = False) -> None:
    """Remove an API-staged upload after its complete task lifecycle.

    Folder Watch and other path-based callers do not set ``transient_input``
    and therefore retain ownership of their source files. API uploads are
    temporary on every platform and are removed after success, retry/fallback,
    cancellation, or failure; the retention scheduler remains a crash-recovery
    backstop.
    """
    if not transient_input or input_path is None:
        return
    try:
        Path(input_path).unlink(missing_ok=True)
        logger.info("windows-temp: removed transient input %s", input_path)
    except OSError as exc:
        logger.warning("windows-temp: could not remove transient input %s: %s", input_path, exc)


def _cleanup_transient_input_after_task(func):
    """Guarantee source cleanup after success, retry exhaustion, or failure."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        input_path = kwargs.get("input_path")
        if input_path is None and len(args) >= 3:
            input_path = args[2]  # bound self, job_id, input_path
        transient_input = bool(kwargs.get("transient_input", False))
        task = args[0] if args else None
        task_id = getattr(getattr(task, "request", None), "id", "?")
        cancelled = lambda: task_id != "?" and _is_cancelled(task_id)
        gate = _encode_gate()
        lease = None
        try:
            _check_cancelled(task_id, "queued")
            lease = gate.acquire(cancelled=cancelled)
            _check_cancelled(task_id, "waiting_for_encode_slot")
            logger.info(
                "adaptive concurrency: acquired encode slot task_id=%s limit=%s",
                task_id,
                gate.current_limit(),
            )
            return func(*args, **kwargs)
        except JobCancellationRequested as exc:
            message = str(exc) or "Job canceled by user"
            _publish(task_id, {"type": "canceled", "message": message})
            try:
                task.update_state(
                    # Use a normal custom Celery state for an executing task.
                    # Celery treats REVOKED result payloads as exception data;
                    # writing our plain cancellation metadata there makes the
                    # Redis result impossible to decode and turns status into
                    # HTTP 500. Queued tasks may still be reported as REVOKED
                    # by Celery's control layer, but an acknowledged task has
                    # one explicit CANCELED terminal state.
                    state="CANCELED",
                    meta={"state": "canceled", "phase": "canceled", "detail": message},
                )
            except Exception:
                pass
            # Ignore prevents Celery from converting a cooperative user
            # cancellation into FAILURE after cleanup has completed.
            from celery.exceptions import Ignore

            raise Ignore() from exc
        finally:
            if lease is not None:
                gate.release(lease)
            cleanup_transient_input(input_path, transient_input)
    return wrapper


@celery_app.task(name="worker.worker.get_hardware_info")
def get_hardware_info_task(force_refresh: bool = False):
    """Return hardware acceleration info for the frontend."""
    hw = get_hw_info(force_refresh=bool(force_refresh)) or {}
    # Include preferred codec suggestion using startup test cache if available
    try:
        preferred = choose_best_codec(hw, encoder_test_cache=encoder_test_cache_snapshot())
        hw = dict(hw)  # copy
        hw["preferred"] = preferred
    except Exception:
        # Fall back to raw hw info
        pass
    return hw


@celery_app.task(name="worker.worker.run_hardware_tests")
def run_hardware_tests_task() -> dict:
    """Trigger encoder/decoder startup tests on demand and refresh cache.

    Returns a small summary with the number of cache entries updated.
    """
    try:
        _hw_info = refresh_hw_info()
        cache = run_startup_tests(_hw_info)
        replace_encoder_test_cache(cache)
        return {
            "status": "ok",
            "updated": len(cache),
            "hw_info": _hw_info,
            "probe_generation": _hw_info.get("probe_generation"),
        }
    except Exception as e:
        return {"status": "error", "error": str(e)}


@celery_app.task(name="worker.worker.compress_video", bind=True)
@_cleanup_transient_input_after_task
def compress_video(self, job_id: str, input_path: str, output_path: str, target_size_mb: float,
                   video_codec: str, audio_codec: str, audio_bitrate_kbps: int, preset: str, tune: str = "hq",
                   max_width: int = None, max_height: int = None, start_time: str = None, end_time: str = None,
                   force_hw_decode: bool = False, fast_mp4_finalize: bool = False,
                   auto_resolution: bool = False, min_auto_resolution: int = 240,
                   target_resolution: int | None = None, audio_only: bool = False,
                   target_video_bitrate_kbps: float | None = None,
                   max_output_fps: float | None = None,
                   transient_input: bool = False):
    task_id = self.request.id
    _check_cancelled(task_id, "queued")
    logger.info(
        "compress_video START task_id=%s job_id=%s codec=%s target_mb=%s preset=%s tune=%s "
        "audio=%s@%skbps container=%s audio_only=%s auto_res=%s max_wh=%s/%s "
        "target_res=%s fps_cap=%s force_hw_decode=%s fast_finalize=%s input=%s",
        task_id, job_id, video_codec, target_size_mb, preset, tune,
        audio_codec, audio_bitrate_kbps,
        Path(output_path).suffix.lstrip("."), audio_only, auto_resolution,
        max_width, max_height, target_resolution, max_output_fps,
        force_hw_decode, fast_mp4_finalize, input_path,
    )

    def remove_cancelled_output() -> None:
        """Remove any partial first-pass output after a cancellation."""
        try:
            Path(output_path).unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove canceled partial output: %s", output_path)

    # Detect hardware acceleration
    _publish(task_id, {"type": "progress", "progress": 0.0, "phase": "probing"})
    _publish(task_id, {"type": "log", "message": "Initializing: detecting hardware…"})
    _check_cancelled(task_id, "detecting_hardware")
    hw_info = get_hw_info()
    _check_cancelled(task_id, "detecting_hardware")
    available_cpu_encoders = set(hw_info.get("available_cpu_encoders") or [])
    logger.debug(
        "compress_video hw_info: type=%s device=%s encoders=%s",
        hw_info.get("type"), hw_info.get("device"),
        list((hw_info.get("available_encoders") or {}).keys()),
    )
    _publish(self.request.id, {"type": "log", "message": f"Hardware: {hw_info['type'].upper()} acceleration detected"})
    
    # Probe
    _publish(task_id, {"type": "progress", "progress": 0.0, "phase": "probing"})
    _publish(task_id, {"type": "log", "message": "Initializing: probing input file…"})
    _check_cancelled(task_id, "probing_input")
    info = ffprobe_info(input_path, allow_audio_only=bool(audio_only))
    _check_cancelled(task_id, "probing_input")
    duration = info.get("duration", 0.0)
    if start_time or end_time:
        try:
            duration = effective_trim_duration(duration, start_time, end_time)
        except Exception as exc:
            raise RuntimeError(f"Invalid trim range: {exc}") from exc
        _publish(self.request.id, {"type": "log", "message": f"Target-size bitrate duration: {duration:.2f}s after trim"})
    logger.debug(
        "compress_video ffprobe: duration=%.2fs %sx%s v_kbps=%s a_kbps=%s fps=%s rotation=%s",
        duration, info.get("width"), info.get("height"),
        info.get("video_bitrate_kbps"), info.get("audio_bitrate_kbps"),
        info.get("video_fps"), info.get("rotation_degrees"),
    )
    bitrate_mode = target_video_bitrate_kbps is not None and float(target_video_bitrate_kbps) > 0
    mux_overhead = container_mux_overhead(output_path, fast_mp4_finalize=bool(fast_mp4_finalize))
    effective_audio_kbps, force_mono_audio = compute_effective_audio_budget(
        audio_bitrate_kbps,
        None if audio_only else audio_codec,
        bool(info.get("has_audio")),
        target_size_mb=target_size_mb,
        duration_s=duration,
        bitrate_mode=bitrate_mode,
        mux_overhead=mux_overhead,
    )
    if not audio_only and info.get("has_audio") and str(audio_codec).lower() != "none" and effective_audio_kbps < int(audio_bitrate_kbps or 128):
        _publish(self.request.id, {"type": "log", "message": (
            f"Audio bitrate adjusted: {int(audio_bitrate_kbps)} → {effective_audio_kbps} kbps to preserve video budget"
            + (" (downmixing to mono)" if force_mono_audio else "")
        )})
    if bitrate_mode:
        video_kbps = float(target_video_bitrate_kbps)
        total_kbps = video_kbps + float(effective_audio_kbps)
        _publish(self.request.id, {"type": "log", "message": f"Target video bitrate: {int(video_kbps)} kbps (fixed; not derived from file size)"})
    else:
        total_kbps, video_kbps = calc_bitrates(
            target_size_mb, duration, effective_audio_kbps,
            mux_overhead=mux_overhead,
        )
        source_video_kbps = info.get("video_bitrate_kbps")
        if source_video_kbps and float(source_video_kbps) > 0:
            source_cap = max(float(source_video_kbps) * 1.10, 500.0)
            if video_kbps > source_cap:
                _publish(self.request.id, {"type": "log", "message": (
                    f"Video bitrate capped: {int(video_kbps)} → {int(source_cap)} kbps (source ~{int(source_video_kbps)} kbps)"
                )})
                video_kbps = source_cap
    # Estimated size for progress / queue metadata when using fixed bitrate
    progress_target_mb = target_size_mb
    if bitrate_mode and duration > 0:
        progress_target_mb = max(0.01, (total_kbps * duration) / 8192.0)

    rot_deg = int(info.get("rotation_degrees") or 0)
    disp_w = info.get("display_width") or info.get("width")
    disp_h = info.get("display_height") or info.get("height")
    if rot_deg % 360 != 0:
        dar_note = ""
        if info.get("display_aspect_ratio"):
            dar_note = f" DAR {info.get('display_aspect_ratio')}."
        _publish(self.request.id, {"type": "log", "message": (
            f"Display rotation {rot_deg}° (coded {info.get('width')}×{info.get('height')}).{dar_note} "
            "Using software decode so FFmpeg can apply display orientation (GPU decode ignores this metadata)."
        )})

    # Bitrate controls (relaxed VBV peak / buffer so peaks don't choke)
    maxrate_mult = 1.5
    bufsize_mult = 2.5
    maxrate = int(video_kbps * maxrate_mult)
    bufsize = int(video_kbps * bufsize_mult)

    def abr_rate_control_args(enc: str, vb_override: float | None = None) -> list[str]:
        """Build rate-control + VBV args for target-bitrate encodes."""
        vb = max(48, int(vb_override if vb_override is not None else video_kbps))
        bvk = f"{vb}k"
        if enc == SVT_AV1:
            return ["-b:v", bvk]
        return [
            "-b:v", bvk,
            "-maxrate", f"{int(vb * maxrate_mult)}k",
            "-bufsize", f"{int(vb * bufsize_mult)}k",
        ]

    # Map requested codec to actual encoder and flags
    actual_encoder, v_flags, init_hw_flags = map_codec_to_hw(video_codec, hw_info)
    # Apply empirically tuned initial VBV ceiling + safety margin for 1-pass HW
    # target-size encodes so pass 1 lands just under target without retrying.
    maxrate_mult, bufsize_mult, rc_safety = compute_initial_vbv_and_safety(
        actual_encoder, bitrate_mode,
    )
    if (not bitrate_mode) and rc_safety < 1.0:
        video_kbps = max(48.0, float(video_kbps) * rc_safety)
    maxrate = int(video_kbps * maxrate_mult)
    bufsize = int(video_kbps * bufsize_mult)
    requested_encoder = video_codec
    resolved_encoder = actual_encoder
    fallback_occurred = False
    fallback_stage = "none"
    fallback_reason = None
    render_device = hw_info.get("vaapi_device") or hw_info.get("device")
    decoder_info = {
        "name": "software",
        "hardware_used": False,
        "hardware_type": None,
        "device": None,
    }
    encoder_telemetry = {
        "requested_encoder": requested_encoder,
        "resolved_encoder": resolved_encoder,
        "actual_encoder": None,
        "hardware_used": None,
        "hardware_type": hw_info.get("type"),
        "hardware_device": render_device,
        "render_device": render_device,
        "fallback_occurred": False,
        "fallback_stage": "none",
        "fallback_reason": None,
        "decoder": decoder_info,
    }

    def _telemetry_snapshot() -> dict:
        return {
            **encoder_telemetry,
            "decoder": dict(decoder_info),
        }

    def _publish_telemetry() -> None:
        _publish(task_id, {"type": "telemetry", "telemetry": _telemetry_snapshot()})

    def _update_task_state(state: str, meta: dict | None = None) -> None:
        state_meta = _telemetry_snapshot()
        if meta:
            state_meta.update(meta)
        self.update_state(state=state, meta=state_meta)

    # If hardware mapping already selected a CPU encoder, expose that as a
    # resolved fallback immediately. The actual encoder is known because no
    # hardware process will be attempted in this case.
    if (
        requested_encoder != resolved_encoder
        and _is_hardware_encoder(requested_encoder)
        and resolved_encoder in CPU_ENCODERS
    ):
        fallback_occurred = True
        fallback_stage = "hardware_detection"
        fallback_reason = "requested hardware encoder is unavailable on this worker"
        encoder_telemetry.update({
            "actual_encoder": resolved_encoder,
            "hardware_used": False,
            "fallback_occurred": True,
            "fallback_stage": fallback_stage,
            "fallback_reason": fallback_reason,
        })
    logger.info(
        "encoder selection task_id=%s requested=%s resolved=%s render_device=%s hardware=%s",
        task_id, requested_encoder, resolved_encoder, render_device,
        _is_hardware_encoder(resolved_encoder),
    )
    _publish(task_id, {"type": "log", "message": (
        f"Encoder request: {requested_encoder}; resolved: {resolved_encoder}; "
        f"device: {render_device or 'none'}"
    )})
    
    # Fallback to CPU only if startup tests explicitly marked encoder as unavailable.
    # If cache is empty (tests still running in background), attempt hardware and rely on runtime fallback below.
    original_encoder = actual_encoder
    if actual_encoder not in CPU_ENCODERS:
        test_cache = encoder_test_cache_snapshot()
        cache_key = f"{actual_encoder}:{':'.join(init_hw_flags)}"
        logger.debug(
            "startup-test cache lookup: key=%s present=%s value=%s",
            cache_key, cache_key in test_cache,
            test_cache.get(cache_key),
        )
        if cache_key in test_cache and not test_cache[cache_key]:
            fallback_occurred = True
            fallback_stage = "startup_probe"
            fallback_reason = "startup encoder probe failed"
            _publish(self.request.id, {"type": "log", "message": f"⚠️ {actual_encoder} marked unavailable by startup tests, falling back to CPU"})
            _publish(self.request.id, {"type": "log", "message": (
                "Note: The selected hardware encoder failed initialization during startup tests. "
                "This means hardware acceleration for this codec is unavailable on this system; "
                "the job will use a CPU encoder instead which is typically much slower and increases CPU usage. "
                "To enable hardware encoding, ensure drivers/libraries are installed and run 'System → Run encoder tests' in the UI to refresh results."
            )})
            actual_encoder, v_flags = _cpu_fallback_for(actual_encoder, available_cpu_encoders)
            init_hw_flags = []
            fallback_occurred = True
            fallback_stage = "startup_probe"
            fallback_reason = "startup encoder probe failed"
            encoder_telemetry.update({
                "actual_encoder": actual_encoder,
                "hardware_used": False,
                "fallback_occurred": True,
                "fallback_stage": fallback_stage,
                "fallback_reason": fallback_reason,
            })
            logger.info(
                "CPU fallback selected (startup-test cache): %s -> %s",
                original_encoder, actual_encoder,
            )
            _publish(self.request.id, {"type": "log", "message": f"Encoder: CPU ({actual_encoder})"})
    
    _publish(self.request.id, {"type": "log", "message": (
        f"Using encoder: {actual_encoder} (requested: {video_codec})"
        + (f"; fallback: {fallback_reason}" if fallback_occurred else "")
    )})
    if source_is_10bit(info) and original_encoder in QSV_ENCODERS | VAAPI_ENCODERS and actual_encoder in CPU_ENCODERS:
        _publish(self.request.id, {"type": "log", "message": (
            "10-bit source is using the CPU fallback's 8-bit compatibility path; "
            "HDR color tags are retained, but source precision is not"
        )})
    _publish(self.request.id, {"type": "log", "message": "Starting compression…"})
    if actual_encoder in CPU_ENCODERS and encoder_telemetry.get("actual_encoder") is None:
        encoder_telemetry.update({"actual_encoder": actual_encoder, "hardware_used": False})
    _publish_telemetry()
    # Mark task as started so queue shows running immediately
    try:
        _update_task_state("STARTED", {"progress": 0.0, "phase": "encoding"})
    except Exception:
        pass
    
    # Start timing from here (actual encoding, not initialization)
    start_ts = time.time()
    # Dynamic progress model parameters
    # Reserve more time for finalization when not using fragmented MP4
    is_mp4 = str(output_path).lower().endswith('.mp4')
    if is_mp4 and fast_mp4_finalize:
        encoding_portion = 0.985  # almost all progress goes to encoding
    elif is_mp4 and not fast_mp4_finalize:
        encoding_portion = 0.90   # leave more for moov/faststart move
    else:
        encoding_portion = 0.96   # mkv and others
    finalize_portion = max(0.0, 1.0 - encoding_portion)
    # Track measured speed from ffmpeg (EWMA of "speed=..x")
    speed_ewma: Optional[float] = None
    ewma_alpha = 0.3
    
    # Log decode path info
    try:
        if any(x == "-hwaccel" for x in init_hw_flags):
            idx = init_hw_flags.index("-hwaccel")
            dec = init_hw_flags[idx+1] if idx+1 < len(init_hw_flags) else "unknown"
            _publish(self.request.id, {"type": "log", "message": f"Decoder: using {dec}"})
    except Exception:
        pass

    # Map preset and tune
    preset_val = preset.lower()
    tune_val = (tune or "hq").lower()
    if bitrate_mode and preset_val == "extraquality":
        _publish(self.request.id, {"type": "log", "message": "Extra Quality uses constant-quality mode, not fixed bitrate — using P6 for this encode."})
        preset_val = "p6"

    # Build input options for trimming and decoder preferences (shared by audio-only and video paths)
    input_opts, duration_opts, trim_start_seconds, trim_end_seconds = build_trim_options(
        start_time, end_time,
    )
    if trim_start_seconds is not None:
        _publish(self.request.id, {"type": "log", "message": f"Trimming: start at {start_time}"})
    if trim_end_seconds is not None:
        if trim_start_seconds is not None:
            duration_sec = trim_end_seconds - trim_start_seconds
            _publish(self.request.id, {"type": "log", "message": f"Trimming: duration {duration_sec:.2f}s (end at {end_time})"})
        else:
            _publish(self.request.id, {"type": "log", "message": f"Trimming: end at {end_time}"})

    # Audio-only path: ignore video entirely and produce .m4a (aac) or .opus/.ogg/.mp3/.mkv
    if audio_only:
        _publish(self.request.id, {"type": "log", "message": "Audio-only mode enabled — extracting audio"})
        if not info.get("has_audio"):
            msg = "Input file contains no audio stream; cannot perform audio-only extraction"
            _publish(self.request.id, {"type": "error", "message": msg})
            raise RuntimeError(msg)
        audio_temp_path = f"{output_path}.audio.{uuid.uuid4().hex}{Path(output_path).suffix}"
        cmd, a_codec, a_eff_kbps = build_audio_only_command(
            input_path,
            output_path,
            audio_temp_path,
            audio_codec,
            audio_bitrate_kbps,
            input_opts=input_opts,
            duration_opts=duration_opts,
            target_size_mb=target_size_mb,
            duration_s=duration,
            bitrate_mode=bitrate_mode,
        )
        _publish(self.request.id, {"type": "log", "message": f"FFmpeg (audio-only): {' '.join(cmd)}"})
        audio_proc = None
        was_cancelled = False
        rc = -1
        audio_stderr: deque[str] = deque(maxlen=200)
        try:
            popen_kwargs = {
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "bufsize": 1,
                "env": get_gpu_env(),
            }
            if sys.platform != "win32":
                popen_kwargs["start_new_session"] = True
            popen_kwargs.update(hidden_process_kwargs())
            _check_cancelled(task_id, "preparing")
            audio_proc = subprocess.Popen(cmd, **popen_kwargs)
            _audio_q: queue.Queue[Optional[str]] = queue.Queue()

            def _audio_stderr_reader() -> None:
                try:
                    assert audio_proc is not None and audio_proc.stderr is not None
                    for _ln in audio_proc.stderr:
                        _audio_q.put(_ln)
                except Exception:
                    pass
                finally:
                    _audio_q.put(None)

            _reader_t = threading.Thread(target=_audio_stderr_reader, daemon=True)
            _reader_t.start()
            _last_activity = time.monotonic()
            _last_audio_emit = 0.0
            _audio_time_s = 0.0
            _stall_timeout = 120.0
            while True:
                if _is_cancelled(self.request.id):
                    was_cancelled = True
                    _publish(self.request.id, {"type": "log", "message": "Cancel received, stopping audio extraction..."})
                    _force_stop_ffmpeg(audio_proc)
                    break
                try:
                    line = _audio_q.get(timeout=0.25)
                except queue.Empty:
                    if audio_proc.poll() is not None:
                        break
                    if (time.monotonic() - _last_activity) > _stall_timeout:
                        audio_stderr.append("Audio extraction stalled without progress for 120s")
                        _force_stop_ffmpeg(audio_proc)
                        break
                    continue
                if line is None:
                    break
                _last_activity = time.monotonic()
                s_line = line.strip()
                if not s_line:
                    continue
                if "=" in s_line:
                    k, _, v = s_line.partition("=")
                    if k in _PROGRESS_KEYS:
                        if k in ("out_time_us", "out_time_ms"):
                            parsed_t = parse_ffmpeg_out_time(v)
                            if parsed_t is not None:
                                _audio_time_s = parsed_t
                        elif k == "progress" and duration > 0:
                            now_m = time.monotonic()
                            if v == "end" or (now_m - _last_audio_emit) >= 0.5:
                                _last_audio_emit = now_m
                                pct = round(min(max(_audio_time_s / duration, 0.0), 1.0) * 98.0, 2)
                                _publish(self.request.id, {"type": "progress", "progress": pct, "phase": "encoding"})
                                try:
                                    _update_task_state("PROGRESS", {"progress": pct, "phase": "encoding"})
                                except Exception:
                                    pass
                        continue
                audio_stderr.append(s_line)
            deadline = time.monotonic() + 20.0
            while audio_proc.poll() is None and time.monotonic() < deadline:
                if _is_cancelled(self.request.id) and not was_cancelled:
                    was_cancelled = True
                    _force_stop_ffmpeg(audio_proc)
                    break
                try:
                    audio_proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue
            if audio_proc.poll() is None:
                _force_stop_ffmpeg(audio_proc)
                try:
                    audio_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            try:
                if audio_proc.stderr is not None:
                    audio_proc.stderr.close()
            except OSError:
                pass
            rc = audio_proc.returncode if audio_proc.returncode is not None else -1
        except Exception as exc:
            _publish(self.request.id, {"type": "log", "message": f"Audio extraction process failed: {exc}"})
            raise
        finally:
            if audio_proc is not None and audio_proc.poll() is None:
                _force_stop_ffmpeg(audio_proc)
            if was_cancelled or rc != 0:
                try:
                    if os.path.exists(audio_temp_path):
                        os.remove(audio_temp_path)
                except OSError:
                    pass

        if was_cancelled:
            remove_cancelled_output()
            raise JobCancellationRequested("Job canceled during encoding")
        if rc != 0:
            tail = "\n".join(list(audio_stderr)[-20:]) or "No stderr output"
            hint = friendly_ffmpeg_error_hint(audio_stderr)
            msg = f"Audio extraction failed with code {rc}" + (f" ({hint})" if hint else "") + f"\n{tail}"
            _publish(self.request.id, {"type": "error", "message": msg})
            raise RuntimeError(msg)
        try:
            if not os.path.exists(audio_temp_path) or os.path.getsize(audio_temp_path) <= 0:
                raise RuntimeError("Audio extraction produced no output")
            os.replace(audio_temp_path, output_path)
        except Exception as exc:
            try:
                if os.path.exists(audio_temp_path):
                    os.remove(audio_temp_path)
            except OSError:
                pass
            msg = f"Audio extraction output could not be finalized: {exc}"
            _publish(self.request.id, {"type": "error", "message": msg})
            raise RuntimeError(msg) from exc
        final_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0
        audio_container = Path(output_path).suffix.lstrip(".").lower() or "m4a"
        stats = {
            "input_path": input_path,
            "output_path": output_path,
            "duration_s": duration,
            "target_size_mb": target_size_mb,
            "final_size_mb": round(final_size / (1024 * 1024), 2),
            **_telemetry_snapshot(),
        }
        try:
            if os.getenv("HISTORY_ENABLED", "true").lower() in ("true", "1", "yes"):
                import importlib

                app_root = os.getenv("BACKEND_APP_ROOT", "/app")
                sys.path.insert(0, app_root)
                try:
                    history = importlib.import_module("backend.history_manager")
                except ModuleNotFoundError:
                    history = importlib.import_module("app.history_manager")
                history.add_history_entry(
                    filename=_history_filename(job_id, input_path),
                    original_size_mb=os.path.getsize(input_path) / (1024 * 1024),
                    compressed_size_mb=stats["final_size_mb"],
                    video_codec="audio-only",
                    audio_codec=a_codec,
                    target_mb=target_size_mb,
                    preset=preset_val,
                    duration=max(time.time() - start_ts, 0),
                    task_id=self.request.id,
                    container=audio_container,
                    tune=tune_val,
                    audio_bitrate_kbps=int(a_eff_kbps),
                    encoder=a_codec,
                    output_filename=Path(output_path).name,
                )
        except Exception as exc:
            _publish(self.request.id, {"type": "log", "message": f"Failed to save audio history: {exc}"})
        _publish(self.request.id, {"type": "progress", "progress": 100.0, "phase": "done"})
        try:
            _update_task_state("SUCCESS", {"output_path": output_path, "progress": 100.0, "detail": "done", **stats})
        except Exception:
            pass
        _publish(self.request.id, {"type": "done", "stats": stats})
        return stats

    # Container/audio compatibility: mp4 doesn't support libopus well, fall back to aac
    # Handle mute option and audio stream copy / downmix / resample
    chosen_audio_codec = audio_codec
    audio_copy = False
    audio_extra_opts: list[str] = []
    if audio_codec == 'none' or not info.get("has_audio"):
        chosen_audio_codec = None
        if audio_codec == 'none':
            _publish(self.request.id, {"type": "log", "message": "Audio removed (mute option enabled)"})
    elif output_path.lower().endswith('.mp4') and audio_codec == 'libopus':
        chosen_audio_codec = 'aac'
        _publish(self.request.id, {"type": "log", "message": "mp4 container selected; switching audio codec from libopus to aac"})

    if chosen_audio_codec is not None:
        src_a_codec = str(info.get("audio_codec") or "").lower()
        src_a_ch = info.get("audio_channels")
        src_a_sr = info.get("audio_sample_rate")
        src_a_kbps = info.get("audio_bitrate_kbps")
        compat_set = _COMPATIBLE_MP4_AUDIO if output_path.lower().endswith(".mp4") else _COMPATIBLE_MKV_AUDIO
        no_trim = not start_time and not end_time
        if (
            no_trim
            and src_a_codec in compat_set
            and (src_a_ch is None or src_a_ch <= 2)
            and (src_a_sr is None or src_a_sr <= 48000)
            and src_a_kbps is not None
            and src_a_kbps > 0
            and src_a_kbps <= (effective_audio_kbps * 1.05)
        ):
            audio_copy = True
            _publish(self.request.id, {"type": "log", "message": f"Audio: stream copy ({src_a_codec} ~{int(src_a_kbps)} kbps fits budget)"})
        else:
            if force_mono_audio:
                audio_extra_opts += ["-ac", "1"]
            elif src_a_ch is not None and src_a_ch > 2 and effective_audio_kbps <= 192:
                audio_extra_opts += ["-ac", "2"]
            if src_a_sr is not None and src_a_sr > 48000:
                audio_extra_opts += ["-ar", "48000"]

    def _audio_output_args() -> list[str]:
        if chosen_audio_codec is None:
            return ["-an"]
        if audio_copy:
            return ["-c:a", "copy"]
        return ["-c:a", chosen_audio_codec, "-b:a", a_bitrate_str, *audio_extra_opts]

    # Audio bitrate string (uses budget-adjusted effective bitrate)
    a_bitrate_str = f"{int(max(32, effective_audio_kbps))}k"

    # SVT-AV1 uses numeric presets 0 (slowest/best) .. 13 (fastest).
    svt_preset_map = {
        "p1": "12", "p2": "10", "p3": "9", "p4": "8",
        "p5": "7", "p6": "6", "p7": "4",
    }
    # libaom-av1 uses -cpu-used 0 (slowest) .. 8 (fastest)
    aom_cpu_used_map = {
        "p1": "8", "p2": "7", "p3": "6", "p4": "5",
        "p5": "4", "p6": "4", "p7": "2",
    }

    input_fps = info.get("video_fps")
    if preset_val == "extraquality" and not bitrate_mode:
        _publish(self.request.id, {"type": "log", "message": "Extra Quality mode enabled (highest-efficiency rate-controlled encoding)"})

    cpu_threads = compute_cpu_threads(active_jobs=1)
    preset_flags, tune_flags, use_two_pass = build_encoder_preset_and_rc_flags(
        actual_encoder,
        preset_val,
        tune_val,
        bitrate_mode=bitrate_mode,
        svt_preset_map=svt_preset_map,
        aom_cpu_used_map=aom_cpu_used_map,
        svtav1_params=_svtav1_params(),
        fps=input_fps,
        cpu_threads=cpu_threads,
    )

    logger.debug(
        "preset/tune selection: encoder=%s preset_val=%s tune_val=%s bitrate_mode=%s "
        "-> preset_flags=%s tune_flags=%s two_pass=%s",
        actual_encoder, preset_val, tune_val, bitrate_mode, preset_flags, tune_flags, use_two_pass,
    )

    # MP4 finalize behavior
    if output_path.lower().endswith(".mp4"):
        if fast_mp4_finalize:
            # Fragmented MP4 avoids long finalization step
            mp4_flags = ["-movflags", "+frag_keyframe+empty_moov+default_base_moof"]
            _publish(self.request.id, {"type": "log", "message": "MP4: using fragmented MP4 (fast finalize)"})
        else:
            mp4_flags = ["-movflags", "+faststart"]
    else:
        mp4_flags = []

    # Build video filter chain
    vf_filters: list[str] = []
    field_order = str(info.get("field_order") or "").strip().lower()
    is_interlaced = field_order in {"tt", "bb", "tb", "bt"}
    sar_str = str(info.get("sample_aspect_ratio") or "").strip()
    non_square_sar = bool(sar_str and sar_str not in {"1:1", "0:1"})

    # Resolution scaling (explicit or auto) — use display dimensions and short-edge ladder
    if auto_resolution:
        aw, ah = choose_auto_resolution(
            disp_w, disp_h, info.get("video_bitrate_kbps"),
            video_kbps, min_auto_resolution, target_resolution,
            fps=input_fps, codec=actual_encoder,
        )
        if aw:
            max_width = aw
        if ah:
            max_height = ah
        if aw or ah:
            label = f"{aw}w" if aw and not ah else (f"{ah}p" if ah and not aw else f"{aw}x{ah}")
            _publish(self.request.id, {"type": "log", "message": f"Auto-resolution: targeting ≤{label} based on bitrate budget"})

    # Precompute exact even target dimensions (and enforce even guard on odd sources)
    target_dims = qsv_scaled_dimensions(disp_w, disp_h, max_width, max_height)
    needs_even_guard = bool(
        target_dims is None
        and disp_w
        and disp_h
        and ((int(disp_w) & 1) != 0 or (int(disp_h) & 1) != 0)
    )
    if needs_even_guard:
        target_dims = (max(2, int(disp_w) & ~1), max(2, int(disp_h) & ~1))

    if target_dims:
        out_w, out_h = target_dims
        scale_filter = f"scale={out_w}:{out_h}"
        if non_square_sar:
            scale_filter += ",setsar=1"
        vf_filters.append(scale_filter)
        _publish(self.request.id, {"type": "log", "message": f"Resolution: scaling to {out_w}x{out_h}"})
    elif max_width or max_height:
        if max_width and max_height:
            scale_expr = f"'min(iw,{max_width})':'min(ih,{max_height})':force_original_aspect_ratio=decrease:force_divisible_by=2"
        elif max_width:
            scale_expr = f"'min(iw,{max_width})':-2"
        else:
            scale_expr = f"-2:'min(ih,{max_height})'"
        scale_filter = f"scale={scale_expr}"
        if non_square_sar:
            scale_filter += ",setsar=1"
        vf_filters.append(scale_filter)
        _publish(self.request.id, {"type": "log", "message": f"Resolution: scaling to max {max_width or 'any'}x{max_height or 'any'}"})

    if is_interlaced:
        vf_filters.insert(0, "bwdif=mode=send_frame:parity=auto:deint=all")
        _publish(self.request.id, {"type": "log", "message": f"Interlaced source detected ({field_order}); enabling bwdif deinterlace"})

    # Decide decoder strategy based on input codec, pixel format, and runtime capability
    in_codec = info.get("video_codec")
    in_pix_fmt = info.get("video_pix_fmt")
    is_10bit_src = source_is_10bit(info)
    src_is_hdr = is_hdr_metadata(info)

    from .hw_detect import get_ffmpeg_inventory

    def has_decoder(dec_name: str) -> bool:
        return dec_name in get_ffmpeg_inventory("-decoders")

    def _cuda_scale_filter_name() -> str | None:
        return _resolve_cuda_scale_filter(get_ffmpeg_inventory("-filters"))

    def can_av1_cuvid_decode(path: str) -> bool:
        if not has_decoder("av1_cuvid"):
            return False
        cache_key = str(hw_info.get("probe_generation") or "default")
        with _AV1_CUVID_PROBE_LOCK:
            cached = _AV1_CUVID_PROBE_CACHE.get(cache_key)
        if cached is not None:
            return cached
        try:
            test_cmd = [
                "ffmpeg", "-hide_banner", "-v", "error",
                "-hwaccel", "cuda", "-hwaccel_output_format", "cuda",
                "-c:v", "av1_cuvid",
                "-ss", "0",
                "-t", "0.1",
                *ffmpeg_input_security_args(),
                "-i", path,
                "-f", "null", "-"
            ]
            r = subprocess.run(
                test_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, env=get_gpu_env(), **hidden_process_kwargs(),
            )
            stderr = (r.stderr or "").lower()
            fail_patterns = [
                "not found", "unknown decoder", "cannot load", "init failed",
                "device not present", "not supported", "invalid argument",
                "error while opening decoder", "no decoder surface",
            ]
            passed = (r.returncode == 0 and "error" not in stderr and not any(s in stderr for s in fail_patterns))
        except Exception:
            passed = False
        with _AV1_CUVID_PROBE_LOCK:
            _AV1_CUVID_PROBE_CACHE[cache_key] = passed
        return passed

    # Log force decode preference once. This is a request, not proof that the
    # selected decoder will be usable for this source/device.
    if force_hw_decode:
        _publish(self.request.id, {"type": "log", "message": "Hardware decode requested"})

    # Track whether final output preserves 10-bit HDR precision
    preserve_10bit_hdr = False
    cuda_hw_decode_active = False
    cuda_scale_name = _cuda_scale_filter_name()

    def _apply_cuda_scale_filter(filters: list[str], *, force_nv12: bool = False) -> tuple[list[str], bool]:
        """Rewrite CPU scale filter to ``scale_cuda`` (or ``scale_npp`` fallback)."""
        if not filters and not force_nv12:
            return [], True
        if cuda_scale_name == "scale_cuda":
            updated: list[str] = []
            saw_scale = False
            for f in filters:
                if f.startswith("scale="):
                    saw_scale = True
                    dims_part = f.split("=", 1)[1].split(",", 1)[0]
                    if ":" in dims_part:
                        w_s, h_s = dims_part.split(":", 1)
                        fmt_opt = ":format=nv12" if (force_nv12 or not preserve_10bit_hdr) else ""
                        expr = f"scale_cuda=w={w_s}:h={h_s}{fmt_opt}"
                        if non_square_sar:
                            expr += ",setsar=1"
                        updated.append(expr)
                        continue
                updated.append(f)
            if force_nv12 and not saw_scale:
                updated.append("scale_cuda=format=nv12")
            return updated, True
        if cuda_scale_name == "scale_npp" and not force_nv12:
            return [f.replace("scale=", "scale_npp=") for f in filters], True
        return filters, False

    # AV1 decode strategy (skip GPU decode when display rotation or interlacing requires SW filters)
    if in_codec == "av1":
        if actual_encoder.endswith("_nvenc") and not is_interlaced:
            if has_decoder("av1_cuvid") and can_av1_cuvid_decode(input_path) and rot_deg % 360 == 0:
                can_scale_ok = True
                if vf_filters or (is_10bit_src and "h264" in actual_encoder):
                    vf_filters, can_scale_ok = _apply_cuda_scale_filter(
                        vf_filters,
                        force_nv12=(is_10bit_src and "h264" in actual_encoder),
                    )
                if can_scale_ok:
                    cuda_hw_decode_active = True
                    init_hw_flags = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"] + init_hw_flags
                    input_opts += ["-c:v", "av1_cuvid"]
                    v_flags = remove_option_pairs(v_flags, frozenset({"-pix_fmt"}))
                    decoder_info.update({
                        "name": "av1_cuvid",
                        "hardware_used": True,
                        "hardware_type": "nvidia",
                        "device": render_device,
                    })
                    _publish_telemetry()
                    _publish(self.request.id, {"type": "log", "message": "Decoder: av1_cuvid (CUDA) probe passed; GPU decode + NVENC encode"})
                else:
                    input_opts += ["-c:v", "libdav1d"]
                    decoder_info.update({"name": "libdav1d", "hardware_used": False})
                    _publish_telemetry()
                    _publish(self.request.id, {"type": "log", "message": "Decoder: libdav1d (CUDA scale filter unavailable for required transform)"})
            else:
                input_opts += ["-c:v", "libdav1d"]
                decoder_info.update({"name": "libdav1d", "hardware_used": False})
                _publish_telemetry()
                msg = "Decoder: libdav1d (software AV1 decode) — av1_cuvid missing or probe failed"
                if force_hw_decode:
                    msg += " (hardware decode was preferred but is not usable for this file/GPU)"
                _publish(self.request.id, {"type": "log", "message": msg})
        else:
            input_opts += ["-c:v", "libdav1d"]
            decoder_info.update({"name": "libdav1d", "hardware_used": False})
            _publish_telemetry()
            _publish(self.request.id, {"type": "log", "message": (
                f"Decoder: Software (libdav1d); encoder remains hardware ({actual_encoder})"
            )})
    elif (
        in_codec in ("h264", "hevc")
        and actual_encoder.endswith("_nvenc")
        and not is_interlaced
        and cuda_decode_allowed(in_codec, in_pix_fmt, rot_deg)
    ):
        preserve_10bit_hdr = bool(is_10bit_src and src_is_hdr and "hevc" in actual_encoder)
        force_nv12_for_h264 = bool(is_10bit_src and "h264" in actual_encoder)
        new_vf, can_scale_ok = _apply_cuda_scale_filter(vf_filters, force_nv12=force_nv12_for_h264)
        if can_scale_ok:
            cuda_hw_decode_active = True
            vf_filters = new_vf
            init_hw_flags = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"] + init_hw_flags
            v_flags = remove_option_pairs(v_flags, frozenset({"-pix_fmt"}))
            if preserve_10bit_hdr:
                v_flags = _set_profile_flag(v_flags, "main10")
            decoder_info.update({
                "name": "cuda",
                "hardware_used": True,
                "hardware_type": "nvidia",
                "device": render_device,
            })
            _publish_telemetry()
            _publish(self.request.id, {"type": "log", "message": f"Decoder: using cuda ({in_codec}, {in_pix_fmt})"})
        else:
            _publish(self.request.id, {"type": "log", "message": (
                f"Decoder: software ({in_codec}, {in_pix_fmt}) — CUDA scale/format filter unavailable"
            )})
    elif in_codec in ("h264", "hevc") and actual_encoder.endswith("_nvenc") and rot_deg % 360 == 0 and not is_interlaced:
        _publish(self.request.id, {"type": "log", "message": (
            f"Decoder: software ({in_codec}, pix_fmt={in_pix_fmt or 'unknown'} unsupported by NVDEC fast path)"
        )})

    # Output frame-rate control: zero-copy CFR cap on CUDA decode, VFR/passthrough when uncapped
    output_fps_opts: list[str] = []
    qsv_frame_rate: float | None = None
    if max_output_fps is not None and float(max_output_fps) > 0:
        cap = float(max_output_fps)
        if input_fps is None:
            output_fps_opts = ["-fps_mode", "passthrough"]
            _publish(self.request.id, {"type": "log", "message": (
                f"Frame rate: {cap:g} fps cap not applied — could not read source frame rate; "
                "keeping native timing (same as input)."
            )})
        elif float(input_fps) <= cap + 0.01:
            output_fps_opts = ["-fps_mode", "passthrough"]
        else:
            qsv_frame_rate = cap
            if cuda_hw_decode_active:
                # Zero-copy GPU FPS capping — never download frames via hwdownload,format=yuv420p
                output_fps_opts = ["-fps_mode", "cfr", "-r", f"{cap:g}"]
            else:
                fps_filter = f"fps=fps={cap}"
                vf_filters = vf_filters + [fps_filter] if vf_filters else [fps_filter]
            ip = f"{float(input_fps):.3g}"
            _publish(self.request.id, {"type": "log", "message": f"Frame rate: capping at {cap:g} fps (source ~{ip} fps)"})
    else:
        # Guard against VFR / 1000fps timebase files duplicating frames into CFR 1000fps
        output_fps_opts = ["-fps_mode", "vfr" if (input_fps and float(input_fps) > 120.0) else "passthrough"]

    # Keep the software filter chain for fallback.
    software_vf_filters = list(vf_filters)

    qsv_hardware_decode = (
        not is_interlaced
        and qsv_hardware_decode_supported(
            sys.platform,
            in_codec,
            actual_encoder,
            rot_deg,
        )
    )

    source_pixel_format = hardware_input_pixel_format(actual_encoder, info)
    if source_pixel_format == "p010le" and src_is_hdr:
        preserve_10bit_hdr = True

    # HDR-to-SDR protection: never emit PQ/HLG tags on 8-bit outputs.
    # When not using HW zero-copy decode, convert colorspace BT.2020 -> BT.709 on CPU.
    if src_is_hdr and not preserve_10bit_hdr:
        if not cuda_hw_decode_active and not qsv_hardware_decode:
            vf_filters.insert(0, "colorspace=all=bt709:iall=bt2020:fast=1")
            _publish(self.request.id, {"type": "log", "message": "HDR source on 8-bit output: converting colorspace to BT.709 SDR"})
        active_color_metadata_args = source_color_metadata_args(info, preserve_hdr=False)
    else:
        active_color_metadata_args = source_color_metadata_args(info, preserve_hdr=True)

    if actual_encoder in QSV_ENCODERS:
        if qsv_hardware_decode:
            qsv_dims = qsv_scaled_dimensions(disp_w, disp_h, max_width, max_height)
            qsv_needs_format = is_10bit_src and source_pixel_format == "nv12"
            if qsv_dims or qsv_frame_rate is not None or qsv_needs_format:
                qsv_width = qsv_dims[0] if qsv_dims else None
                qsv_height = qsv_dims[1] if qsv_dims else None
                vf_filters = [qsv_vpp_filter(
                    source_pixel_format,
                    qsv_width,
                    qsv_height,
                    qsv_frame_rate,
                )]
            else:
                vf_filters = []
            input_opts += [
                "-hwaccel", "qsv",
                "-hwaccel_output_format", "qsv",
                "-c:v", f"{in_codec}_qsv",
            ]
            decoder_info.update({
                "name": f"{in_codec}_qsv",
                "hardware_used": True,
                "hardware_type": "intel_qsv",
                "device": render_device,
            })
            _publish_telemetry()
            _publish(self.request.id, {"type": "log", "message": (
                f"Decoder: {in_codec}_qsv (Intel Quick Sync hardware)"
                "; keeping frames on QSV surfaces"
            )})
        else:
            qsv_filter = qsv_input_filter(sys.platform, source_pixel_format)
            vf_filters.append(qsv_filter)
        prof_flags = hardware_profile_flags(actual_encoder, source_pixel_format)
        if prof_flags:
            v_flags = _set_profile_flag(v_flags, prof_flags[-1])
        if source_pixel_format == "p010le":
            _publish(self.request.id, {"type": "log", "message": (
                "Input is 10-bit; preserving P010 through the QSV upload path "
                "with HEVC Main10 output"
            )})
        elif source_pixel_format == "nv12" and is_10bit_src:
            _publish(self.request.id, {"type": "log", "message": (
                "Input is 10-bit but this hardware encoder uses an 8-bit NV12 path"
            )})
        _publish(self.request.id, {
            "type": "log",
            "message": (
                f"Encoder: {_encoder_display_label(actual_encoder)} ({actual_encoder}) with "
                + ("QSV hardware decode/VPP" if qsv_hardware_decode else "software decode and "
                   + ("QSV internal upload" if sys.platform == "win32" else "QSV hardware upload"))
            ),
        })
    elif actual_encoder in VAAPI_ENCODERS:
        vf_filters.append(f"format={source_pixel_format}|vaapi,hwupload")
        prof_flags = hardware_profile_flags(actual_encoder, source_pixel_format)
        if prof_flags:
            v_flags = _set_profile_flag(v_flags, prof_flags[-1])
        if source_pixel_format == "p010le":
            _publish(self.request.id, {"type": "log", "message": (
                "Input is 10-bit; preserving P010 through the VAAPI upload path "
                "with HEVC Main10 output"
            )})
        elif source_pixel_format == "nv12" and is_10bit_src:
            _publish(self.request.id, {"type": "log", "message": (
                "Input is 10-bit but this hardware encoder uses an 8-bit NV12 path"
            )})
        _publish(self.request.id, {
            "type": "log",
            "message": f"Encoder: {_encoder_display_label(actual_encoder)} ({actual_encoder}) with software decode and VAAPI hardware upload",
        })

    # Explicit stream mapping avoids crashing MKV->MP4 on PGS/VobSub subtitles or GoPro data tracks
    map_flags = ["-map", "0:v:0"]
    if chosen_audio_codec is not None:
        map_flags += ["-map", "0:a:0?"]
    map_flags += ["-sn", "-dn"]

    cmd = [
        "ffmpeg", "-hide_banner", "-y",
        *init_hw_flags,
        *input_opts,
        *ffmpeg_input_security_args(),
        "-i", input_path,
        *duration_opts,
        *map_flags,
        "-c:v", actual_encoder,
        *v_flags,
        *active_color_metadata_args,
    ]

    if vf_filters:
        cmd += ["-vf", ",".join(vf_filters)]

    cmd += [
        *output_fps_opts,
        *abr_rate_control_args(actual_encoder),
        *preset_flags,
        *tune_flags,
        *_audio_output_args(),
        *mp4_video_tag_args(output_path, actual_encoder),
        *mp4_flags,
        "-progress", "pipe:2",
        output_path,
    ]

    # Log the full ffmpeg command for debugging
    cmd_str = ' '.join(cmd)
    logger.info("ffmpeg exec task_id=%s cmd=%s", self.request.id, cmd_str)
    _publish(self.request.id, {"type": "log", "message": f"FFmpeg command: {cmd_str}"})

    def run_ffmpeg_and_stream(command: list, *, progress_scale: float = 1.0, progress_offset: float = 0.0) -> tuple[int, bool]:
        logger.debug("ffmpeg Popen pid=launching args[0..5]=%s", command[:6])
        _popen_kw: dict = {
            "stderr": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
            "env": get_gpu_env(),
        }
        if sys.platform != "win32":
            _popen_kw["start_new_session"] = True
        _popen_kw.update(hidden_process_kwargs())
        _check_cancelled(task_id, "encoding")
        proc_i = subprocess.Popen(command, **_popen_kw)
        logger.debug("ffmpeg Popen pid=%s", proc_i.pid)
        local_stderr: deque[str] = deque(maxlen=200)
        nonlocal last_progress
        nonlocal speed_ewma
        cancelled = False
        attempt_start_mono = time.monotonic()
        last_activity_mono = attempt_start_mono
        last_update_mono = 0.0
        stall_timeout_s = 120.0

        current_time_s = 0.0
        last_time_s = 0.0
        speed_ewma = None
        last_progress = progress_offset

        min_step = 0.0005
        if duration and duration < 120:
            min_step = 0.00025
        max_update_interval = 2.0

        try:
            assert proc_i.stderr is not None
            _line_q: queue.Queue[Optional[str]] = queue.Queue()

            def _stderr_reader() -> None:
                try:
                    for _ln in proc_i.stderr:
                        _line_q.put(_ln)
                except Exception:
                    pass
                finally:
                    _line_q.put(None)

            threading.Thread(target=_stderr_reader, daemon=True).start()

            while True:
                if _is_cancelled(self.request.id):
                    cancelled = True
                    _publish(self.request.id, {"type": "log", "message": "Cancel received, stopping encoder..."})
                    _force_stop_ffmpeg(proc_i)
                    break
                try:
                    line = _line_q.get(timeout=0.25)
                except queue.Empty:
                    if proc_i.poll() is not None:
                        break
                    if (time.monotonic() - last_activity_mono) > stall_timeout_s:
                        local_stderr.append(f"FFmpeg stalled without output/progress for {int(stall_timeout_s)}s")
                        _force_stop_ffmpeg(proc_i)
                        break
                    continue
                if line is None:
                    break
                last_activity_mono = time.monotonic()
                line = line.strip()
                if not line:
                    continue
                if "=" in line:
                    key, _, val = line.partition("=")
                    if key in _PROGRESS_KEYS:
                        if key in ("out_time_us", "out_time_ms"):
                            new_time_s = parse_ffmpeg_out_time(val)
                            if new_time_s is not None:
                                if last_time_s > 0 and new_time_s < (last_time_s * 0.5):
                                    attempt_start_mono = time.monotonic()
                                    speed_ewma = None
                                    last_progress = progress_offset
                                current_time_s = new_time_s
                                last_time_s = new_time_s
                        elif key == "speed":
                            try:
                                sval = (val or "").strip()
                                if sval.endswith("x"):
                                    sval = sval[:-1]
                                sp = float(sval)
                                if math.isfinite(sp) and sp > 0:
                                    speed_ewma = sp if speed_ewma is None else (ewma_alpha * sp + (1.0 - ewma_alpha) * speed_ewma)
                            except Exception:
                                pass
                        elif key == "progress" and duration > 0:
                            time_progress = min(max(current_time_s / duration, 0.0), 1.0)
                            scaled_progress = min(
                                max(progress_offset + (time_progress * encoding_portion * progress_scale), 0.0),
                                encoding_portion,
                            )
                            # Compute delta BEFORE updating last_progress
                            progress_delta = abs(scaled_progress - last_progress)
                            now_mono = time.monotonic()
                            time_since_update = now_mono - last_update_mono
                            is_end = val.strip().lower() == "end"
                            should_update = (
                                is_end
                                or progress_delta >= min_step
                                or scaled_progress >= (encoding_portion - 0.001)
                                or time_since_update >= max_update_interval
                            )
                            if should_update:
                                last_progress = scaled_progress
                                last_update_mono = now_mono
                                eta_seconds = None
                                if speed_ewma and speed_ewma > 0.001:
                                    remaining_media = max(duration - current_time_s, 0.0)
                                    eta_seconds = remaining_media / speed_ewma
                                prog = round(scaled_progress * 100.0, 2)
                                evt = {"type": "progress", "progress": prog, "phase": "encoding"}
                                if eta_seconds is not None and math.isfinite(eta_seconds):
                                    evt["eta_seconds"] = round(float(eta_seconds), 1)
                                if speed_ewma is not None and math.isfinite(speed_ewma):
                                    evt["speed_x"] = round(float(speed_ewma), 2)
                                _publish(self.request.id, evt)
                                try:
                                    meta = {"progress": prog, "phase": "encoding"}
                                    if "eta_seconds" in evt:
                                        meta["eta_seconds"] = evt["eta_seconds"]
                                    _update_task_state("PROGRESS", meta)
                                except Exception:
                                    pass
                        continue
                local_stderr.append(line)
                _publish(self.request.id, {"type": "log", "message": line})

            wait_deadline = time.monotonic() + (20.0 if cancelled else 30.0)
            while proc_i.poll() is None and time.monotonic() < wait_deadline:
                if not cancelled and _is_cancelled(self.request.id):
                    cancelled = True
                    _force_stop_ffmpeg(proc_i)
                    break
                try:
                    proc_i.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    continue
            if proc_i.poll() is None:
                _force_stop_ffmpeg(proc_i)
                try:
                    proc_i.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            try:
                if proc_i.stderr is not None:
                    proc_i.stderr.close()
            except OSError:
                pass
            return (proc_i.returncode or 0, cancelled)
        finally:
            stderr_lines.extend(local_stderr)

    def _run_encode_cmd(command: list, enc_name: str, *, allow_two_pass: bool = False) -> tuple[int, bool]:
        """Run a 1-pass or 2-pass encode cleanly (with 1-pass fallback if pass 1 fails)."""
        if allow_two_pass and enc_name in (LIBX264, LIBX265):
            passlog_dir = tempfile.mkdtemp(prefix="8mb_2pass_")
            passlog_prefix = os.path.join(passlog_dir, "passlog")
            try:
                p1_cmd, p2_cmd = _build_two_pass_commands(command, passlog_prefix, enc_name, command[-1])
                _publish(self.request.id, {"type": "log", "message": f"Two-pass encode: pass 1/2 ({enc_name})"})
                p1_rc, p1_cancelled = run_ffmpeg_and_stream(p1_cmd, progress_scale=0.45, progress_offset=0.0)
                if p1_cancelled:
                    return p1_rc, True
                if p1_rc == 0:
                    _publish(self.request.id, {"type": "log", "message": f"Two-pass encode: pass 2/2 ({enc_name})"})
                    return run_ffmpeg_and_stream(p2_cmd, progress_scale=0.55, progress_offset=0.45 * encoding_portion)
                _publish(self.request.id, {"type": "log", "message": f"⚠️ Two-pass analysis failed (rc={p1_rc}); falling back to 1-pass ABR"})
            finally:
                _cleanup_passlog_files(passlog_prefix)
                try:
                    os.rmdir(passlog_dir)
                except OSError:
                    pass
        return run_ffmpeg_and_stream(command)

    # Start process and optionally fall back to CPU on failure
    last_progress = 0.0
    stderr_lines: deque[str] = deque(maxlen=200)
    _check_cancelled(task_id, "preparing")
    rc, was_cancelled = _run_encode_cmd(cmd, actual_encoder, allow_two_pass=use_two_pass)
    last_successful_cmd: list[str] | None = cmd.copy() if rc == 0 and not was_cancelled else None

    if was_cancelled:
        remove_cancelled_output()
        raise JobCancellationRequested("Job canceled during encoding")

    # Defense in depth for a future FFmpeg/driver-specific metadata rejection.
    if (
        rc != 0
        and not was_cancelled
        and active_color_metadata_args
        and ffmpeg_rejected_color_metadata(list(stderr_lines))
    ):
        _publish(self.request.id, {"type": "log", "message": (
            "FFmpeg rejected optional source color metadata; omitting those "
            "optional flags and retrying once with the same encoder."
        )})
        active_color_metadata_args = []
        metadata_retry_cmd = remove_option_pairs(cmd, COLOR_METADATA_OPTIONS)
        _check_cancelled(task_id, "metadata_retry")
        stderr_lines.clear()
        last_progress = 0.0
        rc, was_cancelled = _run_encode_cmd(metadata_retry_cmd, actual_encoder, allow_two_pass=use_two_pass)
        if rc == 0 and not was_cancelled:
            last_successful_cmd = metadata_retry_cmd.copy()
        if was_cancelled:
            remove_cancelled_output()
            raise JobCancellationRequested("Job canceled during metadata retry")

    # Decode-error retry: if a hardware decoder/scale path fails, retry same encoder with SW decode
    decode_fail_hints = [
        "cuvid", "error while opening decoder", "hwaccel", "not supported",
        "scale_npp", "scale_cuda", "impossible to convert", "error initializing filter",
    ]

    def strip_decode_options(options: list[str]) -> list[str]:
        """Remove decoder selection flags while preserving trim/seek options."""
        result: list[str] = []
        skip_next = False
        for option in options:
            if skip_next:
                skip_next = False
                continue
            if option in {"-c:v", "-hwaccel", "-hwaccel_output_format", "-hwaccel_device"}:
                skip_next = True
                continue
            result.append(option)
        return result

    qsv_decode_hints = decode_fail_hints + [
        "qsv", "onevpl", "mfx", "function not implemented", "device failed",
    ]
    qsv_decode_retry = (
        qsv_hardware_decode
        and rc != 0
        and any(h in "\n".join(stderr_lines).lower() for h in qsv_decode_hints)
    )
    nvenc_decode_retry = (
        actual_encoder.endswith("_nvenc")
        and any(h in "\n".join(stderr_lines).lower() for h in decode_fail_hints)
    )
    if (
        rc != 0
        and not was_cancelled
        and (qsv_decode_retry or nvenc_decode_retry)
    ):
        _publish(self.request.id, {"type": "log", "message": "⚠️ Hardware decode failed. Retrying with software decoder..."})
        sw_input_opts = strip_decode_options(input_opts)
        if in_codec == "av1":
            sw_input_opts += ["-c:v", "libdav1d"]
        retry_init_flags: list[str] = []
        if qsv_decode_retry:
            retry_init_flags = list(init_hw_flags)
            sw_vf = list(software_vf_filters)
            sw_vf.append(qsv_input_filter(sys.platform, source_pixel_format))
            decoder_info.update({
                "name": "software",
                "hardware_used": False,
                "hardware_type": None,
                "device": None,
            })
            _publish_telemetry()
        else:
            sw_vf = cpu_filter_chain(vf_filters)
        sw_v_flags = list(v_flags)
        if "-pix_fmt" not in sw_v_flags and actual_encoder.endswith("_nvenc"):
            sw_v_flags = ["-pix_fmt", "yuv420p"] + sw_v_flags
            if "hevc" in actual_encoder and "main10" in sw_v_flags:
                sw_v_flags = _set_profile_flag(sw_v_flags, "main")
                if src_is_hdr:
                    if not any("colorspace=" in f for f in sw_vf):
                        sw_vf.insert(0, "colorspace=all=bt709:iall=bt2020:fast=1")
                    active_color_metadata_args = source_color_metadata_args(info, preserve_hdr=False)
        retry_fps_opts = output_fps_opts
        if not qsv_decode_retry and qsv_frame_rate is not None and not any("fps=" in f for f in sw_vf):
            retry_fps_opts = ["-fps_mode", "cfr", "-r", f"{qsv_frame_rate:g}"]
        retry_cmd = [
            "ffmpeg", "-hide_banner", "-y",
            *retry_init_flags,
            *sw_input_opts,
            *ffmpeg_input_security_args(),
            "-i", input_path,
            *duration_opts,
            *map_flags,
            "-c:v", actual_encoder,
            *sw_v_flags,
        ]
        if sw_vf:
            retry_cmd += ["-vf", ",".join(sw_vf)]
        retry_cmd += [
            *retry_fps_opts,
            *abr_rate_control_args(actual_encoder),
            *preset_flags, *tune_flags,
            *active_color_metadata_args,
            *_audio_output_args(),
            *mp4_video_tag_args(output_path, actual_encoder),
            *mp4_flags,
            "-progress", "pipe:2",
            output_path,
        ]
        _publish(self.request.id, {"type": "log", "message": f"FFmpeg retry: {' '.join(retry_cmd)}"})
        stderr_lines.clear()
        last_progress = 0.0
        _check_cancelled(task_id, "retrying")
        rc, was_cancelled = run_ffmpeg_and_stream(retry_cmd)
        if rc == 0 and not was_cancelled:
            last_successful_cmd = retry_cmd.copy()
        if was_cancelled:
            remove_cancelled_output()
            raise JobCancellationRequested("Job canceled during decode retry")

    if rc != 0 and _is_hardware_encoder(actual_encoder):
        failed_encoder = actual_encoder
        _publish(self.request.id, {"type": "log", "message": f"⚠️ Hardware encode ({original_encoder}) failed (rc={rc}). Retrying on CPU..."})
        _publish(self.request.id, {"type": "log", "message": (
            "Explanation: The hardware encoder failed at runtime. The worker will retry using a CPU encoder which is slower. "
            "This can happen if drivers, device nodes, or libraries are missing or if the encoder is unsupported by the current ffmpeg build. "
            "Run the encoder diagnostic tests from the UI or check logs to investigate."
        )})
        fallback_occurred = True
        fallback_stage = "runtime_encode"
        fallback_reason = "hardware encoder initialization or encode failed"
        if stderr_lines:
            fallback_reason = " ".join(str(line).strip() for line in list(stderr_lines)[-3:] if str(line).strip())[:1000]
        _publish(task_id, {"type": "log", "message": (
            f"Hardware fallback: requested={requested_encoder} attempted={failed_encoder}; "
            f"reason={fallback_reason}"
        )})
        try:
            fb_encoder, fb_flags = _cpu_fallback_for(failed_encoder, available_cpu_encoders)
        except RuntimeError as exc:
            logger.error("No approved CPU fallback for %s: %s", failed_encoder, exc)
            _publish(self.request.id, {"type": "error", "message": str(exc)})
            raise
        logger.info(
            "Runtime CPU fallback after hardware failure: %s -> %s (rc=%s)",
            actual_encoder, fb_encoder, rc,
        )
        _publish(self.request.id, {"type": "log", "message": f"Encoder: CPU ({fb_encoder})"})
        actual_encoder = fb_encoder
        encoder_telemetry.update({
            "actual_encoder": actual_encoder,
            "hardware_used": False,
            "fallback_occurred": True,
            "fallback_stage": fallback_stage,
            "fallback_reason": fallback_reason,
        })
        _publish_telemetry()

        cpu_input_opts = strip_decode_options(input_opts)
        if in_codec == "av1":
            cpu_input_opts += ["-c:v", "libdav1d"]
        cpu_source_filters = (
            software_vf_filters
            if failed_encoder in QSV_ENCODERS
            else vf_filters
        )
        cpu_vf = cpu_filter_chain(cpu_source_filters)
        if src_is_hdr and not any("colorspace=" in f for f in cpu_vf):
            cpu_vf.insert(0, "colorspace=all=bt709:iall=bt2020:fast=1")
            active_color_metadata_args = source_color_metadata_args(info, preserve_hdr=False)

        fb_preset_flags, fb_tune_flags, fb_two_pass = build_encoder_preset_and_rc_flags(
            fb_encoder,
            "p6" if preset_val not in {"extraquality", "p7"} else preset_val,
            tune_val,
            bitrate_mode=bitrate_mode,
            svt_preset_map=svt_preset_map,
            aom_cpu_used_map=aom_cpu_used_map,
            svtav1_params=_svtav1_params(),
            fps=input_fps,
            cpu_threads=cpu_threads,
        )
        cmd2 = [
            "ffmpeg", "-hide_banner", "-y",
            *cpu_input_opts,
            *ffmpeg_input_security_args(),
            "-i", input_path,
            *duration_opts,
            *map_flags,
            "-c:v", fb_encoder,
            *fb_flags,
        ]
        if cpu_vf:
            cmd2 += ["-vf", ",".join(cpu_vf)]
        cmd2 += [
            *output_fps_opts,
            *abr_rate_control_args(fb_encoder),
            *active_color_metadata_args,
            *fb_preset_flags,
            *fb_tune_flags,
            *_audio_output_args(),
            *mp4_video_tag_args(output_path, fb_encoder),
            *mp4_flags,
            "-progress", "pipe:2",
            output_path,
        ]

        stderr_lines.clear()
        _check_cancelled(task_id, "runtime_fallback")
        rc, was_cancelled = _run_encode_cmd(cmd2, fb_encoder, allow_two_pass=fb_two_pass)
        if rc == 0 and not was_cancelled:
            last_successful_cmd = cmd2.copy()

    if was_cancelled:
        remove_cancelled_output()
        raise JobCancellationRequested("Job canceled during fallback encoding")

    if rc != 0:
        recent_stderr = '\n'.join(list(stderr_lines)[-20:]) if stderr_lines else 'No stderr output'
        hint = friendly_ffmpeg_error_hint(stderr_lines)
        msg = f"ffmpeg failed with code {rc}" + (f"\nHint: {hint}" if hint else "") + f"\nLast stderr output:\n{recent_stderr}"
        _publish(self.request.id, {"type": "error", "message": msg})
        raise RuntimeError(msg)

    # Encoding complete - move to end of encoding portion and start finalization steps
    enc_done_pct = round(encoding_portion*100, 2)
    _publish(self.request.id, {"type": "progress", "progress": enc_done_pct, "phase": "finalizing"})
    try:
        _update_task_state("PROGRESS", {"progress": enc_done_pct, "phase": "finalizing"})
    except Exception:
        pass
    _publish(self.request.id, {"type": "log", "message": "Encoding complete. Finalizing output..."})
    _check_cancelled(task_id, "finalizing")

    max_wait = 10
    file_ready = False
    for attempt in range(max_wait * 5):
        _check_cancelled(task_id, "finalizing")
        try:
            if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
                with open(output_path, 'rb') as f:
                    f.read(1)
                file_ready = True
                break
        except (FileNotFoundError, IOError, OSError):
            pass
        time.sleep(0.2)

    if not file_ready:
        msg = f"Output file not accessible after encode completion: {output_path}"
        _publish(self.request.id, {"type": "error", "message": msg})
        raise RuntimeError(msg)

    try:
        final_size = os.path.getsize(output_path)
    except Exception:
        final_size = 0

    _publish(self.request.id, {"type": "log", "message": f"Output verified: {final_size / (1024*1024):.2f} MB"})
    verify_pct = round((encoding_portion + finalize_portion*0.5)*100, 2)
    _publish(self.request.id, {"type": "progress", "progress": verify_pct, "phase": "finalizing"})
    try:
        _update_task_state("PROGRESS", {"progress": verify_pct, "phase": "finalizing"})
    except Exception:
        pass

    _check_cancelled(task_id, "finalizing")
    target_bytes = int(float(target_size_mb) * 1024 * 1024) if target_size_mb else 0
    final_size_mb = round(final_size / (1024 * 1024), 2) if final_size else 0
    current_video_kbps = float(video_kbps)
    max_retries = 2

    if (not bitrate_mode) and target_bytes > 0:
        est_audio_bytes = (
            int((effective_audio_kbps * 1000.0 / 8.0) * duration)
            if (chosen_audio_codec is not None and duration > 0)
            else 0
        )
        prev_retry_stalled = False
        for retry_idx in range(1, max_retries + 1):
            if final_size <= target_bytes:
                break
            size_overage_percent = ((final_size - target_bytes) / max(target_bytes, 1)) * 100.0
            est_video_bytes = max(1, final_size - est_audio_bytes)
            target_video_bytes = max(1, target_bytes - est_audio_bytes)
            video_ratio = target_video_bytes / est_video_bytes
            adjusted_video_kbps = max(48, int(current_video_kbps * video_ratio * 0.96))

            if retry_idx >= 2 and prev_retry_stalled:
                adjusted_video_kbps = min(
                    adjusted_video_kbps,
                    max(48, int(current_video_kbps * 0.88)),
                )

            if adjusted_video_kbps >= int(current_video_kbps * 0.985) and current_video_kbps <= 50:
                _publish(self.request.id, {"type": "log", "message": (
                    f"⚠️ File is {size_overage_percent:.1f}% over target at minimum bitrate floor; "
                    f"keeping {final_size_mb:.2f} MB output."
                )})
                break
            if adjusted_video_kbps >= int(current_video_kbps):
                adjusted_video_kbps = max(48, int(current_video_kbps * 0.90))

            retry_maxrate_mult, retry_bufsize_mult = compute_retry_vbv_multipliers(
                retry_idx, maxrate_mult, bufsize_mult,
            )

            _publish(self.request.id, {"type": "log", "message": f"⚠️ File is {size_overage_percent:.1f}% over target ({final_size_mb:.2f} MB vs {progress_target_mb:.2f} MB)"})
            _publish(self.request.id, {"type": "log", "message": f"🔄 Retry attempt {retry_idx}/{max_retries} with optimized bitrate..."})
            _publish(self.request.id, {"type": "retry", "message": f"File too large ({final_size_mb:.2f} MB), re-encoding with optimized bitrate (attempt {retry_idx}/{max_retries})", "overage_percent": round(size_overage_percent, 1)})
            _publish(self.request.id, {"type": "log", "message": (
                f"Adjusted video bitrate: {int(current_video_kbps)} → {adjusted_video_kbps} kbps "
                f"(video ratio {video_ratio:.3f}×, VBV {retry_maxrate_mult:.2f}×/{retry_bufsize_mult:.2f}×)"
            )})

            retry_backup_path: str | None = None
            retry_staging_path: str | None = None
            try:
                retry_backup_path = f"{output_path}.oversized.{uuid.uuid4().hex}.bak"
                os.replace(output_path, retry_backup_path)
            except Exception as e:
                retry_backup_path = None
                retry_staging_path = f"{output_path}.retry.{uuid.uuid4().hex}{Path(output_path).suffix}"
                _publish(self.request.id, {"type": "log", "message": f"Could not move oversized output; retrying to a staging file: {e}"})

            _publish(self.request.id, {"type": "progress", "progress": 1.0, "phase": "encoding"})
            try:
                _update_task_state("PROGRESS", {"progress": 1.0, "phase": "encoding"})
            except Exception:
                pass

            retry_base = last_successful_cmd or cmd
            retry_cmd = replace_bitrate_args(
                retry_base,
                adjusted_video_kbps,
                maxrate_mult=retry_maxrate_mult,
                bufsize_mult=retry_bufsize_mult,
                strip_cq=True,
            )
            if retry_staging_path:
                retry_cmd[-1] = retry_staging_path

            _publish(self.request.id, {"type": "log", "message": f"Retry FFmpeg command: {' '.join(retry_cmd[:10])}..."})
            last_progress = 0.0
            stderr_lines.clear()
            _check_cancelled(task_id, "retrying")
            retry_two_pass = actual_encoder in (LIBX264, LIBX265)
            rc, was_cancelled = _run_encode_cmd(retry_cmd, actual_encoder, allow_two_pass=retry_two_pass)

            if was_cancelled:
                if retry_staging_path and os.path.exists(retry_staging_path):
                    try:
                        os.remove(retry_staging_path)
                    except OSError:
                        logger.warning("Could not remove canceled retry staging file: %s", retry_staging_path)
                if retry_backup_path and os.path.exists(retry_backup_path):
                    try:
                        if os.path.exists(output_path):
                            os.remove(output_path)
                        os.replace(retry_backup_path, output_path)
                    except Exception:
                        logger.warning("Could not restore oversized output after canceled retry: %s", output_path)
                raise JobCancellationRequested("Job canceled during retry")

            retry_output_path = retry_staging_path or output_path
            retry_output_valid = False
            try:
                retry_output_valid = os.path.exists(retry_output_path) and os.path.getsize(retry_output_path) > 0
            except OSError:
                retry_output_valid = False

            if rc != 0 or not retry_output_valid:
                if retry_staging_path and os.path.exists(retry_staging_path):
                    try:
                        os.remove(retry_staging_path)
                    except OSError:
                        logger.warning("Could not remove failed retry staging file: %s", retry_staging_path)
                if retry_backup_path and os.path.exists(retry_backup_path):
                    try:
                        if os.path.exists(output_path):
                            os.remove(output_path)
                        os.replace(retry_backup_path, output_path)
                        final_size = os.path.getsize(output_path)
                        final_size_mb = round(final_size / (1024 * 1024), 2)
                    except Exception:
                        logger.warning("Could not restore oversized output after failed retry: %s", output_path)
                _publish(self.request.id, {"type": "error", "message": f"Retry encode failed with return code {rc}. Keeping the verified output."})
                break

            if retry_staging_path:
                try:
                    os.replace(retry_staging_path, output_path)
                except Exception:
                    logger.exception("Could not promote successful retry staging file: %s", retry_staging_path)
                    _publish(self.request.id, {"type": "error", "message": "Retry output could not be promoted; keeping previous output."})
                    try:
                        if os.path.exists(retry_staging_path):
                            os.remove(retry_staging_path)
                    except OSError:
                        pass
                    break

            last_successful_cmd = retry_cmd.copy()
            current_video_kbps = float(adjusted_video_kbps)
            prev_final_size = final_size
            if retry_backup_path:
                try:
                    os.remove(retry_backup_path)
                except OSError:
                    logger.warning("Could not remove retry backup: %s", retry_backup_path)
            try:
                final_size = os.path.getsize(output_path)
                final_size_mb = round(final_size / (1024 * 1024), 2)
                new_overage = ((final_size - target_bytes) / max(target_bytes, 1)) * 100.0
                if final_size <= target_bytes:
                    _publish(self.request.id, {"type": "log", "message": f"✅ Retry successful! Final size: {final_size_mb:.2f} MB (under target)"})
                    break
                size_delta_ratio = (
                    (prev_final_size - final_size) / prev_final_size
                    if prev_final_size > 0
                    else 0.0
                )
                if retry_idx >= 2 and prev_final_size > 0 and abs(final_size - prev_final_size) / prev_final_size < 0.005:
                    _publish(self.request.id, {
                        "type": "log",
                        "message": (
                            "⚠️ Encoder reached its minimum size floor at the current resolution/FPS "
                            f"({final_size_mb:.2f} MB vs {progress_target_mb:.2f} MB). "
                            "Enable Auto-resolution or a Frame-rate cap to shrink further."
                        ),
                    })
                    break
                if size_delta_ratio < 0.01:
                    prev_retry_stalled = True
                    _publish(self.request.id, {
                        "type": "log",
                        "message": (
                            f"Retry {retry_idx}/{max_retries} output: {final_size_mb:.2f} MB "
                            f"({new_overage:+.1f}% vs target); tightening VBV and bitrate for next retry."
                        ),
                    })
                else:
                    prev_retry_stalled = False
                    _publish(self.request.id, {"type": "log", "message": f"Retry {retry_idx}/{max_retries} output: {final_size_mb:.2f} MB ({new_overage:+.1f}% vs target)"})
            except Exception:
                final_size = 0
                break
        else:
            if final_size > target_bytes:
                final_over = ((final_size - target_bytes) / max(target_bytes, 1)) * 100.0
                _publish(self.request.id, {"type": "log", "message": f"⚠️ File is {final_over:.1f}% over target after {max_retries} retries. Keeping best result."})
                _publish(self.request.id, {"type": "log", "message": f"📊 Final size: {final_size_mb:.2f} MB (target was {progress_target_mb:.2f} MB)"})
    
    encoder_telemetry.update({
        "actual_encoder": actual_encoder,
        "hardware_used": _is_hardware_encoder(actual_encoder),
        "fallback_occurred": fallback_occurred,
        "fallback_stage": fallback_stage,
        "fallback_reason": fallback_reason,
    })
    _publish_telemetry()
    stats = {
        "input_path": input_path,
        "output_path": output_path,
        # This is the encoder that produced the final output, which may be a
        # CPU encoder after a controlled hardware fallback.
        "encoder": actual_encoder,
        "requested_encoder": requested_encoder,
        "resolved_encoder": resolved_encoder,
        "actual_encoder": actual_encoder,
        "hardware_used": _is_hardware_encoder(actual_encoder),
        "fallback_occurred": fallback_occurred,
        "fallback_stage": fallback_stage,
        "fallback_reason": fallback_reason,
        "render_device": render_device,
        "hardware_device": render_device,
        "hardware_type": hw_info.get("type"),
        "decoder": dict(decoder_info),
        "duration_s": duration,
        "target_size_mb": target_size_mb,
        "final_size_mb": final_size_mb,
        "target_video_bitrate_kbps": int(video_kbps) if bitrate_mode else None,
    }
    
    # Advance progress before final save - 3/4 through finalization
    presave_pct = round((encoding_portion + finalize_portion*0.75)*100, 2)
    _publish(self.request.id, {"type": "progress", "progress": presave_pct, "phase": "finalizing"})
    try:
        _update_task_state("PROGRESS", {"progress": presave_pct, "phase": "finalizing"})
    except Exception:
        pass

    # Add to history if enabled
    try:
        # Default ON if variable not set
        history_enabled = os.getenv('HISTORY_ENABLED', 'true').lower() in ('true', '1', 'yes')
        if history_enabled:
            # Import here to avoid circular dependency (``sys`` is module-global; do not re-import
            # inside ``compress_video`` or nested functions break: NameError on ``sys.platform``).
            import importlib
            app_root = os.getenv("BACKEND_APP_ROOT", "/app")
            sys.path.insert(0, app_root)
            try:
                hm = importlib.import_module('backend.history_manager')
            except ModuleNotFoundError:
                # The source tree calls the package ``app`` while Docker
                # copies it to ``backend``.  The local desktop build keeps
                # the source package name, so use it as a safe fallback.
                hm = importlib.import_module('app.history_manager')
            
            # Get original file size
            original_size = os.path.getsize(input_path)
            original_size_mb = original_size / (1024*1024)
            
            filename = _history_filename(job_id, input_path)
            
            # Get compression duration (time taken)
            compression_duration = max(time.time() - start_ts, 0)
            
            # Derive container from output path
            container = 'mp4' if str(output_path).lower().endswith('.mp4') else 'mkv'
            
            hm.add_history_entry(
                filename=filename,
                original_size_mb=original_size_mb,
                compressed_size_mb=final_size_mb,
                video_codec=actual_encoder,
                audio_codec=chosen_audio_codec or 'none',
                target_mb=target_size_mb,
                preset=preset_val,
                duration=compression_duration,
                task_id=self.request.id,
                container=container,
                tune=tune_val,
                audio_bitrate_kbps=int(effective_audio_kbps),
                max_width=max_width,
                max_height=max_height,
                start_time=start_time,
                end_time=end_time,
                encoder=actual_encoder,
                output_filename=Path(output_path).name,
            )
    except Exception as e:
        # Don't fail the job if history fails
        _publish(self.request.id, {"type": "log", "message": f"Failed to save history: {str(e)}"})
    
    # 100% - Complete!
    _publish(self.request.id, {"type": "progress", "progress": 100.0, "phase": "done"})
    try:
        _update_task_state("SUCCESS", {"output_path": output_path, "progress": 100.0, "detail": "done", **stats})
    except Exception:
        pass
    logger.info(
        "compress_video DONE task_id=%s encoder=%s final=%sMB target=%sMB elapsed=%.1fs",
        self.request.id, actual_encoder, final_size_mb, target_size_mb,
        max(time.time() - start_ts, 0),
    )
    _publish(self.request.id, {"type": "done", "stats": stats})
    return stats
