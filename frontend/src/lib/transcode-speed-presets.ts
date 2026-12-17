import type { TranscodeEncoderCapability, TranscodePresetDefinition, TranscodePresetStreamRule } from "./api";

export type PresetFamily = "x264" | "qsv" | "nvenc" | "amf" | "svtav1";
type PresetOption = { value: string; labelKey: string };

const X264_PRESETS: PresetOption[] = [
  { value: "ultrafast", labelKey: "ultrafast" },
  { value: "superfast", labelKey: "superfast" },
  { value: "veryfast", labelKey: "veryfast" },
  { value: "faster", labelKey: "faster" },
  { value: "fast", labelKey: "fast" },
  { value: "medium", labelKey: "medium" },
  { value: "slow", labelKey: "slow" },
  { value: "slower", labelKey: "slower" },
  { value: "veryslow", labelKey: "veryslow" },
];

const QSV_PRESETS: PresetOption[] = [
  { value: "veryfast", labelKey: "veryfast" },
  { value: "faster", labelKey: "faster" },
  { value: "fast", labelKey: "fast" },
  { value: "medium", labelKey: "medium" },
  { value: "slow", labelKey: "slow" },
  { value: "slower", labelKey: "slower" },
  { value: "veryslow", labelKey: "veryslow" },
];

const NVENC_PRESETS: PresetOption[] = [
  { value: "p1", labelKey: "p1" },
  { value: "p2", labelKey: "p2" },
  { value: "p3", labelKey: "p3" },
  { value: "p4", labelKey: "p4" },
  { value: "p5", labelKey: "p5" },
  { value: "p6", labelKey: "p6" },
  { value: "p7", labelKey: "p7" },
];

const AMF_PRESETS: PresetOption[] = [
  { value: "speed", labelKey: "speed" },
  { value: "balanced", labelKey: "balanced" },
  { value: "quality", labelKey: "qualityFirst" },
];

const SVT_AV1_PRESETS: PresetOption[] = [
  { value: "0", labelKey: "svt0" },
  { value: "2", labelKey: "svt2" },
  { value: "4", labelKey: "svt4" },
  { value: "6", labelKey: "svt6" },
  { value: "8", labelKey: "svt8" },
  { value: "10", labelKey: "svt10" },
  { value: "12", labelKey: "svt12" },
  { value: "13", labelKey: "svt13" },
];

const families = {
  x264: { label: "x264 / x265", options: X264_PRESETS },
  svtav1: { label: "SVT-AV1", options: SVT_AV1_PRESETS },
  qsv: { label: "Intel QSV", options: QSV_PRESETS },
  nvenc: { label: "NVIDIA NVENC", options: NVENC_PRESETS },
  amf: { label: "AMD AMF", options: AMF_PRESETS },
};

function familyForName(name: string): PresetFamily | null {
  if (name === "libx264" || name === "libx265") return "x264";
  if (name === "libsvtav1") return "svtav1";
  if (name.endsWith("_qsv")) return "qsv";
  if (name.endsWith("_nvenc")) return "nvenc";
  if (name.endsWith("_amf")) return "amf";
  return null;
}

export function encoderPresetFamily(encoder?: TranscodeEncoderCapability): PresetFamily | null {
  if (!encoder) return null;
  const family = familyForName(encoder.name.toLowerCase());
  const flag = family === "amf" ? "quality" : "preset";
  return encoder.options.some((option) => option.toLowerCase() === flag) ? family : null;
}

export function encoderPresetOptions(encoder?: TranscodeEncoderCapability): PresetOption[] {
  const family = encoderPresetFamily(encoder);
  return family ? families[family].options : [];
}

export function savedPresetGroups(rule: TranscodePresetStreamRule, mode: TranscodePresetDefinition["execution_mode"]) {
  const encoder = rule.encoder?.toLowerCase();
  if (encoder && !["auto", "automatic", "auto_hardware"].includes(encoder)) {
    const family = familyForName(encoder);
    return family ? [families[family]] : [];
  }
  const codec = rule.codec ?? "hevc";
  if (!["h264", "hevc", "h265", "av1"].includes(codec)) return [];
  const groups = [];
  if (mode !== "hardware_required") groups.push(codec === "av1" ? families.svtav1 : families.x264);
  if (mode !== "cpu_only") groups.push(families.qsv, families.nvenc, families.amf);
  // x264/x265 and QSV share values. Keep each selectable value unique.
  if (groups.includes(families.x264) && groups.includes(families.qsv)) {
    return [
      { label: "x264 / x265", options: X264_PRESETS.filter(x => !QSV_PRESETS.some(q => q.value === x.value)) },
      { label: "x264 / x265 / Intel QSV", options: QSV_PRESETS },
      families.nvenc, families.amf,
    ];
  }
  return groups;
}
