from __future__ import annotations

import unittest
from unittest.mock import patch

from shared import subprocess_utils


class TestHiddenProcessKwargs(unittest.TestCase):
    def test_windows_children_use_create_no_window(self):
        with (
            patch.object(subprocess_utils.sys, "platform", "win32"),
            patch.object(subprocess_utils.subprocess, "CREATE_NO_WINDOW", 0x08000000, create=True),
        ):
            self.assertEqual(
                subprocess_utils.hidden_process_kwargs(),
                {"creationflags": 0x08000000},
            )

    def test_non_windows_children_keep_normal_process_behavior(self):
        with patch.object(subprocess_utils.sys, "platform", "linux"):
            self.assertEqual(subprocess_utils.hidden_process_kwargs(), {})


class TestFfmpegInputSecurityArgs(unittest.TestCase):
    def test_whitelist_restricts_protocol_and_excludes_indirect_demuxers(self):
        args = subprocess_utils.ffmpeg_input_security_args()
        self.assertEqual(args[0], "-protocol_whitelist")
        self.assertEqual(args[1], "file")
        self.assertEqual(args[2], "-format_whitelist")
        allowed = set(args[3].split(","))
        for blocked in (
            "hls", "concat", "dash", "imf", "webm_dash_manifest",
            "image2", "image2pipe", "vobsub", "sdp", "rtsp", "rtp", "lavfi",
        ):
            self.assertNotIn(blocked, allowed)
        for required in (
            "mov", "mp4", "m4a", "3gp", "3g2", "mj2",
            "matroska", "webm", "avi", "asf", "mpeg", "mpegts",
            "flv", "mxf", "ogg", "rm", "gif", "wav", "flac", "mp3", "aac",
        ):
            self.assertIn(required, allowed)

    def test_returns_fresh_list_copy(self):
        first = subprocess_utils.ffmpeg_input_security_args()
        first.append("-extra")
        self.assertNotIn("-extra", subprocess_utils.ffmpeg_input_security_args())


if __name__ == "__main__":
    unittest.main()

