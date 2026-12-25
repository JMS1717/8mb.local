<div align="center">

<img src="fastlane/metadata/android/en-US/images/icon.png" alt="8mb.local icon" width="88" height="88" />

# 8mb.local

**Drop a video. Pick a target size. Get a compact, share-ready file — 100% local.**

GPU-accelerated video compression for **Windows**, **macOS (Apple Silicon)**, **Android**, and **Linux Docker** (`amd64` & `arm64`).<br/>
Supports **AV1**, **HEVC (H.265)**, and **H.264** across NVIDIA NVENC, Intel QSV, AMD AMF, Windows Media Foundation, Apple VideoToolbox, Linux VAAPI, Android MediaCodec, and automatic CPU fallback.

[![Latest Release](https://img.shields.io/github/v/release/JMS1717/8mb.local?style=flat-square&color=4f46e5)](https://github.com/JMS1717/8mb.local/releases/latest)
[![Docker Hub](https://img.shields.io/docker/pulls/jms1717/8mblocal?style=flat-square&logo=docker&logoColor=white&color=0ea5e9)](https://hub.docker.com/r/jms1717/8mblocal)
[![CI](https://img.shields.io/github/actions/workflow/status/JMS1717/8mb.local/test.yml?branch=main&style=flat-square&label=CI)](https://github.com/JMS1717/8mb.local/actions/workflows/test.yml)
[![Android License: GPL-3.0-or-later](https://img.shields.io/badge/Android-GPL--3.0--or--later-10b981?style=flat-square)](android/LICENSE)
[![Core License: CC BY-NC 4.0](https://img.shields.io/badge/Core-CC%20BY--NC%204.0-64748b?style=flat-square)](LICENSE)

[Download](#get-8mblocal) · [Docker Quick Start](#docker-quick-start) · [Android & F-Droid](#android-standalone-app) · [Screenshots](#screenshots) · [Configuration](#configuration) · [REST API](docs/API.md) · [Video Demo](https://www.youtube.com/watch?v=1YDjDtZ21lc)

<br/>

<img src="docs/images/main.png" alt="8mb.local v144 dark-indigo main interface with preview, trim bar, and size presets" width="88%" />

</div>

---

## Get 8mb.local

Every platform shares the same target-size math, defaults (`19.7 MB` Discord-ready target), and hardware-first probing.

| Platform | How to get it | Hardware encoding | Guide |
| :--- | :--- | :--- | :--- |
| **Windows (`x64` & `ARM64`)** | Installer (`Setup.exe`), portable `.exe`, or Store `.msix` from [GitHub Releases](https://github.com/JMS1717/8mb.local/releases/latest) — no Docker, Python, or FFmpeg setup required | NVENC, Intel QSV, AMD AMF, Media Foundation + CPU fallback | [`windows/README.md`](windows/README.md) |
| **macOS (Apple Silicon)** | Native `.dmg` from [GitHub Releases](https://github.com/JMS1717/8mb.local/releases/latest) | Apple VideoToolbox + CPU fallback | [`macos/README.md`](macos/README.md) |
| **Android (`8.0+`)** | Signed `.apk` from [GitHub Releases](https://github.com/JMS1717/8mb.local/releases/latest) · F-Droid ready (`GPL-3.0-or-later`, zero `INTERNET` permission) | Native MediaCodec (AV1 / HEVC / H.264) + software fallback | [`android/README.md`](android/README.md) |
| **Linux / Server (Docker)** | Multi-arch `amd64` + `arm64` image on [Docker Hub](https://hub.docker.com/r/jms1717/8mblocal) (`jms1717/8mblocal:latest`, ~574 MB, FFmpeg `n8.1.4`) · [1-click Easypanel](https://easypanel.io/templates/8mblocal) | NVIDIA NVENC (driver `535+`), Intel QSV, Intel/AMD VAAPI + CPU fallback | [Docker Quick Start](#docker-quick-start) |

---

## Highlights

- **Exact size targeting on the first pass** — One-click presets (`4 MB`, `5 MB`, `8 MB`, `9.7 MB`, `19.7 MB`, `50 MB`, `100 MB`), custom MB targets, or fixed video bitrate mode. Tight VBV budgets, automatic 25% audio-budget capping, progressive retries when an output lands over target, bitrate-floor detection, and one-click low-bitrate suggestions (auto-resolution + 30 fps cap).
- **Validated hardware acceleration** — Startup probes run real test encodes rather than trusting `ffmpeg -encoders` listings, automatically selecting the best working hardware encoder and falling back cleanly to **SVT-AV1 (`v4.1.0`)**, **x265**, or **x264** when hardware is unavailable.
- **Fast everyday workflow** — Drag-and-drop or `Ctrl+V` paste, built-in **Preview & Trim** (`Space`, `I`, `O`, arrow shortcuts), parallel **Batch** uploads with cached ZIP downloads, **Audio-only (`.m4a`)** extraction, live SSE progress/logs, job cancellation, **Folder Watch**, and persistent history.
- **Share-ready playback everywhere** — MP4 `+faststart` and Apple-compatible `hvc1` HEVC tagging by default for reliable Discord, iOS, Safari, and web playback; optional MKV + Opus output.
- **Private & hardened** — 100% local processing with no cloud uploads or telemetry. All user-input `ffprobe`/`ffmpeg` calls enforce `-protocol_whitelist file` and a strict media-only `-format_whitelist`. The standalone Android app requests **no `INTERNET` permission** and uses Android's Photo Picker.

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <b>Live Compression & Pipeline Telemetry</b><br/>
      <img src="docs/images/compressing.png" alt="Live compression with progress and encoder pipeline" width="100%" />
    </td>
    <td align="center" width="50%">
      <b>Live Queue</b><br/>
      <img src="docs/images/queue.png" alt="Live job queue" width="100%" />
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <b>Settings & Codec Visibility</b><br/>
      <img src="docs/images/settings.png" alt="Settings panel" width="100%" />
    </td>
    <td align="center" width="50%">
      <b>GPU Support & Encoder Validation</b><br/>
      <img src="docs/images/encodertests.png" alt="Encoder validation tests" width="100%" />
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <b>Job History</b><br/>
      <img src="docs/images/history.png" alt="Compression history" width="100%" />
    </td>
    <td align="center" width="50%">
      <b>Advanced Options</b><br/>
      <img src="docs/images/advanced.png" alt="Advanced encoding options" width="100%" />
    </td>
  </tr>
</table>

<details>
<summary><b>Android app screenshots &amp; GPU Support view</b></summary>
<br/>
<table>
  <tr>
    <td align="center" width="25%"><img src="android/play/listing/en-US/graphics/phone-screenshots/01-main.png" alt="Android main screen" width="100%" /></td>
    <td align="center" width="25%"><img src="android/play/listing/en-US/graphics/phone-screenshots/02-codecs.png" alt="Android codecs" width="100%" /></td>
    <td align="center" width="25%"><img src="android/play/listing/en-US/graphics/phone-screenshots/03-advanced.png" alt="Android resolution and FPS" width="100%" /></td>
    <td align="center" width="25%"><img src="android/play/listing/en-US/graphics/phone-screenshots/04-preview.png" alt="Android preview and share" width="100%" /></td>
  </tr>
</table>
<p align="center">
  <img src="docs/images/gpulist.png" alt="GPU Support Reference" width="75%" />
</p>
</details>

---

## Docker Quick Start

Open **http://localhost:8001** after starting the container.

### NVIDIA GPU (`amd64`, driver 535+)

```bash
docker run -d \
  --name 8mblocal \
  --gpus all \
  -e NVIDIA_DRIVER_CAPABILITIES=compute,video,utility \
  -p 8001:8001 \
  -v ./uploads:/app/uploads \
  -v ./outputs:/app/outputs \
  jms1717/8mblocal:latest
```

> `-e NVIDIA_DRIVER_CAPABILITIES=compute,video,utility` is required so the NVIDIA Container Toolkit mounts NVENC libraries inside the container.

### CPU Only (`amd64` or `arm64`)

```bash
docker run -d \
  --name 8mblocal \
  -p 8001:8001 \
  -v ./uploads:/app/uploads \
  -v ./outputs:/app/outputs \
  jms1717/8mblocal:latest
```

### Docker Compose

| Profile | Command |
| :--- | :--- |
| **NVIDIA GPU (default)** | `docker compose up -d` |
| **CPU only** | `docker compose -f docker-compose.cpu.yml up -d` |
| **Intel QSV / AMD VAAPI (Linux `/dev/dri`)** | `docker compose -f docker-compose.vaapi.yml up -d` |
| **Linux ARM64 (CPU)** | `docker compose -f docker-compose.arm64.yml up -d` |
| **Linux ARM64 + VAAPI (`/dev/dri`)** | `docker compose -f docker-compose.arm64.yml -f docker-compose.arm64-vaapi.yml up -d` |

Update to the latest release anytime:

```bash
docker compose pull && docker compose up -d
```

<details>
<summary><b>Minimal <code>docker-compose.yml</code> snippet, Easypanel 1-click deploy, &amp; building from source</b></summary>

#### Minimal Compose (NVIDIA GPU)
```yaml
services:
  8mblocal:
    image: jms1717/8mblocal:latest
    container_name: 8mblocal
    ports:
      - "8001:8001"
    volumes:
      - ./uploads:/app/uploads
      - ./outputs:/app/outputs
      - ./.env:/app/.env  # optional
    gpus: all
    environment:
      - NVIDIA_DRIVER_CAPABILITIES=compute,video,utility
    restart: unless-stopped
```
*(Remove `gpus: all` and `NVIDIA_DRIVER_CAPABILITIES` for CPU-only hosts.)*

#### Easypanel (1-Click CPU Deploy)
In your Easypanel project: **+ Add Service → Templates → search "8MB Local" → Create** ([official template](https://easypanel.io/templates/8mblocal)).

<p align="center"><img src="docs/images/easypanel_deployed.png" alt="8mb.local on Easypanel" width="68%" /></p>

#### Build from Source
```bash
git clone https://github.com/JMS1717/8mb.local.git
cd 8mb.local
docker compose up -d --build          # NVIDIA GPU (default)
# or: docker compose -f docker-compose.cpu.yml up -d --build
```

</details>

---

## Android Standalone App

**No computer or server required.** The Android app is a native Kotlin + Jetpack Compose app built on AndroidX Media3 Transformer and MediaCodec:

- **100% offline & private** — no `INTERNET` permission, no ads, no analytics, no accounts, and no broad storage permission (uses Android's Photo Picker).
- **Desktop feature parity** — exact size targets (`19.7 MB` default), direct bitrate mode, real hardware codec probing (AV1 / HEVC / H.264), batch & Share-sheet compression, trimming, resolution/FPS caps, audio-only `.m4a` extraction, in-app preview before sharing, and automatic camera-roll saving (`DCIM/8mb.local` on Android 10+; Save As on Android 8–9).
- **FOSS & F-Droid ready** — licensed under [`GPL-3.0-or-later`](android/LICENSE) with full Fastlane store metadata in [`fastlane/metadata/android/en-US/`](fastlane/metadata/android/en-US/) and an F-Droid submission recipe in [`android/fdroid/`](android/fdroid/README.md).

See [`android/README.md`](android/README.md) for installation, hardware behavior, and physical-device test instructions.

---

## Configuration

Most settings (authentication, default presets, custom preset profiles, codec visibility, size buttons, retention hours, worker concurrency, and Folder Watch) can be managed live from **`/settings`** without restarting.

For Docker, mount a `.env` file at `/app/.env` or pass environment variables directly:

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `AUTH_ENABLED` | `false` | Enable HTTP Basic Auth (recommended whenever exposed beyond localhost/LAN) |
| `AUTH_USER` / `AUTH_PASS` | `admin` / *(empty)* | Credentials when `AUTH_ENABLED=true` |
| `FILE_RETENTION_HOURS` | `1` | Automatic cleanup window for outputs and history |
| `WORKER_CONCURRENCY` | `auto` | Parallel encode admission (`auto` adapts to live RAM/CPU/VRAM, or set `1..20`) |
| `MEDIA_STORAGE` | `auto` | Temporary upload staging: `auto` (RAM when budget fits, else disk), `memory`, or `disk` |
| `MEDIA_MEMORY_LIMIT_GB` | `10` | Per-app temporary upload RAM ceiling (not preallocated) |
| `MEDIA_SHM_SIZE` | `10g` | Docker `/dev/shm` ceiling used by Compose profiles |
| `SVTAV1_LP` | `auto` | SVT-AV1 thread-level parallelism (`auto` or `0..6`) |
| `CORS_ALLOW_ORIGINS` | *(empty)* | Optional comma-separated origins for cross-origin API callers |

The direct REST API (single/batch upload, status, SSE stream, cancel, download) is documented in [`docs/API.md`](docs/API.md). See [`docs/GPU_SUPPORT.md`](docs/GPU_SUPPORT.md) for detailed GPU compatibility.

<details>
<summary><b>Temporary memory storage (<code>/dev/shm</code> &amp; Windows RAM hint)</b></summary>

- **Linux / Docker:** `MEDIA_STORAGE=auto` writes transient uploads to `/dev/shm/8mb.local/uploads` when at least 512 MB and the configured `MEDIA_MEMORY_LIMIT_GB` budget are available, falling back to disk automatically. `MEDIA_SHM_SIZE` sets the tmpfs ceiling without preallocating RAM. Use `MEDIA_STORAGE=memory` to fail instead of spilling to disk, or `disk` to always stage on disk. Check active space with `docker compose exec 8mblocal df -h /dev/shm`.
- **Native Windows:** `auto` and `memory` modes apply `FILE_ATTRIBUTE_TEMPORARY` as a RAM-preferred OS cache hint (Windows may still flush under memory pressure).
- Transient API inputs are deleted automatically after encode/retries/fallback complete; settings (`state/`), history, Redis AOF (`redis-data/`), and finished outputs (`outputs/`) stay on persistent storage.

</details>

<details>
<summary><b>Folder Watch (automated directory compression)</b></summary>

Open **Folder Watch (Advanced)** at the bottom of `/settings` to poll a local, UNC, or mounted Linux folder:
- Waits until a file's size and `mtime` stay unchanged for **Stable seconds** (default `5s`; increase for slow network transfers) before queueing it through the normal compression worker.
- Supports recursive scanning, new-only vs. existing files, explicit preset profile, same-folder or specific-folder output, and `keep` / `move` / `delete` original behavior.
- Originals are only moved or deleted after the compressed output is non-empty and passes `ffprobe` validation.

</details>

<details>
<summary><b>Adaptive concurrency &amp; VRAM admission</b></summary>

`WORKER_CONCURRENCY=auto` derives a bounded ceiling from live RAM, physical CPU cores, and NVIDIA VRAM—without pre-reserving memory. Before each NVIDIA encode, the worker checks live free VRAM so queued jobs wait politely if another app is using the GPU, then resume as VRAM frees up. Manual numeric limits (`1..20`) can be set in `/settings` (manual cap changes require a container or desktop-app restart).

</details>

<details>
<summary><b>Reverse proxy configuration (Nginx / Traefik / Apache SSE)</b></summary>

Disable response buffering for `/api/stream/` so real-time Server-Sent Events progress reaches the browser immediately instead of appearing stuck at 0%:

**Nginx / Nginx Proxy Manager**
```nginx
location /api/stream/ {
    proxy_pass http://backend:8001;
    proxy_buffering off;
    proxy_cache off;
    proxy_set_header Connection '';
    chunked_transfer_encoding on;
}
```

**Traefik**
```yaml
labels:
  - "traefik.http.middlewares.no-buffer.buffering.maxRequestBodyBytes=0"
  - "traefik.http.middlewares.no-buffer.buffering.maxResponseBodyBytes=0"
  - "traefik.http.routers.8mblocal.middlewares=no-buffer"
```

**Apache**
```apache
<Location /api/stream/>
    ProxyPass http://backend:8001/api/stream/
    ProxyPassReverse http://backend:8001/api/stream/
    SetEnv proxy-sendchunked 1
    SetEnv proxy-interim-response RFC
</Location>
```

</details>

---

## Architecture

```mermaid
flowchart LR
  A[Browser / SvelteKit UI] -- Upload & SSE --> B(FastAPI Backend)
  B -- Enqueue --> C[Redis]
  D[Celery Worker + FFmpeg 8.1.4] -- Progress & Logs --> C
  B -- Pub/Sub Relay --> A
  D -- Outputs --> E[outputs/]
  A -- Download --> B
```

| Layer | Stack | Role |
| :--- | :--- | :--- |
| **Frontend** | SvelteKit 3 + Vite 8 + Tailwind | Drag-and-drop UI, preview/trim, size estimates, SSE progress/logs |
| **Backend API** | FastAPI | Upload staging, whitelisted `ffprobe`, SSE relay, downloads, Folder Watch |
| **Worker** | Celery + FFmpeg `n8.1.4` | GPU/CPU transcoding, two-pass/VBV sizing, automatic retries & fallback |
| **Transport** | Redis (Docker) / In-process queue (Desktop) | Job queue and live progress pub/sub |

Native **Windows** and **macOS** desktop builds package the exact same frontend, backend, worker, and FFmpeg pipeline into a single app with an in-process queue and native WebView—no Docker, Redis, Python, or Node.js required.

---

## Troubleshooting

<details>
<summary><b>Common issues &amp; quick diagnostic commands</b></summary>

| Symptom | Fix |
| :--- | :--- |
| **Container fails on `--gpus all`** (`nvidia-container-cli` error) | Host has no NVIDIA GPU or Toolkit. Remove `--gpus all` and `NVIDIA_*` env vars to run in CPU mode, or install the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html). |
| **NVENC missing** (`Cannot load libnvidia-encode.so.1`) | Pass `-e NVIDIA_DRIVER_CAPABILITIES=compute,video,utility` and ensure NVIDIA driver `535+` is installed on the host. |
| **Progress bar stuck at 0%** | Your reverse proxy is buffering SSE. Disable buffering on `/api/stream/` (see Reverse Proxy Configuration above). |
| **Permission denied on `uploads/` or `outputs/`** | Fix bind-mount ownership (`chown $USER:$USER uploads outputs`). |
| **Port 8001 already in use** | Remap host port, e.g. `-p 8080:8001`. |

```bash
docker ps | grep 8mblocal
docker logs -f 8mblocal
docker exec 8mblocal nvidia-smi
docker exec 8mblocal ffmpeg -hide_banner -encoders | grep -E 'nvenc|qsv|vaapi|svtav1|264|265'
```

</details>

---

## Community Instances

Public deployments run by community members. Open a PR to add yours:

| Site | Notes |
| :--- | :--- |
| [fits.video](https://fits.video/) | Free, open-source online compressor powered by 8mb.local |

---

## Development & Release Testing

<details>
<summary><b>Running tests, end-to-end validation, &amp; local multi-platform releases</b></summary>

### Automated Tests & E2E Harness

```bash
python -m pip install -r requirements.txt pytest httpx==0.27.2

# Unit & API tests
PYTHONPATH=. pytest worker/tests shared/tests tests
PYTHONPATH=backend-api:worker:. pytest backend-api/tests

# Disposable local end-to-end test (no Docker or GPU required)
PYTHONPATH=backend-api:worker:. python scripts/e2e_test.py --mode local --profile quick \
  --codecs libx264,h264_qsv,h264_vaapi,h264_nvenc

# Disposable Docker end-to-end test
docker build -t 8mb.local:e2e .
python scripts/e2e_test.py --mode docker --docker-image 8mb.local:e2e
```

### Version Synchronization & Local Windows/Docker Release

The root [`VERSION`](VERSION) file is the single source of truth across UI, API, Docker, Windows, macOS, and Android. Synchronize and verify with `scripts/set-version.ps1` and `scripts/check-version.ps1`, or run the full local release script on Windows:

```powershell
.\release-local.ps1 -Version 144.0.1.0 -DryRun   # Validate tools and plan
.\release-local.ps1 -Version 144.0.1.0           # Build EXE, Setup, MSIX, and Docker image
.\windows\test-release.ps1 -Build -Install       # Build, silently install/uninstall, and smoke-test
```

GitHub Actions workflows also build and publish multi-arch Docker images (`.github/workflows/docker-release.yml`), Windows x64/ARM64 + Store MSIX (`windows-exe.yml`), macOS ARM64 (`macos-arm64.yml`), signed Android APK/AAB (`android-release.yml`), and GitHub Releases (`github-release.yml`).

</details>

---

## Security, Privacy & License

- **Security:** User-input `ffprobe`/`ffmpeg` calls enforce `-protocol_whitelist file` and an explicit self-contained media `-format_whitelist`. Enable `AUTH_ENABLED=true` (or an authenticated reverse proxy/VPN) before exposing 8mb.local beyond localhost or a trusted LAN. To report a vulnerability privately, see [`SECURITY.md`](SECURITY.md).
- **Privacy:** All media processing happens locally on your hardware. The Android app requests no `INTERNET` permission. See [`PRIVACY.md`](PRIVACY.md).
- **License:**
  - **Android app (`android/`) and F-Droid store metadata (`fastlane/metadata/android/`):** [GNU General Public License v3.0 or later (`GPL-3.0-or-later`)](android/LICENSE).
  - **All other components (Docker, backend API, worker, frontend, Windows, macOS):** [Creative Commons Attribution-NonCommercial 4.0 International (`CC BY-NC 4.0`)](LICENSE). Commercial use requires a separate license — please contact the maintainer directly.

Pull requests and issues are welcome on [GitHub](https://github.com/JMS1717/8mb.local/issues).
