"""Regression tests ensuring worker ffprobe and ffmpeg commands restrict input protocols and demuxers."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from shared.subprocess_utils import FFMPEG_FORMAT_WHITELIST, FFMPEG_PROTOCOL_WHITELIST
from worker.app.encoder import build_video_encode_command
from worker.app.ffmpeg_helpers import COLOR_METADATA_OPTIONS, remove_option_pairs, replace_bitrate_args
from worker.app.tasks import _build_two_pass_commands, build_audio_only_command
from worker.app.utils import ffprobe_info


def _assert_whitelisted_before(tc: unittest.TestCase, cmd: list[str], target_token: str) -> None:
    tc.assertIn("-protocol_whitelist", cmd)
    tc.assertIn("-format_whitelist", cmd)
    proto_idx = cmd.index("-protocol_whitelist")
    fmt_idx = cmd.index("-format_whitelist")
    target_idx = cmd.index(target_token)
    tc.assertEqual(cmd[proto_idx + 1], FFMPEG_PROTOCOL_WHITELIST)
    tc.assertEqual(cmd[fmt_idx + 1], FFMPEG_FORMAT_WHITELIST)
    tc.assertLess(proto_idx, target_idx)
    tc.assertLess(fmt_idx, target_idx)


def _create_sample_mp4(target: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=160x120:rate=24:duration=1",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(target),
        ],
        check=True,
        capture_output=True,
    )


class TestWorkerFfmpegInputWhitelist(unittest.TestCase):
    def test_ffprobe_info_applies_whitelist_to_primary_and_fallback_commands(self):
        captured: list[list[str]] = []
        valid_payload = json.dumps({
            "format": {"duration": "2.0", "tags": {}},
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 640, "height": 360},
            ],
        })

        def fake_run(cmd, *args, **kwargs):
            captured.append(list(cmd))
            if len(captured) == 1:
                return SimpleNamespace(returncode=1, stdout="", stderr="fallback trigger")
            return SimpleNamespace(returncode=0, stdout=valid_payload, stderr="")

        with patch("worker.app.utils.subprocess.run", side_effect=fake_run):
            info = ffprobe_info("/uploads/input.mp4")

        self.assertEqual(info["duration"], 2.0)
        self.assertEqual(len(captured), 2)
        for cmd in captured:
            _assert_whitelisted_before(self, cmd, "/uploads/input.mp4")

    def test_build_video_encode_command_includes_whitelist_before_input(self):
        cmd = build_video_encode_command(
            encoder="libx264",
            input_path="/uploads/in.mp4",
            output_path="/outputs/out.mp4",
            video_bitrate_kbps=1000,
            audio_codec="aac",
            audio_bitrate_kbps=128,
            start_time="1.0",
        )
        _assert_whitelisted_before(self, cmd, "-i")

    def test_build_audio_only_command_includes_whitelist_before_input(self):
        cmd, _codec, _kbps = build_audio_only_command(
            "/uploads/in.mp4",
            "/outputs/out.m4a",
            "/outputs/out.tmp.m4a",
            "aac",
            128,
            input_opts=["-ss", "2"],
        )
        _assert_whitelisted_before(self, cmd, "-i")

    def test_command_rewriters_preserve_whitelists(self):
        base = build_video_encode_command(
            encoder="libx264",
            input_path="/uploads/in.mp4",
            output_path="/outputs/out.mp4",
            video_bitrate_kbps=1000,
            audio_codec="aac",
            audio_bitrate_kbps=128,
            extra_flags=["-color_trc", "bt709"],
        )
        p1, p2 = _build_two_pass_commands(base, "/tmp/passlog", "libx264", "/outputs/out.mp4")
        _assert_whitelisted_before(self, p1, "-i")
        _assert_whitelisted_before(self, p2, "-i")

        no_color = remove_option_pairs(base, COLOR_METADATA_OPTIONS)
        _assert_whitelisted_before(self, no_color, "-i")

        retried = replace_bitrate_args(base, 700, strip_cq=True)
        _assert_whitelisted_before(self, retried, "-i")

    def test_all_worker_task_user_inputs_use_security_args(self):
        tasks_src = (Path(__file__).resolve().parents[1] / "app" / "tasks.py").read_text(encoding="utf-8")
        # Every `-i` targeting a user path in tasks.py must be immediately preceded by *ffmpeg_input_security_args().
        matches = list(re.finditer(r'"-i",\s*(input_path|path)\b', tasks_src))
        self.assertGreaterEqual(len(matches), 5)
        for match in matches:
            preceding = tasks_src[max(0, match.start() - 120):match.start()]
            self.assertIn(
                "*ffmpeg_input_security_args()",
                preceding,
                f"Missing *ffmpeg_input_security_args() before {match.group(0)}",
            )

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_live_worker_probe_and_encode_block_playlists_and_allow_valid_media(self):
        with tempfile.TemporaryDirectory(prefix="8mb-worker-sec-") as temp_dir:
            root = Path(temp_dir)
            secret = root / "secret.mp4"
            _create_sample_mp4(secret)

            m3u8 = root / "evil.m3u8"
            m3u8.write_text(
                f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXTINF:1.0,\nfile://{secret}\n#EXT-X-ENDLIST\n",
                encoding="utf-8",
            )
            ffconcat = root / "evil.mp4"
            ffconcat.write_text(f"ffconcat version 1.0\nfile '{secret.name}'\n", encoding="utf-8")

            for malicious in (m3u8, ffconcat):
                with self.assertRaises(RuntimeError):
                    ffprobe_info(str(malicious))

                evil_out = root / f"out_{malicious.stem}.mp4"
                enc_cmd = build_video_encode_command(
                    encoder="libx264",
                    input_path=str(malicious),
                    output_path=str(evil_out),
                    video_bitrate_kbps=200,
                    audio_codec="aac",
                    audio_bitrate_kbps=64,
                )
                proc = subprocess.run(enc_cmd, capture_output=True, text=True)
                self.assertNotEqual(proc.returncode, 0)

            info = ffprobe_info(str(secret))
            self.assertGreater(info["duration"], 0.5)
            self.assertTrue(info["has_video"])

            valid_out = root / "valid_out.mp4"
            enc_cmd = build_video_encode_command(
                encoder="libx264",
                input_path=str(secret),
                output_path=str(valid_out),
                video_bitrate_kbps=200,
                audio_codec="aac",
                audio_bitrate_kbps=64,
            )
            proc = subprocess.run(enc_cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertGreater(valid_out.stat().st_size, 0)

            audio_out = root / "valid_out.m4a"
            audio_cmd, _codec, _kbps = build_audio_only_command(
                str(secret), str(audio_out), str(audio_out), "aac", 64
            )
            proc_audio = subprocess.run(audio_cmd, capture_output=True, text=True)
            self.assertEqual(proc_audio.returncode, 0, proc_audio.stderr)
            self.assertGreater(audio_out.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
