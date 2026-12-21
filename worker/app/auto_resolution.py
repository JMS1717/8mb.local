from __future__ import annotations

from typing import Optional, Tuple


_CODEC_EFFICIENCY_MULTIPLIER: dict[str, float] = {
    "h264": 1.0,
    "hevc": 0.72,
    "h265": 0.72,
    "av1": 0.58,
}


def _codec_bpp_multiplier(codec: Optional[str]) -> float:
    value = str(codec or "h264").lower()
    if "av1" in value:
        return _CODEC_EFFICIENCY_MULTIPLIER["av1"]
    if "hevc" in value or "265" in value:
        return _CODEC_EFFICIENCY_MULTIPLIER["hevc"]
    return _CODEC_EFFICIENCY_MULTIPLIER["h264"]


def choose_auto_resolution(
    orig_width: Optional[int],
    orig_height: Optional[int],
    orig_video_kbps: Optional[float],
    target_video_kbps: float,
    min_height: int = 240,
    explicit_target_height: Optional[int] = None,
    fps: Optional[float] = None,
    codec: Optional[str] = None,
) -> Tuple[Optional[int], Optional[int]]:
    """
    Choose a reasonable target resolution constraint given original display
    dimensions, target video bitrate, and optional FPS/codec efficiency.

    The ladder is evaluated against the **short edge** (``min(w, h)``) so
    portrait phone videos (e.g. 1080x1920) are classified as 1080p rather than
    1920p. Returns ``(max_width, max_height)`` for FFmpeg scaling, or
    ``(None, None)`` when keeping the original resolution is best.
    """
    if not orig_width or not orig_height or orig_width <= 0 or orig_height <= 0:
        return (None, None)

    is_portrait = orig_height > orig_width
    short_edge = min(int(orig_width), int(orig_height))
    min_short = max(2, int(min_height))

    # If user explicitly requested a target short edge / height, respect it (no upscale).
    if explicit_target_height:
        target = max(min_short, int(explicit_target_height))
        if target >= short_edge:
            return (None, None)
        return (target, None) if is_portrait else (None, target)

    if target_video_kbps <= 0:
        if short_edge <= min_short:
            return (None, None)
        return (min_short, None) if is_portrait else (None, min_short)

    # Common short-edge ladder (progressive downscale)
    ladder = [2160, 1440, 1080, 720, 480, 360, 240]

    # Adjust target density thresholds by FPS (normalized to 30fps) and codec efficiency.
    eff_fps = float(fps) if fps and fps > 0 else 30.0
    eff_fps = max(15.0, min(eff_fps, 120.0))
    fps_scale = (eff_fps / 30.0) ** 0.5
    codec_mult = _codec_bpp_multiplier(codec)

    # Bits-per-pixel thresholds expressed as equivalent kbps per MPix @ 30fps H.264
    MIN_OK = 550.0 * fps_scale * codec_mult
    MIN_FALLBACK = 350.0 * fps_scale * codec_mult
    EXTREME_FLOOR = 220.0 * fps_scale * codec_mult

    def dims_for_short(s: int) -> tuple[float, float]:
        scale = min(1.0, float(s) / float(short_edge))
        return orig_width * scale, orig_height * scale

    def mp_for_short(s: int) -> float:
        w, h = dims_for_short(s)
        return (w * h) / 1_000_000.0

    def density_for_short(s: int) -> float:
        mp = mp_for_short(s)
        return float(target_video_kbps) / mp if mp > 0 else 0.0

    def bpp_for_short(s: int) -> float:
        w, h = dims_for_short(s)
        denom = w * h * eff_fps
        return (float(target_video_kbps) * 1000.0) / denom if denom > 0 else 0.0

    orig_density = density_for_short(short_edge)
    # Keep original dimensions whenever density is comfortably above MIN_OK
    # (or equivalent codec-adjusted bpp >= 0.045).
    if orig_density >= (MIN_OK * 1.15) or bpp_for_short(short_edge) >= (0.045 * codec_mult):
        return (None, None)

    try:
        orig_idx = next(i for i, s in enumerate(ladder) if s <= short_edge)
    except StopIteration:
        orig_idx = len(ladder) - 1

    if orig_density >= MIN_OK:
        allowed_drop = 1
    elif orig_density >= MIN_FALLBACK:
        allowed_drop = 2
    else:
        allowed_drop = len(ladder)

    chosen_short: Optional[int] = None
    for s in ladder:
        if s > short_edge:
            continue
        if density_for_short(s) >= MIN_OK:
            chosen_short = s
            break
    if chosen_short is None:
        for s in ladder:
            if s > short_edge:
                continue
            if density_for_short(s) >= MIN_FALLBACK:
                chosen_short = s
                break
    if chosen_short is None:
        chosen_short = min_short

    try:
        rec_idx = ladder.index(chosen_short)
    except ValueError:
        rec_idx = orig_idx
    max_drop_idx = min(orig_idx + allowed_drop, len(ladder) - 1)
    limited_idx = min(rec_idx, max_drop_idx)
    limited_short = max(ladder[limited_idx], min_short)

    # Soft floor preferences: keep 1080p for >=1440p sources when density is viable;
    # keep 720p for >=720p sources unless severely starved.
    if short_edge >= 1440 and limited_short < 1080:
        if density_for_short(1080) >= MIN_FALLBACK:
            limited_short = 1080
    if short_edge >= 720 and limited_short < 720:
        if density_for_short(720) >= EXTREME_FLOOR:
            limited_short = 720

    if limited_short >= short_edge:
        return (None, None)

    return (limited_short, None) if is_portrait else (None, limited_short)
