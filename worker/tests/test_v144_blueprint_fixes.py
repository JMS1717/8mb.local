"""Regression tests for v144 worker, FFmpeg pipeline, and shared runtime fixes."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from shared import concurrency
from shared.local_runtime import record_worker_event, reset_for_tests, task_snapshot
from worker.app.ffmpeg_helpers import replace_bitrate_args
from worker.app.hw_detect import choose_best_codec
from worker.app.media_metadata import is_hdr_metadata, source_color_metadata_args
from worker.app.startup_tests import run_startup_tests
from worker.app.tasks import (
    _build_two_pass_commands,
    _resolve_cuda_scale_filter,
    build_audio_only_command,
    build_encoder_preset_and_rc_flags,
    compute_effective_audio_budget,
    compute_gop_size,
    compute_initial_vbv_and_safety,
    compute_retry_vbv_multipliers,
    cuda_decode_allowed,
    friendly_ffmpeg_error_hint,
)
from worker.app.utils import (
    calc_bitrates,
    ffprobe_info,
    infer_rotation_from_display_aspect_ratio,
    infer_rotation_quicktime_landscape_storage,
)


class TestChooseBestCodecHwFirst(unittest.TestCase):
    def test_pre_av1_gpu_prefers_hevc_hw_over_cpu_libsvtav1(self):
        hw_info = {
            "type": "nvidia",
            "available_encoders": {
                "av1": "libsvtav1",
                "hevc": "hevc_nvenc",
                "h264": "h264_nvenc",
            },
        }
        cache = {
            "libsvtav1:": True,
            "hevc_nvenc:": True,
            "h264_nvenc:": True,
        }
        best = choose_best_codec(hw_info, encoder_test_cache=cache)
        self.assertTrue(best["hardware"])
        self.assertEqual(best["encoder"], "hevc_nvenc")

    def test_untested_hw_preferred_over_validated_cpu(self):
        hw_info = {
            "type": "intel_qsv",
            "available_encoders": {
                "av1": "libsvtav1",
                "hevc": "hevc_qsv",
                "h264": "h264_qsv",
            },
        }
        cache = {"libsvtav1:": True}
        best = choose_best_codec(hw_info, encoder_test_cache=cache)
        self.assertTrue(best["hardware"])
        self.assertEqual(best["encoder"], "hevc_qsv")

    def test_cpu_fallback_prefers_h264_over_av1(self):
        hw_info = {
            "type": "cpu",
            "available_encoders": {
                "av1": "libsvtav1",
                "hevc": "libx265",
                "h264": "libx264",
            },
        }
        cache = {"libsvtav1:": True, "libx265:": True, "libx264:": True}
        best = choose_best_codec(hw_info, encoder_test_cache=cache)
        self.assertFalse(best["hardware"])
        self.assertEqual(best["encoder"], "libx264")


class TestExtraQualityAndRateControl(unittest.TestCase):
    _SVT = {"p1": "12", "p4": "8", "p7": "4"}
    _AOM = {"p1": "8", "p4": "5", "p7": "2"}

    def test_extraquality_target_size_has_no_conflicting_cq_flags(self):
        encoders = [
            "h264_nvenc", "hevc_nvenc", "av1_nvenc",
            "libx264", "libx265", "libsvtav1",
            "h264_qsv", "hevc_vaapi", "h264_amf",
        ]
        for enc in encoders:
            p_flags, _t_flags, two_pass = build_encoder_preset_and_rc_flags(
                enc, "extraquality", "hq",
                bitrate_mode=False,
                svt_preset_map=self._SVT,
                aom_cpu_used_map=self._AOM,
                svtav1_params=[],
                fps=30.0,
                cpu_threads=4,
            )
            for forbidden in ("-crf", "-cq", "-cq:v", "-b:v"):
                self.assertNotIn(forbidden, p_flags, f"{enc} emitted {forbidden}")
            if enc in ("libx264", "libx265"):
                self.assertTrue(two_pass)
                self.assertIn("slower", p_flags)
            if enc.endswith("_nvenc"):
                self.assertIn("-multipass", p_flags)
                self.assertIn("fullres", p_flags)
                self.assertIn("-spatial-aq", p_flags)
                self.assertIn("-temporal-aq", p_flags)
                self.assertIn("-rc-lookahead", p_flags)
            if enc == "libsvtav1":
                self.assertEqual(p_flags[p_flags.index("-preset") + 1], "4")
            if enc == "h264_qsv":
                self.assertIn("-extbrc", p_flags)
            if enc == "hevc_vaapi":
                self.assertIn("-rc_mode", p_flags)
                self.assertIn("VBR", p_flags)
            if enc == "h264_amf":
                self.assertIn("-vbaq", p_flags)
                self.assertIn("vbr_peak", p_flags)

    def test_nvenc_and_qsv_fast_presets_avoid_heavy_lookahead_and_multipass(self):
        p1_flags, _, _ = build_encoder_preset_and_rc_flags(
            "hevc_nvenc", "p1", "hq",
            bitrate_mode=False, svt_preset_map=self._SVT,
            aom_cpu_used_map=self._AOM, svtav1_params=[], fps=60.0,
        )
        self.assertEqual(p1_flags[p1_flags.index("-multipass") + 1], "disabled")
        self.assertNotIn("-rc-lookahead", p1_flags)
        self.assertNotIn("-spatial-aq", p1_flags)
        self.assertNotIn("-temporal-aq", p1_flags)

        p4_flags, _, _ = build_encoder_preset_and_rc_flags(
            "hevc_nvenc", "p4", "hq",
            bitrate_mode=False, svt_preset_map=self._SVT,
            aom_cpu_used_map=self._AOM, svtav1_params=[], fps=60.0,
        )
        self.assertEqual(p4_flags[p4_flags.index("-multipass") + 1], "disabled")
        self.assertNotIn("-rc-lookahead", p4_flags)
        self.assertNotIn("-temporal-aq", p4_flags)
        self.assertEqual(p4_flags[p4_flags.index("-spatial-aq") + 1], "1")

        p5_flags, _, _ = build_encoder_preset_and_rc_flags(
            "hevc_nvenc", "p5", "hq",
            bitrate_mode=False, svt_preset_map=self._SVT,
            aom_cpu_used_map=self._AOM, svtav1_params=[], fps=60.0,
        )
        self.assertEqual(p5_flags[p5_flags.index("-multipass") + 1], "qres")
        self.assertEqual(p5_flags[p5_flags.index("-rc-lookahead") + 1], "16")

        qsv_p4, _, _ = build_encoder_preset_and_rc_flags(
            "h264_qsv", "p4", "hq",
            bitrate_mode=False, svt_preset_map=self._SVT,
            aom_cpu_used_map=self._AOM, svtav1_params=[], fps=30.0,
        )
        self.assertNotIn("-extbrc", qsv_p4)

    def test_gop_clamped_to_60_300(self):
        self.assertEqual(compute_gop_size(5.0), 60)
        self.assertEqual(compute_gop_size(30.0), 150)
        self.assertEqual(compute_gop_size(120.0), 300)

    def test_replace_bitrate_strip_cq(self):
        cmd = ["ffmpeg", "-b:v", "2000k", "-maxrate", "3000k", "-bufsize", "5000k", "-crf", "18", "-cq:v", "19", "out.mp4"]
        updated = replace_bitrate_args(cmd, 900, maxrate_mult=1.5, bufsize_mult=2.5, strip_cq=True)
        self.assertNotIn("-crf", updated)
        self.assertNotIn("-cq:v", updated)
        self.assertIn("900k", updated)
        self.assertIn("1350k", updated)
        self.assertIn("2250k", updated)

    def test_two_pass_x265_escapes_windows_path(self):
        base = ["ffmpeg", "-i", "in.mp4", "-c:v", "libx265", "-b:v", "1000k", "-c:a", "aac", "-b:a", "96k", "-progress", "pipe:2", "out.mp4"]
        p1, p2 = _build_two_pass_commands(base, r"C:\Temp\passlog", "libx265", "out.mp4")
        self.assertIn("-x265-params", p1)
        stats_p1 = p1[p1.index("-x265-params") + 1]
        self.assertIn(r"C\:/Temp/passlog.log", stats_p1)
        self.assertIn("-x265-params", p2)
        self.assertIn("pass=2:", p2[p2.index("-x265-params") + 1])


class TestAudioOnlyCommand(unittest.TestCase):
    def test_non_m4a_omits_movflags_and_preserves_trim(self):
        cmd, a_codec, eff_kbps = build_audio_only_command(
            "in.mp4", "out.opus", "out.tmp.opus", "libopus", 192,
            input_opts=["-ss", "5"], duration_opts=["-t", "10"],
            target_size_mb=0.1, duration_s=10.0,
        )
        self.assertNotIn("-movflags", cmd)
        self.assertEqual(cmd[-1], "out.tmp.opus")
        self.assertIn("-ss", cmd)
        self.assertIn("-t", cmd)
        self.assertEqual(a_codec, "libopus")
        self.assertLess(eff_kbps, 192)
        self.assertGreaterEqual(eff_kbps, 32)

    def test_m4a_includes_faststart_pair(self):
        cmd, a_codec, _eff = build_audio_only_command(
            "in.mp4", "out.m4a", "out.tmp.m4a", "aac", 128,
        )
        idx = cmd.index("-movflags")
        self.assertEqual(cmd[idx + 1], "+faststart")
        self.assertEqual(a_codec, "aac")


class TestBitrateMathAndAudioBudget(unittest.TestCase):
    def test_muted_video_does_not_subtract_audio(self):
        eff, mono = compute_effective_audio_budget(
            128, "none", True, target_size_mb=8.0, duration_s=300.0, bitrate_mode=False,
        )
        self.assertEqual(eff, 0)
        self.assertFalse(mono)

        no_audio_eff, _ = compute_effective_audio_budget(
            128, "aac", False, target_size_mb=8.0, duration_s=300.0, bitrate_mode=False,
        )
        self.assertEqual(no_audio_eff, 0)

    def test_audio_steps_down_when_exceeding_25_percent_budget(self):
        eff, mono = compute_effective_audio_budget(
            128, "aac", True, target_size_mb=8.0, duration_s=300.0, bitrate_mode=False,
        )
        self.assertLessEqual(eff, 64)
        self.assertEqual(mono, eff <= 48)

    def test_calc_bitrates_accounts_for_overhead_and_never_emits_zero(self):
        total, video = calc_bitrates(1.0, 600.0, 128, mux_overhead=0.04)
        self.assertGreater(total, 0.0)
        self.assertGreaterEqual(video, 48.0)


class TestProbeRotationAndCudaGating(unittest.TestCase):
    def test_ffprobe_skips_attached_pic_and_extracts_extended_fields(self):
        payload = {
            "format": {"duration": "12.5", "tags": {"major_brand": "qt  "}},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "hevc",
                    "width": 1920,
                    "height": 1080,
                    "pix_fmt": "yuv420p10le",
                    "field_order": "progressive",
                    "sample_aspect_ratio": "1:1",
                    "display_aspect_ratio": "16:9",
                    "avg_frame_rate": "30/1",
                    "disposition": {"attached_pic": 0},
                },
                {
                    "codec_type": "video",
                    "codec_name": "mjpeg",
                    "width": 300,
                    "height": 300,
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "audio",
                    "codec_name": "aac",
                    "channels": 6,
                    "sample_rate": "48000",
                    "bit_rate": "192000",
                },
            ],
        }
        result = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch("worker.app.utils.subprocess.run", return_value=result):
            info = ffprobe_info("video.mov")
        self.assertEqual(info["video_codec"], "hevc")
        self.assertEqual(info["width"], 1920)
        self.assertEqual(info["height"], 1080)
        self.assertEqual(info["rotation_degrees"], 0)
        self.assertEqual(info["audio_codec"], "aac")
        self.assertEqual(info["audio_channels"], 6)
        self.assertEqual(info["audio_sample_rate"], 48000)
        self.assertEqual(info["field_order"], "progressive")
        self.assertEqual(info["sample_aspect_ratio"], "1:1")

    def test_quicktime_landscape_heuristic_disabled(self):
        self.assertEqual(
            infer_rotation_quicktime_landscape_storage({"major_brand": "qt  "}, 1920, 1080),
            0,
        )

    def test_dar_heuristic_skips_anamorphic_sar(self):
        self.assertEqual(
            infer_rotation_from_display_aspect_ratio(1920, 1080, "9:16", sar_str="4:3"),
            0,
        )
        self.assertEqual(
            infer_rotation_from_display_aspect_ratio(1920, 1080, "9:16", sar_str="1:1"),
            90,
        )

    def test_cuda_decode_gating_on_pix_fmt(self):
        self.assertTrue(cuda_decode_allowed("h264", "yuv420p", 0))
        self.assertFalse(cuda_decode_allowed("h264", "yuv444p", 0))
        self.assertFalse(cuda_decode_allowed("h264", "yuv420p10le", 0))
        self.assertTrue(cuda_decode_allowed("hevc", "yuv420p10le", 0))
        self.assertTrue(cuda_decode_allowed("hevc", "p010le", 0))
        self.assertFalse(cuda_decode_allowed("hevc", "yuv420p10le", 90))

    def test_cuda_scale_filter_resolution_prefers_scale_cuda(self):
        self.assertEqual(_resolve_cuda_scale_filter(" scale_cuda  scale_npp "), "scale_cuda")
        self.assertEqual(_resolve_cuda_scale_filter(" scale_npp "), "scale_npp")
        self.assertIsNone(_resolve_cuda_scale_filter(" scale "))

    def test_hdr_to_sdr_metadata_downgrade(self):
        hdr = {
            "video_color_space": "bt2020nc",
            "video_color_primaries": "bt2020",
            "video_color_transfer": "smpte2084",
            "video_color_range": "tv",
        }
        self.assertTrue(is_hdr_metadata(hdr))
        sdr_args = source_color_metadata_args(hdr, preserve_hdr=False)
        self.assertIn("bt709", sdr_args)
        self.assertNotIn("smpte2084", sdr_args)
        hdr_args = source_color_metadata_args(hdr, preserve_hdr=True)
        self.assertIn("smpte2084", hdr_args)


class TestProgressAndConcurrencyRuntime(unittest.TestCase):
    def setUp(self):
        reset_for_tests()

    def test_log_event_does_not_downgrade_progress_to_started(self):
        record_worker_event("task-p", {"type": "progress", "progress": 50.0, "phase": "encoding"})
        self.assertEqual(task_snapshot("task-p")["state"], "PROGRESS")
        record_worker_event("task-p", {"type": "log", "message": "some info"})
        self.assertEqual(task_snapshot("task-p")["state"], "PROGRESS")

    def test_concurrency_ttl_and_refresh_constants(self):
        self.assertEqual(concurrency.ADAPTIVE_LEASE_TTL_SECONDS, 90)
        self.assertEqual(concurrency.ADAPTIVE_LEASE_REFRESH_SECONDS, 20.0)
        self.assertEqual(concurrency.ADAPTIVE_GATE_REFRESH_SECONDS, 5.0)
        self.assertEqual(
            concurrency._consumer_nvenc_cap({"name": "NVIDIA GeForce RTX 3080", "driver_version": "560.94"}),
            8,
        )
        self.assertEqual(
            concurrency._consumer_nvenc_cap({"name": "NVIDIA GeForce GTX 1080", "driver_version": "535.12"}),
            5,
        )

    def test_friendly_ffmpeg_error_hints(self):
        self.assertIn("Disk is full", friendly_ffmpeg_error_hint(["No space left on device"]))
        self.assertIn("session limit", friendly_ffmpeg_error_hint(["OpenEncodeSessionEx failed"]))
        self.assertIn("even", friendly_ffmpeg_error_hint(["height not divisible by 2"]))
        self.assertIn("corrupt", friendly_ffmpeg_error_hint(["Invalid data found when processing input"]))

    def test_startup_tests_base_encoder_flag_on_encode_passed_only(self):
        hw_info = {
            "type": "nvidia",
            "available_types": ["nvidia"],
            "available_encoders": {"h264": "h264_nvenc"},
            "probe_generation": "gen-1",
        }

        class FakeRedis:
            def __init__(self):
                self.kv = {}

            def delete(self, *keys):
                for k in keys:
                    self.kv.pop(k, None)

            def setex(self, k, _ttl, v):
                self.kv[k] = v

        fake = FakeRedis()
        with (
            patch.dict("os.environ", {"LOCAL_RUNTIME": "1"}, clear=False),
            patch("shared.local_runtime.get_sync_redis", return_value=fake),
            patch("worker.app.startup_tests._wait_for_nv_runtime_ready", return_value=True),
            patch("worker.app.hw_detect.get_ffmpeg_inventory", return_value="h264_nvenc\nhevc_nvenc\nav1_nvenc\nlibx264\nlibx265\nlibsvtav1\n"),
            patch("worker.app.startup_tests.test_decoder", return_value=(False, "cuvid failed")),
            patch("worker.app.startup_tests.test_encoder_init", return_value=(True, "Encode OK")),
        ):
            run_startup_tests(hw_info)

        self.assertEqual(fake.kv.get("encoder_test:h264_nvenc"), "1")
        self.assertEqual(fake.kv.get("encoder_test:hevc_nvenc"), "1")


    def test_initial_vbv_and_safety_tuned_for_one_pass_hw(self):
        self.assertEqual(compute_initial_vbv_and_safety("hevc_nvenc", False), (1.10, 1.50, 0.95))
        self.assertEqual(compute_initial_vbv_and_safety("h264_nvenc", False), (1.10, 1.50, 0.95))
        self.assertEqual(compute_initial_vbv_and_safety("h264_qsv", False), (1.10, 1.50, 0.95))
        self.assertEqual(compute_initial_vbv_and_safety("hevc_nvenc", True), (1.50, 2.50, 1.00))
        self.assertEqual(compute_initial_vbv_and_safety("libx264", False), (1.50, 2.50, 1.00))

    def test_retry_vbv_multipliers_tighten_progressively(self):
        self.assertEqual(compute_retry_vbv_multipliers(1, 1.5, 2.5), (1.05, 1.25))
        self.assertEqual(compute_retry_vbv_multipliers(2, 1.5, 2.5), (1.00, 1.15))
        # Never loosen caller-provided tighter VBV limits
        self.assertEqual(compute_retry_vbv_multipliers(1, 1.0, 1.2), (1.0, 1.2))
        self.assertEqual(compute_retry_vbv_multipliers(2, 0.95, 1.1), (0.95, 1.1))


if __name__ == "__main__":
    unittest.main()
