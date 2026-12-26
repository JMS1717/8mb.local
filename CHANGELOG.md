# Changelog

## [v144.0.3] - 2026-12-26

### Android reliability, batch queue & encoding fixes

- Moved the batch compression queue and MediaStore output creation inside
  `CompressionService` so multi-video batches finish cleanly in the background
  without triggering `ForegroundServiceStartNotAllowedException` on Android 12+.
- Rounded scaled video dimensions to even pixel sizes via Media3
  `Presentation.createForShortSide(...).copyWithUnsetSideRoundedTo(2)` (and
  enforced even dimensions on odd-sized sources), fixing 240p and 480p H.264
  `ERROR_CODE_ENCODING_FORMAT_UNSUPPORTED` failures on 16:9 videos while
  preserving portrait/sideways orientation.
- Added explicit over-target Amber warnings (and `OVER TARGET` history badges)
  suggesting lowering resolution or trimming when an output still exceeds the
  target size after retries or reaches the 64 kbps bitrate floor, and bumped
  bitrate retries to 3.
- Replaced Media3's default frame-drop effect with `FrameRateCapEffect` for
  accurate fractional frame-rate caps (such as 30 -> 24 fps and 60 -> 24 fps).
- Preserved live batch queue, progress, Cancel button, and form selections
  across screen rotation via `CompressionService.uiState` (`StateFlow`) and
  `rememberSaveable`.
- Isolated per-item failures inside batches so one unreadable video is skipped
  without aborting the rest of the queue or trapping subsequent Compress runs.
- Fixed the stale `v143.0.0` header string (now reads `PackageInfo.versionName`),
  fixed `"Recent jobs"` contrast by wrapping the root layout in a dark `Surface`,
  and pinned `SystemBarStyle.dark` so status/navigation bar icons remain readable
  when the system is in light mode.
- Synchronized all platform versions to `144.0.3.0`.

## [v144.0.2] - 2026-12-25

### Android R8 shrinking & reproducible F-Droid builds

- Enabled R8 code minification (`isMinifyEnabled = true`) and resource
  shrinking (`isShrinkResources = true`) with ProGuard rules for Android
  release builds.
- Isolated the signed release Gradle build step in CI so GitHub Release APKs
  match F-Droid's source builds cleanly for reproducible-build verification.
- Updated F-Droid metadata (`android/fdroid/com.jms1717.eightmblocal.yml`) with
  `Binaries` and `AllowedAPKSigningKeys` for reproducible builds and removed
  redundant `WebSite` and `UpdateCheckData` fields.
- Synchronized all platform versions to `144.0.2.0`.

## [v144.0.1] - 2026-12-23

### Security hotfix

- Restricted all user-input `ffprobe` and `ffmpeg` invocations across the
  backend API, Celery worker (including two-pass, retry, and AV1 CUVID probe
  paths), and Windows CLI with `-protocol_whitelist file` and an explicit
  self-contained media `-format_whitelist` allowlist so playlist and
  indirect-reference demuxers (such as HLS `.m3u8`, `ffconcat`, DASH, IMF, and
  SDP) cannot read other local files or open remote protocols. Credit: Ugur
  Celik (`@ucsurf`).
- Hardened `.env` persistence (`write_env_file` / `update_auth_settings`) to
  reject newlines and null bytes in environment keys and values, returning
  HTTP 400 on invalid auth/password updates.
- Omitted `auth_user` from unauthenticated `GET /api/settings/auth` responses
  when authentication is enabled while preserving status checks and
  authenticated Settings UI behavior.
- Validated `end_time`-only trim requests and normalized `-ss`/`-t`/`-to`
  values to canonical decimal seconds before invoking FFmpeg.
- Added `SECURITY.md` with private vulnerability reporting instructions and
  deployment authentication guidance.
- Synchronized all platform versions to `144.0.1.0`.

## [v144] - 2026-12-21

### Faster, more accurate compression

- Tuned default hardware bitrate limits and headroom so clips fit under the
  target size on the first pass instead of triggering extra retries.
- Switched the default preset to `p3` (faster balanced mode, ~34% faster than
  `p4` with virtually identical quality) and moved heavier lookahead/multipass
  settings to `p5` and above.
- Added a one-click suggestion on the main page to enable Auto-resolution and a
  30 fps cap when a video's target bitrate is tight or very low.
- Kept standard MP4 `+faststart` and `hvc1` tagging by default for reliable
  Discord desktop, mobile, and web playback.
- Upgraded the Docker video stack (`FFmpeg n8.1.4`, `SVT-AV1 v4.1.0`,
  `dav1d 1.5.5`, `libva 2.22.0`), trimmed image size from ~1.01 GB to ~574 MB,
  and preserved NVIDIA driver `535.x` compatibility.

### Refreshed interface & usability

- Unified the dark-indigo design across Compress, Batch, Queue, History,
  Settings, GPU Support, video preview, and a new error page.
- Replaced the favicon and top-left header icon with a matching geometric `8`
  mark (mirrored to the Android adaptive launcher icon).
- Fixed the inverted icon on the empty Compression History screen and removed a
  duplicate estimate strip on the main page.
- Added live header/tab progress indicators, built-in preview and trim controls,
  faster Settings navigation, and clearer empty states.

### Reliability & platform parity

- Fixed hardware codec selection on older GPUs, fork-safe worker caches,
  UTF-8 subprocess handling, audio-only trimming/extensions, and stall watchdogs.
- Improved batch ZIP speed, queue polling speed, cleanup safety, startup checks,
  and graceful container shutdowns.
- Ported progressive retry logic, floor detection, friendly error hints,
  25% auto-audio cap, and updated adaptive launcher icon to Android (pending
  Gradle build and device testing).
- Synchronized all platform versions to `144.0.0.0`.

---

## [v143] - Unreleased

### Native ARM and mobile platforms

- Added native Windows ARM64 EXE, Inno installer, and MSIX builds alongside x64.
- Added a native Apple Silicon macOS app and DMG with Cocoa WebView and
  VideoToolbox acceleration.
- Added a standalone Android 8+ Kotlin/Jetpack Compose app using Media3,
  MediaCodec, Room history, Storage Access Framework output, and Android share.
- Expanded Android with a web-matched dark UI, native single/multiple Photo
  Picker, automatic batch queue, desktop defaults and size presets, direct
  bitrate, resolution/FPS controls, desktop auto-resolution and auto-audio
  planners, trim, mute, Opus/AAC, audio-only M4A, automatic MediaStore save,
  Save As, cancel, history, and share.
- Fixed Android 15/16 foreground-service startup so real Photo Picker exports
  reach the encoder, automatically rank working hardware codecs, distinguish
  hardware encode from decode, and save finished videos to `DCIM/8mb.local` in
  the camera roll by default.
- Matched the Android launcher artwork pixel-for-pixel to the installed desktop
  icon, with a full-bleed adaptive gradient and the desktop white glyph under
  OEM launcher masks, and added an in-app Media3 preview with
  playback controls before Share.
- Added native Linux ARM64 Docker builds, Compose configuration, CI artifacts,
  and a guarded multi-architecture manifest publishing workflow.

### Hardware codec verification

- Added Windows Media Foundation and Apple VideoToolbox encoder discovery,
  real one-frame initialization probes, UI/API visibility, startup tests, and
  controlled CPU fallback.
- Android configures, starts, and pins each MediaCodec candidate; hardware
  codecs are tried first and the encoder actually used is recorded.
- Added physical-device smoke scripts that assert the actual encoder and
  hardware-use telemetry for Windows ARM64 and Android.
- Android's no-touch smoke now synthesizes its own media, runs it through the
  real foreground service using MediaStore content URIs, proves a hardware-only
  encode using the automatically selected codec into the camera roll, and validates desktop-default Opus audio
  extraction.

### Release safeguards

- Added prominent Android installation guidance and plain-language release notes.
- Updated devalue, brace-expansion, and postcss-selector-parser security patches.
- Fixed Android CI setup after removal of the legacy SDK `tools` package.
- Refreshed expired Windows FFmpeg inputs and added checksum-verified release
  mirrors so approved releases can retain their exact build dependencies.
- Kept architecture-specific packaging and immutable ARM64 FFmpeg inputs.
- Added native architecture CI jobs and preserved manual confirmation and
  credential requirements for image publishing.
- Synchronized desktop, container, API, UI, and Android versions at 143.0.0.0.

---

## [v141] - 2026-08-17

This section describes the v141 release. The Microsoft Store submission was
approved. The GitHub commit and release publication are being prepared.

### Security and release workflow

- Fixed the transitive `cookie` advisory by enforcing patched `cookie 0.7.2`
  in the frontend lockfile and npm override.
- Added a required frontend `npm audit` stage to `release-local.ps1`.
- Added a dependency regression check that verifies the npm override, lockfile,
  and installed package all resolve to the patched cookie version.
- Extended the existing root `VERSION`-driven local release workflow with
  stronger synchronization checks and clearer incomplete-build reporting.
- Reduced Docker build context size by excluding local release outputs, build
  caches, frontend caches, and local state from `.dockerignore`.

### Codec and playback reliability

- Hardened saved codec visibility recovery so malformed or incomplete settings
  cannot hide every CPU fallback or crash startup.
- Preserved user-selected codec visibility and selections through hardware
  detection and application restart, with clear fallback when a selected
  hardware encoder is unavailable.

### Batch, queue, and cleanup reliability

- Added adaptive batch concurrency based on available system/GPU resources.
- Kept live progress streams reconnectable after transient network or backend
  interruptions so completed jobs do not appear stuck on the main or Queue
  pages.
- Moved batch archive creation off the API event loop and publish ZIPs
  atomically so downloads cannot observe partial files.
- Added collision-safe batch archive entries and improved batch download flow.
- Added Redis adaptive-concurrency lease renewal for long-running jobs.
- Improved dispatch ordering, temporary-file cleanup, history retention, and
  restart recovery for direct and Folder Watch jobs.

### Windows and storage

- Improved native Windows restart handling for saved media-storage,
  memory-budget, retention, history, concurrency, and logging settings.
- Expanded Windows download, settings, profile, and packaging smoke coverage.

### API and hardening

- Addressed GitHub issue #23 by documenting direct API use for single-file and
  batch workflows, including upload, compression, status, cancellation, and
  downloads. FastAPI's `/docs` and `/openapi.json` are also available.
- Addressed GitHub issue #37 by routing multipart and FFmpeg temporary files to
  the mounted uploads volume (`/app/uploads/.tmp`) instead of Docker's
  writable container layer. Automatic storage can use shared memory when safe
  and falls back to the mounted path. Targeted tests cover this behavior; a
  literal 20 GB endurance upload was not run.
- Tightened download/path containment checks.
- Protected settings reads consistently with the existing authentication mode.
- Hardened SPA fallback routing against traversal and API-path masking.
- Preserved the existing Folder Watch settings flow while adding safer pending
  job recovery after an API restart.

### Follow-up reliability fixes

- Recovered safely from malformed codec-visibility settings while preserving a
  usable CPU fallback.
- Restored persisted Folder Watch jobs after an API restart.
- Recorded direct and Folder Watch queue metadata before dispatch and cleaned
  partial direct-job metadata when persistence fails.
- Reloaded persisted native Windows media, memory-budget, retention, history,
  concurrency, and logging settings on application restart.

---

## [v138] - 2026-08-09

### Production hardening

- Added runtime-tested NVIDIA, Intel QSV, AMD/VAAPI, SVT-AV1, x264, and x265 detection with explicit CPU fallback when a hardware driver rejects an encoder.
- Hardened uploads, FFprobe validation, temporary-file cleanup, history persistence, downloads, batch ZIP paths, progress streaming, and local queue behavior.
- Added Docker CPU/VAAPI profiles, health checks, persistent state mounts, regression tests, and disposable HTTP E2E coverage.

### Native Windows release

- Added a portable executable and Inno Setup installer using the shared frontend/backend/worker code.
- The installer defaults to an all-users installation with a desktop shortcut and supports a current-user no-admin mode.

### Docker

- Release image: `jms1717/8mblocal:v138` and `jms1717/8mblocal:latest` (`BUILD_VERSION` **138**).

---

## [v137] - 2026-04-20

### UI

- **Encoder preset vs NVENC tuning:** Main, batch, and settings copy clarifies P1–P7 (effort toward target size/bitrate) vs **NVENC tuning** (quality vs latency); tune control is explained only for NVIDIA codecs.
- **Extra Quality:** Dropdown and contextual notes describe **constant quality (CRF/CQ)** behavior, that **output size is not guaranteed** vs target MB, and that **fixed video bitrate** mode falls back to **P6** (CQ conflicts with fixed kbps).

### Worker

- Fixed **`compress_video`** nested **`sys`** use (removed inner `import sys` that shadowed the module and caused `NameError` in nested FFmpeg helpers).

### SVT-AV1 encoder (fast CPU AV1)

- FFmpeg is now built with **`--enable-libsvtav1`** (via `libsvtav1-dev`, `libsvtav1enc-dev`) and ships **`libsvtav1enc1`** in the runtime image.
- Backend/worker stop aliasing `libsvtav1` to `libaom-av1`. `libsvtav1` is a first-class encoder and is the **preferred CPU AV1 fallback** (10×–50× faster than libaom at comparable quality for strict target-size ABR).
- `worker.tasks` has preset mappings for SVT-AV1 (numeric `-preset 0..13`) and for libaom-av1 (`-cpu-used 0..8`); no more "silent slow fallback" to libaom when the user picks SVT.
- Settings page exposes a separate **AV1 (SVT-AV1, fast)** visibility toggle alongside the existing **AV1 (libaom, slow)** toggle. New default preset profile: *AV1 8MB (SVT-AV1, CPU)*.

### Backend stability / responsiveness

- **Cleanup scheduler:** APScheduler now runs `cleanup_files` as a true coroutine; blocking `os.listdir`/`os.stat`/`os.remove` are offloaded to a thread via `asyncio.to_thread`. Duplicate `start_scheduler()` invocation (two schedulers firing every 15 min) fixed; double `import time` removed.
- **hw-info caching:** 60-second TTL + single-flight async lock. New `get_hw_info_cached_async()` / `get_hw_info_fresh_async()` wrap the blocking Celery RPC in `asyncio.to_thread`; `/api/hardware`, `/api/codecs/available`, `/api/system/capabilities`, `/api/system/encoder-tests`, `/api/diagnostics/gpu`, and the rerun endpoint no longer stall the event loop on the worker round-trip. Cache is invalidated after hardware-test reruns so operators see fresh results.

### `.env` footgun fix

- `docker-compose.yml` / `docker-compose.cpu.yml` now use the long-form bind with **`create_host_path: false`** so Docker will no longer silently create a `.env` *directory* when the file is missing on the host.
- `entrypoint.sh` detects an empty `/app/.env` directory (from prior runs) and recovers by replacing it with an empty file.
- New **`.env.example`** template committed at the repo root; copy to `.env` before first `docker compose up`.

### API routing

- SPA catch-all no longer masks 404s. Any unmatched path starting with `/api/`, `/healthz`, `/download/`, `/progress/`, `/stream/`, `/outputs/`, `/uploads/` now returns a real `404 Not Found` instead of a `200 OK` with the SPA's `index.html`.

### Logging

- New request-logging middleware emits per-request rid, method, path, status, and duration; unhandled exceptions log with full traceback and the request id is echoed back as `X-Request-ID`.
- Worker (Celery) hooks `task_prerun` / `task_postrun` / `task_failure` to log task boundaries; `compress_video` logs the full FFmpeg command, encoder choice, fallback decisions, and final size.
- `LOG_LEVEL`, `LOG_LEVEL_APP` (for `app.*` / `worker.*`), and `LOG_LEVEL_UVICORN` environment variables for fine-grained verbosity control.

### Docker

- **Docker Hub:** **`jms1717/8mblocal:latest`** and **`jms1717/8mblocal:v137`** (`BUILD_VERSION` **137**). Pull: `docker pull jms1717/8mblocal:v137` (or `:latest`).

---

## [v136] - 2026-04-17

### Portrait / display orientation

- **ffprobe** now uses **`-show_format` + `-show_streams`** (full stream JSON) so **Display Matrix** rotation is present for phone **HEVC/MP4** files where a narrow `-show_entries` query omitted it.
- **Rotation parsing** treats **`rotation` on any `side_data_list` entry** as authoritative (not only when `side_data_type` contains “display matrix”).
- When rotation is non-zero, the worker **avoids CUDA/NVDEC decode** for H.264/HEVC/AV1 paths so **decoder autorotation** runs; output dimensions match **display** size (e.g. **1080×1920**) instead of coded **1920×1080** for portrait clips stored with a −90° matrix.

### Target video bitrate

- Optional **`target_video_bitrate_kbps`**: compress to a fixed video bitrate (API, batch upload, and UI) instead of deriving rate only from target file size.

### Max frame rate (UI)

- **Max frame rate** cap control moved to **Advanced Options** on the main encode page (no longer beside Resolution).
- Cap choices extended through **120 fps** (24, 25, 30, 50, 60, 72, 90, 100, 120), with the same list on **Batch**, **Settings** (preset defaults), and shared **`$lib/fpsCap`** parsing for `localStorage`.

### Docker

- Default **`docker-compose.yml`** requests **`gpus: all`** (NVIDIA). Hosts without GPU passthrough can use **`docker-compose.cpu.yml`** (`docker compose -f docker-compose.cpu.yml up -d --build`).
- **Docker Hub:** **`jms1717/8mblocal:latest`** and **`jms1717/8mblocal:v136`** published for this release (`BUILD_VERSION` **136**). Pull: `docker pull jms1717/8mblocal:v136` (or `:latest`).

---

## [v135] - 2026-04-14

### Architecture: NVIDIA + CPU only

- **Removed Intel QSV, VAAPI, and AMD AMF** from the worker, API models, UI, and Docker image. In practice those paths **did not work reliably** in this app (container/driver friction, inconsistent behavior) and were **a poor fit for strict target-size / rate-control** encoding. The product now standardizes on **NVENC when available** and **CPU encoders** otherwise.
- **Worker** split into modules (`tasks.py`, `encoder.py`, `hw_detect.py`, `progress.py`, …); non-NVIDIA hardware branches deleted.
- **API** split into FastAPI routers under `backend-api/app/routers/`; shared helpers in `deps.py`.
- **Frontend** updated to match (no Intel/AMD UI); preset/codec and settings fixes as shipped in this branch.
- **Docs:** `docs/GPU_SUPPORT.md` rewritten for the NVENC+CPU model; see also `README.md`.

## [v134] - 2025-03-17

### ✨ Major Features

#### 🎯 Batch Processing Support
- **New `/api/batch/upload` endpoint**: Upload multiple video files at once with unified compression settings
- **Batch status tracking**: Monitor progress of all files in a batch with real-time updates
- **Batch UI page**: New `/batch` route with full batch management capabilities
- **Bulk ZIP download**: Download all completed outputs as a single ZIP file
- **Chain processing**: Leverages Celery chains for coordinated multi-job execution
- **Batch state management**: Tracks batch state (queued/running/completed/completed_with_errors/failed)
- **Per-item tracking**: Individual progress, error messages, and download URLs for each file

**Models Added:**
- `BatchItemStatus`: Individual file state in a batch (job_id, task_id, progress, download URL)
- `BatchCreateResponse`: Response when batch is created, includes all item details
- `BatchStatusResponse`: Full batch status with overall progress and per-item tracking

**Backend Improvements:**
- Batch enqueue rollback on Celery chain failure (cleans up files and metadata)
- Skipped item state propagation to job metadata
- Improved job metadata storage with TTL support
- Safe filename handling for batch uploads

**Frontend Improvements:**
- Batch upload UI with drag-and-drop or multi-file selection
- Real-time progress display for each batch item
- Details panel showing codec, bitrate, duration for preview
- Batch state visualization with status indicators
- ZIP download button for completed batches

### 🔧 Reliability & Compatibility Improvements

#### Intel QSV (Quick Sync Video) Robustness
- **Device-aware render node detection**: Automatically locates `/dev/dri` render nodes for QSV initialization
- **Multi-pattern QSV probing**: Tests 3 FFmpeg invocation patterns:
  1. With `-qsv_device` flag 
  2. Without hardware initialization flags
  3. With `-init_hw_device qsv=hw`
- **Startup test variants**: QSV encoders now validated across compatible FFmpeg configurations
- **QSV compatibility retry logic**: If QSV encode fails, automatically retries without strict hardware flags before CPU fallback
- **Device tracking**: Hardware detection now tracks `qsv_device` in result dictionary

**Benefits:**
- Works with different FFmpeg builds (some require `-qsv_device`, others work without flags)
- Handles cases where strict device initialization fails but fallback works
- Silent retry prevents premature CPU fallback on transient issues
- Better error messages when QSV is truly unavailable

#### Batch State Consistency
- **Rollback on enqueue failure**: If Celery chain fails to enqueue, all uploaded files are deleted and job metadata cleaned up
- **Skipped item sync**: When a batch item fails during chain execution, state is propagated to job metadata
- **Active job tracking**: Proper removal from `jobs:active` set on completion
- **TTL-based metadata cleanup**: Job metadata automatically expires after configurable period (default: 24 hours)

### 🏗️ Code Quality

- Helper functions for file handling: `_save_upload_file()`, `_is_video_upload()`, `_build_output_name()`
- Improved filename sanitization across upload and batch endpoints  
- Video extension validation for batch uploads
- Enhanced error handling for file size limits (413 status code)
- Timeout increased to 8s for QSV startup tests (was 5s)

### 📋 Configuration

**New Environment Variables:**
- `MAX_BATCH_FILES`: Maximum files per batch (default: 200)
- `BATCH_METADATA_TTL_HOURS`: Metadata retention for batch jobs (default: 24)

**Updated Constraints:**
- `MAX_UPLOAD_SIZE_MB`: Now enforced on both individual and batch uploads (default: 51200 MB)

### ✅ Tested & Validated

- ✓ Frontend production build passes (minor accessibility warnings pre-existing)
- ✓ Python syntax validation on all modified files
- ✓ FFmpeg binary confirmed: qsv/vaapi/cuda hwaccels; h264_qsv/hevc_qsv/av1_qsv encoders
- ✓ Batch chain rollback behavior
- ✓ Job metadata state consistency
- ✓ Multi-variant QSV probe logic

### 📝 Notes

- **Not Addressed**: Security hardening of cancel/clear endpoints (deferred per request; focus on reliability & compatibility)
- **Intel QSV on Windows WSL2**: QSV detection works correctly but device access requires Linux with `/dev/dri` exposed or Windows with NVIDIA CUDA
- **Batch Processing**: Batch chain failure handling ensures no orphaned uploads or metadata
- **Backward Compatibility**: All changes are additive; existing single-file upload still fully supported

### 🐛 Known Limitations

- QSV device unavailable in containerized envs without `/dev/dri` device mapping (expected behavior)
- Integration testing on actual Intel hardware recommended for QSV confirmation
- Batch UI requires JavaScript; no server-side rendering of progress

---

## Previous Releases
See git log for v133 and earlier changelogs.
