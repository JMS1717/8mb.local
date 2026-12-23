"""Regression tests ensuring backend ffprobe and uploads block playlist/indirect demuxers."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ["AUTH_ENABLED"] = "false"

from fastapi.testclient import TestClient

from app import deps, main
from app.routers import upload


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


class TestFfprobeWhitelist(unittest.TestCase):
    def test_ffprobe_restricts_protocol_and_format_whitelist(self):
        captured: list[list[str]] = []

        def fake_run(cmd, *args, **kwargs):
            captured.append(list(cmd))
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Format not on whitelist")

        with patch("app.deps.subprocess.run", side_effect=fake_run):
            with self.assertRaisesRegex(RuntimeError, "Format not on whitelist"):
                deps.ffprobe(Path("/tmp/evil.m3u8"))

        self.assertEqual(len(captured), 1)
        cmd = captured[0]
        self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file")
        allowed = cmd[cmd.index("-format_whitelist") + 1].split(",")
        for blocked in ("hls", "concat", "dash", "imf", "webm_dash_manifest", "image2", "vobsub", "sdp"):
            self.assertNotIn(blocked, allowed)
        for required in ("mp4", "matroska", "webm", "rm", "gif", "ogg", "mp3", "wav", "flac", "aac"):
            self.assertIn(required, allowed)
        self.assertLess(cmd.index("-protocol_whitelist"), cmd.index("/tmp/evil.m3u8"))
        self.assertLess(cmd.index("-format_whitelist"), cmd.index("/tmp/evil.m3u8"))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_live_ffprobe_blocks_hls_and_ffconcat_while_allowing_real_mp4(self):
        with tempfile.TemporaryDirectory(prefix="8mb-ffprobe-sec-") as temp_dir:
            root = Path(temp_dir)
            secret = root / "secret.mp4"
            _create_sample_mp4(secret)

            m3u8 = root / "probe.m3u8"
            m3u8.write_text(
                f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n#EXTINF:1.0,\nfile://{secret}\n#EXT-X-ENDLIST\n",
                encoding="utf-8",
            )
            ffconcat_txt = root / "probe.ffconcat"
            ffconcat_txt.write_text(f"ffconcat version 1.0\nfile '{secret.name}'\n", encoding="utf-8")
            ffconcat_mp4 = root / "disguised.mp4"
            ffconcat_mp4.write_text(f"ffconcat version 1.0\nfile '{secret.name}'\n", encoding="utf-8")

            for malicious in (m3u8, ffconcat_txt, ffconcat_mp4):
                with self.assertRaises(RuntimeError, msg=f"{malicious.name} should be rejected"):
                    deps.ffprobe(malicious)

            info = deps.ffprobe(secret)
            self.assertGreater(info["duration"], 0.5)
            self.assertEqual(info["width"], 160)
            self.assertEqual(info["height"], 120)
            self.assertTrue(info["has_video"])
            self.assertTrue(info["has_audio"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe not installed")
    def test_upload_endpoint_rejects_hls_playlist_and_cleans_up_file(self):
        with tempfile.TemporaryDirectory(prefix="8mb-upload-sec-") as temp_dir:
            root = Path(temp_dir)
            upload_dir = root / "uploads"
            upload_dir.mkdir()
            secret = root / "secret.mp4"
            _create_sample_mp4(secret)

            playlist = (
                f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:10\n"
                f"#EXTINF:1.0,\nfile://{secret}\n#EXT-X-ENDLIST\n"
            ).encode("utf-8")

            with (
                patch.object(upload, "UPLOADS_DIR", upload_dir),
                patch.object(deps, "UPLOADS_DIR", upload_dir),
                patch.object(deps, "_DISK_UPLOADS_DIR", upload_dir),
                patch.object(deps, "_media_storage_mode", return_value="disk"),
            ):
                client = TestClient(main.app)
                bad_resp = client.post(
                    "/api/upload",
                    files={"file": ("probe.m3u8", playlist, "video/mp4")},
                )
                self.assertEqual(bad_resp.status_code, 400, bad_resp.text)
                self.assertEqual(list(upload_dir.iterdir()), [])

                good_resp = client.post(
                    "/api/upload",
                    files={"file": ("valid.mp4", secret.read_bytes(), "video/mp4")},
                )
                self.assertEqual(good_resp.status_code, 200, good_resp.text)
                payload = good_resp.json()
                self.assertGreater(payload["duration_s"], 0.5)
                self.assertEqual(payload["original_width"], 160)


if __name__ == "__main__":
    unittest.main()
