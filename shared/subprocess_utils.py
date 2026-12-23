"""Small cross-platform subprocess options shared by local runtimes."""
from __future__ import annotations

import subprocess
import sys


def hidden_process_kwargs() -> dict[str, int]:
    """Prevent console executables from flashing windows in the desktop app."""
    # Tests and embedded runtimes may report a Windows platform while running
    # on a non-Windows host.  The creation flag is only available on Windows;
    # keep the helper safe in that situation while preserving the native flag
    # for real Windows launches.
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


# Restrict FFmpeg/ffprobe untrusted media inputs to local files and explicit
# self-contained media demuxers. Excludes playlist, manifest, virtual-device,
# and indirect-reference demuxers (such as hls, concat, dash, imf,
# webm_dash_manifest, image2, vobsub, and sdp) so an uploaded file cannot
# reference other local files or open remote URLs.
FFMPEG_PROTOCOL_WHITELIST: str = "file"

FFMPEG_ALLOWED_DEMUXERS: tuple[str, ...] = (
    # Video and multi-track containers
    "mov", "mp4", "m4a", "3gp", "3g2", "mj2",
    "matroska", "webm",
    "avi",
    "asf", "asf_o",
    "mpeg", "mpegts",
    "flv",
    "mxf",
    "ogg",
    "rm",
    "gif", "apng",
    "dv", "nut", "ivf", "wtv", "gxf",
    # Audio-only containers and bitstreams (used by audio-only mode)
    "wav", "w64",
    "flac",
    "mp3",
    "aac",
    "aiff",
    "caf",
    "ac3", "eac3",
    "dts",
    "amr",
    "ape",
    "wv",
    "tta",
    "au",
    # Self-contained raw elementary video streams
    "h264", "hevc", "m4v", "mpegvideo", "mjpeg", "yuv4mpegpipe",
)

FFMPEG_FORMAT_WHITELIST: str = ",".join(FFMPEG_ALLOWED_DEMUXERS)


def ffmpeg_input_security_args() -> list[str]:
    """Return FFmpeg/ffprobe input options restricting protocols and demuxers."""
    return [
        "-protocol_whitelist", FFMPEG_PROTOCOL_WHITELIST,
        "-format_whitelist", FFMPEG_FORMAT_WHITELIST,
    ]

