# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **8mb.local**, please report it privately rather than opening a public GitHub issue:

- Use **GitHub Private Vulnerability Reporting** under the repository's **Security** tab (preferred), or
- Contact the maintainer privately using the email listed in the repository commit history.

Please include enough detail to reproduce the issue (affected version or commit, steps, and impact). We will acknowledge receipt and work on a fix promptly.

## Deployment Guidance

- **Authentication:** `AUTH_ENABLED` defaults to `false` for convenient local and trusted-LAN use. If you expose 8mb.local on an untrusted network or the public internet, set `AUTH_ENABLED=true` with a strong `AUTH_USER`/`AUTH_PASS` (or place it behind an authenticated reverse proxy / VPN).
- **Keep FFmpeg up to date:** Media processing runs FFmpeg/ffprobe with strict `-protocol_whitelist` and `-format_whitelist` input allowlists, and keeping container images / desktop builds updated ensures upstream FFmpeg codec and demuxer fixes are applied.
