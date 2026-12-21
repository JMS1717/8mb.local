"""Targeted tests for v144 blueprint backend improvements."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import orjson
import pytest
from fastapi.testclient import TestClient

os.environ["AUTH_ENABLED"] = "false"

from app import cleanup, config, deps, folder_watch, history_manager, main, settings_manager
from app.routers import compress, download, stream, system


class TestSafeFilename:
    def test_strips_posix_and_windows_traversal(self):
        assert deps.safe_filename("../../etc/passwd") == "passwd"
        assert deps.safe_filename(r"C:\Users\bob\Videos\clip.mp4") == "clip.mp4"
        assert deps.safe_filename(r"..\..\evil\sub/clip.mkv") == "clip.mkv"

    def test_strips_control_and_ntfs_invalid_chars(self):
        assert deps.safe_filename('bad\x00\x07<>:"|?*.mp4') == "bad.mp4"
        assert deps.safe_filename("trailing. . .") == "trailing"
        assert deps.safe_filename("") == "upload.bin"
        assert deps.safe_filename(None) == "upload.bin"
        assert deps.safe_filename("..") == "upload.bin"

    def test_prefixes_windows_reserved_device_names(self):
        assert deps.safe_filename("CON") == "_CON"
        assert deps.safe_filename("nul.mp4") == "_nul.mp4"
        assert deps.safe_filename("COM1.mkv") == "_COM1.mkv"
        assert deps.safe_filename("lpt9.tar.gz") == "_lpt9.tar.gz"
        assert deps.safe_filename("console.mp4") == "console.mp4"

    def test_truncates_long_stem_preserving_extension(self):
        long_name = ("a" * 250) + ".mp4"
        result = deps.safe_filename(long_name)
        assert len(result) <= 150
        assert result.endswith(".mp4")


class TestConfigDefaults:
    def test_auth_enabled_and_cors_defaults(self):
        fresh = config.Settings(_env_file=None)
        assert fresh.AUTH_ENABLED is False
        assert fresh.CORS_ALLOW_ORIGINS == ""


class TestCleanupFailClosedAndTmpSweep:
    def test_cleanup_aborts_when_redis_fails(self, tmp_path: Path):
        uploads = tmp_path / "uploads"
        outputs = tmp_path / "outputs"
        uploads.mkdir()
        outputs.mkdir()
        old_file = outputs / "old.mp4"
        old_file.write_bytes(b"keep-me")
        old_ts = time.time() - 7200
        os.utime(old_file, (old_ts, old_ts))

        class _BrokenRedis:
            async def zrange(self, *_args, **_kwargs):
                raise RuntimeError("redis down")

        with (
            patch.object(cleanup, "UPLOADS_DIR", uploads),
            patch.object(cleanup, "OUTPUTS_DIR", outputs),
            patch.object(deps, "redis", _BrokenRedis()),
            patch.object(settings_manager, "get_retention_hours", return_value=1),
        ):
            asyncio.run(cleanup.cleanup_files())

        assert old_file.exists()

    def test_cleanup_protects_active_paths_and_sweeps_expired_tmp(self, tmp_path: Path):
        uploads = tmp_path / "uploads"
        outputs = tmp_path / "outputs"
        tmp_dir = uploads / ".tmp"
        tmp_dir.mkdir(parents=True)
        outputs.mkdir()

        active_out = outputs / "active.mp4"
        active_out.write_bytes(b"active")
        expired_out = outputs / "expired.mp4"
        expired_out.write_bytes(b"expired")
        old_tmp = tmp_dir / "abandoned.part"
        old_tmp.write_bytes(b"old")
        fresh_tmp = tmp_dir / "uploading.part"
        fresh_tmp.write_bytes(b"fresh")

        two_hours_ago = time.time() - 7200
        twenty_min_ago = time.time() - 1200
        os.utime(active_out, (two_hours_ago, two_hours_ago))
        os.utime(expired_out, (two_hours_ago, two_hours_ago))
        os.utime(old_tmp, (twenty_min_ago, twenty_min_ago))

        class _FakeRedis:
            async def zrange(self, *_args, **_kwargs):
                return ["task-active"]

            async def get(self, key):
                if key == "job:task-active":
                    return json.dumps({"output_path": str(active_out)})
                return None

        history_file = tmp_path / "history.json"
        lock_file = tmp_path / ".history.json.lock"
        with (
            patch.object(cleanup, "UPLOADS_DIR", uploads),
            patch.object(cleanup, "OUTPUTS_DIR", outputs),
            patch.object(cleanup, "MEMORY_UPLOADS_DIR", tmp_path / "no-shm"),
            patch.object(deps, "redis", _FakeRedis()),
            patch.object(settings_manager, "get_retention_hours", return_value=24),
            patch.object(history_manager, "HISTORY_FILE", history_file),
            patch.object(history_manager, "HISTORY_LOCK_FILE", lock_file),
        ):
            asyncio.run(cleanup.cleanup_files())

        assert active_out.exists()
        assert expired_out.exists()  # 2h < 24h retention
        assert not old_tmp.exists()  # 20m > 15m .tmp TTL
        assert fresh_tmp.exists()


class TestSettingsManagerConcurrencyAndMigration:
    def test_concurrent_preset_adds_do_not_clobber_each_other(self, tmp_path: Path):
        settings_file = tmp_path / "settings.json"
        errors: list[Exception] = []
        with patch.object(settings_manager, "SETTINGS_FILE", settings_file):
            settings_manager._ensure_defaults()

            def worker(idx: int) -> None:
                try:
                    settings_manager.add_preset_profile({
                        "name": f"Profile-{idx}",
                        "target_mb": 10 + idx,
                        "video_codec": "libx264",
                        "audio_codec": "aac",
                        "preset": "p4",
                        "audio_kbps": 128,
                        "container": "mp4",
                        "tune": "hq",
                    })
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            names = {p["name"] for p in settings_manager.get_preset_profiles()["profiles"]}

        assert errors == []
        for idx in range(12):
            assert f"Profile-{idx}" in names

    def test_folder_watch_state_uses_separate_file_and_migrates_legacy(self, tmp_path: Path):
        settings_file = tmp_path / "settings.json"
        state_file = tmp_path / "folder_watch_state.json"
        settings_file.write_text(json.dumps({
            "size_buttons": [8, 16],
            "folder_watch_state": {
                "/watch/old.mp4": {"task_id": "old-task", "status": "succeeded", "updated_at": 1.0}
            },
        }), encoding="utf-8")

        with (
            patch.object(settings_manager, "SETTINGS_FILE", settings_file),
            patch.object(settings_manager, "FOLDER_WATCH_STATE_FILE", state_file),
        ):
            migrated = settings_manager.get_folder_watch_state()
            assert "/watch/old.mp4" in migrated
            assert "folder_watch_state" not in json.loads(settings_file.read_text(encoding="utf-8"))
            assert state_file.exists()

            settings_manager.update_folder_watch_state(
                "/watch/new.mp4", {"task_id": "new-task", "status": "queued"}
            )
            state_after = json.loads(state_file.read_text(encoding="utf-8"))
            assert "/watch/old.mp4" in state_after
            assert "/watch/new.mp4" in state_after
            assert "folder_watch_state" not in json.loads(settings_file.read_text(encoding="utf-8"))

    def test_read_env_file_cache_invalidates_on_write(self, tmp_path: Path):
        env_file = tmp_path / ".env"
        with patch.object(settings_manager, "ENV_FILE", env_file):
            settings_manager.invalidate_env_cache()
            settings_manager.write_env_file({"AUTH_ENABLED": "false", "FOO": "bar"})
            assert settings_manager.read_env_file()["FOO"] == "bar"
            # Returned dict is a copy, mutating it must not corrupt the cache.
            copy_env = settings_manager.read_env_file()
            copy_env["FOO"] = "mutated"
            assert settings_manager.read_env_file()["FOO"] == "bar"
            # Writing invalidates immediately even within the same filesystem tick.
            settings_manager.write_env_file({"AUTH_ENABLED": "true", "FOO": "baz"})
            assert settings_manager.read_env_file()["FOO"] == "baz"


class TestDownloadHeadAndZipStored:
    def test_head_download_returns_content_length_without_body(self, tmp_path: Path):
        output = tmp_path / "video_8mblocal_12345678.mp4"
        output.write_bytes(b"0123456789abcdef")

        class _DoneResult:
            state = "SUCCESS"
            info = {"output_path": str(output)}

        client = TestClient(main.app)
        with (
            patch.object(download, "OUTPUTS_DIR", tmp_path),
            patch.object(download.celery_app, "AsyncResult", return_value=_DoneResult()),
        ):
            ok = client.head("/api/jobs/task-ok/download")
            assert ok.status_code == 200
            assert ok.headers["content-length"] == "16"
            assert ok.content == b""

        class _MissingResult:
            state = "PENDING"
            info = {}

        with (
            patch.object(download, "OUTPUTS_DIR", tmp_path),
            patch.object(download.celery_app, "AsyncResult", return_value=_MissingResult()),
            patch.object(download.redis, "get", new=AsyncMock(return_value=None)),
            patch.object(history_manager, "get_history_entry", return_value=None),
        ):
            missing = client.head("/api/jobs/task-missing/download")
            assert missing.status_code == 404

    def test_batch_zip_uses_zip_stored_and_reuses_cached_archive(self, tmp_path: Path):
        src = tmp_path / "clip.mp4"
        src.write_bytes(b"a" * 4096)
        tmp_zip = tmp_path / ".batch.tmp"
        final_zip = tmp_path / "batch.zip"
        meta_file = tmp_path / ".batch.zip.meta.json"

        wrote_first = download._write_batch_zip([src], tmp_zip, final_zip, meta_file)
        assert wrote_first is True
        with zipfile.ZipFile(final_zip) as zf:
            assert zf.getinfo("clip.mp4").compress_type == zipfile.ZIP_STORED

        wrote_second = download._write_batch_zip([src], tmp_zip, final_zip, meta_file)
        assert wrote_second is False

        src.write_bytes(b"b" * 5000)
        wrote_third = download._write_batch_zip([src], tmp_zip, final_zip, meta_file)
        assert wrote_third is True


class TestHistoryPaginationAndBounds:
    def test_history_endpoint_bounds_and_offset(self, tmp_path: Path):
        history_file = tmp_path / "history.json"
        lock_file = tmp_path / ".history.json.lock"
        with (
            patch.object(history_manager, "HISTORY_FILE", history_file),
            patch.object(history_manager, "HISTORY_LOCK_FILE", lock_file),
            patch.object(settings_manager, "get_history_enabled", return_value=True),
        ):
            for idx in range(5):
                history_manager.add_history_entry(
                    filename=f"f{idx}.mp4",
                    original_size_mb=10,
                    compressed_size_mb=5,
                    video_codec="libx264",
                    audio_codec="aac",
                    target_mb=5,
                    preset="p4",
                    duration=10,
                    task_id=f"task-{idx}",
                )
            client = TestClient(main.app)
            assert client.get("/api/history?limit=0").status_code == 422
            assert client.get("/api/history?limit=201").status_code == 422
            assert client.get("/api/history?offset=-1").status_code == 422

            page = client.get("/api/history?limit=2&offset=1")
            assert page.status_code == 200
            ids = [e["task_id"] for e in page.json()["entries"]]
            assert ids == ["task-3", "task-2"]


class TestReadyzAndQueueStatus:
    def test_readyz_reports_ok_and_503(self):
        client = TestClient(main.app)
        ok_redis = SimpleNamespace(ping=AsyncMock(return_value=True))
        with patch.object(system, "redis", ok_redis):
            resp = client.get("/readyz")
            assert resp.status_code == 200
            assert resp.json() == {"ok": True}

        bad_redis = SimpleNamespace(ping=AsyncMock(side_effect=ConnectionError("down")))
        with patch.object(system, "redis", bad_redis):
            resp = client.get("/readyz")
            assert resp.status_code == 503
            assert resp.json()["ok"] is False

    def test_queue_status_uses_mget_and_skips_recent_async_result(self):
        now = time.time()
        fresh_job = orjson.dumps({
            "task_id": "t-fresh",
            "job_id": "j-1",
            "filename": "a.mp4",
            "target_size_mb": 10.0,
            "video_codec": "libx264",
            "state": "running",
            "progress": 50.0,
            "created_at": now - 20,
            "started_at": now - 15,
            "last_progress_update": now - 2,
        }).decode()

        class _BatchRedis:
            mget_calls = 0

            async def zrange(self, *_args, **_kwargs):
                return ["t-fresh"]

            async def mget(self, keys):
                self.mget_calls += 1
                assert keys == ["job:t-fresh"]
                return [fresh_job]

            async def setex(self, *_args, **_kwargs):
                raise AssertionError("should not write back unchanged job")

        fake_redis = _BatchRedis()
        with (
            patch.object(compress, "redis", fake_redis),
            patch.object(compress.celery_app, "AsyncResult") as mock_ar,
        ):
            resp = asyncio.run(compress.queue_status())

        assert fake_redis.mget_calls == 1
        mock_ar.assert_not_called()
        assert resp.running_count == 1


class TestFfprobeAndStreamAndFolderWatch:
    def test_ffprobe_skips_attached_pic_and_extracts_metadata(self):
        payload = {
            "format": {"duration": "12.5"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "mjpeg",
                    "width": 500,
                    "height": 500,
                    "disposition": {"attached_pic": 1},
                },
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "bit_rate": "4000000",
                    "width": 1920,
                    "height": 1080,
                    "avg_frame_rate": "60/1",
                    "field_order": "progressive",
                    "sample_aspect_ratio": "1:1",
                    "disposition": {"attached_pic": 0, "timed_thumbnails": 0},
                },
                {
                    "codec_type": "video",
                    "codec_name": "png",
                    "width": 320,
                    "height": 180,
                    "disposition": {"timed_thumbnails": 1},
                },
            ],
        }
        result = SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
        with patch("app.deps.subprocess.run", return_value=result):
            info = deps.ffprobe(Path("movie.mp4"))

        assert info["width"] == 1920
        assert info["height"] == 1080
        assert info["video_codec"] == "h264"
        assert info["field_order"] == "progressive"
        assert info["sample_aspect_ratio"] == "1:1"
        assert info["video_fps"] == pytest.approx(60.0)

    def test_stream_bounded_queue_drops_oldest_non_critical(self):
        async def run():
            q: asyncio.Queue[str] = asyncio.Queue(maxsize=4)
            await stream._enqueue_bounded(q, json.dumps({"type": "telemetry", "task_id": "t"}))
            await stream._enqueue_bounded(q, json.dumps({"type": "log", "seq": 1}))
            await stream._enqueue_bounded(q, json.dumps({"type": "progress", "seq": 2}))
            await stream._enqueue_bounded(q, json.dumps({"type": "log", "seq": 3}))
            await stream._enqueue_bounded(q, json.dumps({"type": "done", "task_id": "t"}))
            items = [json.loads(q.get_nowait()) for _ in range(q.qsize())]
            return items

        items = asyncio.run(run())
        types = [i["type"] for i in items]
        assert "telemetry" in types
        assert "done" in types
        assert not any(i.get("seq") == 1 for i in items)

    def test_folder_watch_reconcile_skips_progress_and_tracks_pending_paths(self, tmp_path: Path):
        service = folder_watch.FolderWatchService()
        src = tmp_path / "clip.mp4"
        src.write_bytes(b"v")
        service._pending["t1"] = {
            "task_id": "t1",
            "input_path": str(src),
            "output_path": str(tmp_path / "out.mp4"),
            "status": "running",
        }
        service._pending_paths.add(folder_watch._key(src))
        service._stable["/vanished.mp4"] = (1, 1, 1.0)

        with patch.object(
            folder_watch.celery_app,
            "AsyncResult",
            return_value=SimpleNamespace(state="PROGRESS"),
        ):
            asyncio.run(service._reconcile_pending())

        assert "t1" in service._pending
        assert folder_watch._key(src) in service._pending_paths
