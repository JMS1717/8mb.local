/** Codec labels and groups shared by the single-file and batch screens. */
export type CodecGroup = 'nvidia' | 'intel' | 'amd' | 'windows' | 'apple' | 'vaapi' | 'cpu';

export type EncoderKind = 'nvenc' | 'qsv' | 'vaapi' | 'amf' | 'mf' | 'videotoolbox' | 'cpu' | 'unknown';

export type EncoderClassification = {
  kind: EncoderKind;
  hardware: boolean;
  label: string;
};

export type CodecOption = {
  value: string;
  label: string;
  group: CodecGroup;
};

export const CODEC_GROUPS: Array<{ key: CodecGroup; label: string }> = [
  { key: 'nvidia', label: 'NVIDIA NVENC' },
  { key: 'intel', label: 'Intel Quick Sync' },
  { key: 'amd', label: 'AMD AMF' },
  { key: 'windows', label: 'Windows Media Foundation' },
  { key: 'apple', label: 'Apple VideoToolbox' },
  { key: 'vaapi', label: 'Linux VAAPI' },
  { key: 'cpu', label: 'CPU / Software' },
];

export const CODEC_DEFINITIONS: CodecOption[] = [
  { value: 'av1_nvenc', label: 'AV1 (NVIDIA)', group: 'nvidia' },
  { value: 'hevc_nvenc', label: 'HEVC (H.265, NVIDIA)', group: 'nvidia' },
  { value: 'h264_nvenc', label: 'H.264 (NVIDIA)', group: 'nvidia' },
  { value: 'av1_qsv', label: 'AV1 (Intel Quick Sync)', group: 'intel' },
  { value: 'hevc_qsv', label: 'HEVC (H.265, Intel Quick Sync)', group: 'intel' },
  { value: 'h264_qsv', label: 'H.264 (Intel Quick Sync)', group: 'intel' },
  { value: 'av1_amf', label: 'AV1 (AMD AMF)', group: 'amd' },
  { value: 'hevc_amf', label: 'HEVC (H.265, AMD AMF)', group: 'amd' },
  { value: 'h264_amf', label: 'H.264 (AMD AMF)', group: 'amd' },
  { value: 'av1_mf', label: 'AV1 (Windows Media Foundation)', group: 'windows' },
  { value: 'hevc_mf', label: 'HEVC (Windows Media Foundation)', group: 'windows' },
  { value: 'h264_mf', label: 'H.264 (Windows Media Foundation)', group: 'windows' },
  { value: 'hevc_videotoolbox', label: 'HEVC (Apple VideoToolbox)', group: 'apple' },
  { value: 'h264_videotoolbox', label: 'H.264 (Apple VideoToolbox)', group: 'apple' },
  { value: 'av1_vaapi', label: 'AV1 (VAAPI)', group: 'vaapi' },
  { value: 'hevc_vaapi', label: 'HEVC (H.265, VAAPI)', group: 'vaapi' },
  { value: 'h264_vaapi', label: 'H.264 (VAAPI)', group: 'vaapi' },
  { value: 'libsvtav1', label: 'AV1 (SVT-AV1, CPU fallback)', group: 'cpu' },
  { value: 'libx265', label: 'HEVC (H.265, CPU)', group: 'cpu' },
  { value: 'libx264', label: 'H.264 (CPU)', group: 'cpu' },
];

export function availableCodecOptions(enabledCodecs: unknown): CodecOption[] {
  const enabled = new Set(
    Array.isArray(enabledCodecs) ? enabledCodecs.map((value) => String(value)) : [],
  );
  return CODEC_DEFINITIONS.filter((codec) => enabled.has(codec.value));
}

/** User-facing names for raw FFmpeg encoder tokens shown in diagnostics. */
export function encoderDisplayName(value: string): string {
  if (value === 'libsvtav1') return 'SVT-AV1 (FFmpeg: libsvtav1)';
  if (value === 'libx264') return 'H.264 CPU fallback (FFmpeg: libx264)';
  if (value === 'libx265') return 'HEVC CPU fallback (FFmpeg: libx265)';
  return value;
}

/** Canonical classification for encoder badges and diagnostics. */
export function classifyEncoder(value: unknown): EncoderClassification {
  const encoder = String(value || '').trim().toLowerCase();
  if (encoder.endsWith('_nvenc')) return { kind: 'nvenc', hardware: true, label: 'NVIDIA NVENC' };
  if (encoder.endsWith('_qsv')) return { kind: 'qsv', hardware: true, label: 'Intel Quick Sync' };
  if (encoder.endsWith('_vaapi')) return { kind: 'vaapi', hardware: true, label: 'VAAPI hardware' };
  if (encoder.endsWith('_amf')) return { kind: 'amf', hardware: true, label: 'AMD AMF' };
  if (encoder.endsWith('_mf')) return { kind: 'mf', hardware: true, label: 'Windows Media Foundation' };
  if (encoder.includes('videotoolbox')) return { kind: 'videotoolbox', hardware: true, label: 'Apple VideoToolbox' };
  if (encoder.startsWith('lib') || encoder.includes('cpu')) return { kind: 'cpu', hardware: false, label: 'CPU/software' };
  return { kind: 'unknown', hardware: false, label: 'software' };
}

export function codecIcon(group: CodecGroup): string {
  if (group === 'nvidia') return '🟢';
  if (group === 'intel') return '🔵';
  if (group === 'amd') return '🔴';
  if (group === 'vaapi') return '🟣';
  if (group === 'windows') return '🪟';
  if (group === 'apple') return '🍎';
  return '⚪';
}

/** Normalize backend hardware_type or codec group to a canonical vendor token. */
function normalizeGroupOrHardware(value: string): CodecGroup {
  const v = String(value || '').trim().toLowerCase();
  if (v.includes('nvidia') || v.includes('nvenc') || v.includes('cuda')) return 'nvidia';
  if (v.includes('intel') || v.includes('qsv')) return 'intel';
  if (v.includes('amf')) return 'amd';
  if (v.includes('vaapi')) return 'vaapi';
  if (v === 'amd') return 'amd';
  if (v.includes('windows') || v === 'mf' || v.includes('_mf')) return 'windows';
  if (v.includes('apple') || v.includes('videotoolbox') || v === 'macos') return 'apple';
  return 'cpu';
}

export function codecColor(group: string): string {
  const normalized = normalizeGroupOrHardware(group);
  if (normalized === 'nvidia') return '#22c55e';
  if (normalized === 'intel') return '#60a5fa';
  if (normalized === 'amd') return '#f87171';
  if (normalized === 'vaapi') return '#c084fc';
  if (normalized === 'windows') return '#38bdf8';
  if (normalized === 'apple') return '#d1d5db';
  return '#9ca3af';
}

export function formatHardwareType(hwType: string): string {
  const v = String(hwType || '').trim().toLowerCase();
  if (!v || v === 'cpu') return 'CPU';
  if (v === 'nvidia' || v === 'nvenc') return 'NVIDIA NVENC';
  if (v === 'intel_qsv' || v === 'qsv' || v === 'intel') return 'Intel QSV';
  if (v === 'amd_amf' || v === 'amf') return 'AMD AMF';
  if (v === 'amd_vaapi') return 'AMD VAAPI';
  if (v === 'intel_vaapi') return 'Intel VAAPI';
  if (v === 'vaapi') return 'VAAPI';
  if (v === 'windows' || v === 'mf' || v === 'windows_mf') return 'Windows MF';
  if (v === 'apple' || v === 'videotoolbox') return 'Apple VideoToolbox';
  return v.toUpperCase().replace(/_/g, ' ');
}
