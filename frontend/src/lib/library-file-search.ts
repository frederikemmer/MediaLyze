import type { LucideIcon } from "lucide-react";
import {
  AudioLines,
  Captions,
  Clock3,
  BookOpen,
  FileText,
  Film,
  FolderSearch,
  Frame,
  Gauge,
  HardDrive,
  Languages,
  Package,
  Server,
  SlidersHorizontal,
  SunMedium,
  Waypoints,
} from "lucide-react";

import {
  LIBRARY_STATISTIC_DEFINITIONS,
  type LibraryStatisticId,
} from "./library-statistics-settings";

export type LibraryFileMetadataSearchField = LibraryStatisticId | "jellyfin_name";

export type LibraryFileSearchConfig = {
  field: "file" | LibraryFileMetadataSearchField;
  icon: LucideIcon;
  labelKey: string;
  placeholderKey: string;
  tooltipKey?: string;
  validate?: (value: string) => boolean;
};

const COMPARATOR_RE = /^\s*(>=|<=|>|<|=)?\s*(.*?)\s*$/;
const SIZE_RE = /^\s*(\d+(?:\.\d+)?)\s*([kmgt]?i?b|b)?\s*$/i;
const BITRATE_RE = /^\s*(\d+(?:\.\d+)?)\s*(bps|bit\/s|[kmgt]?bps|[kmgt]?b\/s|[kmgt]?bit\/s)?\s*$/i;
const DURATION_PART_RE = /(\d+(?:\.\d+)?)\s*([smhd])/gi;
const SCORE_RE = /^\d+$/;
const BIT_DEPTH_RE = /^\d+$/;
const COUNT_RE = /^\d+$/;

function isValidStructuredValue(value: string, checker: (rawValue: string) => boolean): boolean {
  const trimmed = value.trim();
  if (!trimmed) {
    return true;
  }

  return trimmed.split(",").every((segment) => {
    const candidate = segment.trim();
    if (!candidate) {
      return false;
    }

    const match = COMPARATOR_RE.exec(candidate);
    if (!match) {
      return false;
    }

    const rawValue = match[2].trim();
    if (!rawValue) {
      return false;
    }

    return checker(rawValue);
  });
}

function isValidSizeValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => SIZE_RE.test(rawValue));
}

function isValidDurationValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => {
    DURATION_PART_RE.lastIndex = 0;
    const matches = Array.from(rawValue.matchAll(DURATION_PART_RE));
    if (matches.length === 0) {
      return false;
    }

    const normalizedSource = rawValue.replace(/\s+/g, "").toLowerCase();
    const normalizedMatches = matches.map((match) => match[0].replace(/\s+/g, "").toLowerCase()).join("");
    return normalizedSource === normalizedMatches;
  });
}

function isValidQualityScoreValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => {
    if (!SCORE_RE.test(rawValue)) {
      return false;
    }
    const score = Number(rawValue);
    return Number.isInteger(score) && score >= 1 && score <= 10;
  });
}

function isValidBitrateValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => BITRATE_RE.test(rawValue));
}

function isValidBitDepthValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => BIT_DEPTH_RE.test(rawValue) && Number(rawValue) > 0);
}

function isValidCountValue(value: string): boolean {
  return isValidStructuredValue(value, (rawValue) => COUNT_RE.test(rawValue) && Number(rawValue) >= 0);
}

export const LIBRARY_FILE_SEARCH_PICKER_ICON = SlidersHorizontal;
const TEXT_FILTER_TOOLTIP_KEY = "libraryDetail.searchFields.textMatch.tooltip";

export const LIBRARY_FILE_SEARCH_CONFIGS: LibraryFileSearchConfig[] = [
  {
    field: "file",
    icon: FolderSearch,
    labelKey: "libraryDetail.searchFields.file.label",
    placeholderKey: "libraryDetail.searchFields.file.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "jellyfin_name",
    icon: Server,
    labelKey: "libraryDetail.searchFields.jellyfinName.label",
    placeholderKey: "libraryDetail.searchFields.jellyfinName.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "size",
    icon: HardDrive,
    labelKey: "libraryStatistics.items.size",
    placeholderKey: "libraryDetail.searchFields.size.placeholder",
    tooltipKey: "libraryDetail.searchFields.size.tooltip",
    validate: isValidSizeValue,
  },
  {
    field: "container",
    icon: Package,
    labelKey: "libraryStatistics.items.container",
    placeholderKey: "libraryDetail.searchFields.container.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "quality_score",
    icon: Gauge,
    labelKey: "libraryStatistics.items.qualityScore",
    placeholderKey: "libraryDetail.searchFields.qualityScore.placeholder",
    tooltipKey: "libraryDetail.searchFields.qualityScore.tooltip",
    validate: isValidQualityScoreValue,
  },
  {
    field: "bitrate",
    icon: Gauge,
    labelKey: "libraryStatistics.items.bitrate",
    placeholderKey: "libraryDetail.searchFields.bitrate.placeholder",
    tooltipKey: "libraryDetail.searchFields.bitrate.tooltip",
    validate: isValidBitrateValue,
  },
  {
    field: "audio_bitrate",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.audioBitrate",
    placeholderKey: "libraryDetail.searchFields.audioBitrate.placeholder",
    tooltipKey: "libraryDetail.searchFields.audioBitrate.tooltip",
    validate: isValidBitrateValue,
  },
  {
    field: "bit_depth",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.audioBitDepth",
    placeholderKey: "libraryDetail.searchFields.bitDepth.placeholder",
    tooltipKey: "libraryDetail.searchFields.bitDepth.tooltip",
    validate: isValidBitDepthValue,
  },
  ...[
    "audio_title",
    "audio_artist",
    "audio_album",
    "audio_album_artist",
    "audio_genre",
    "audio_date",
    "audio_disc",
    "audio_composer",
    "track_number",
    "bit_rate_mode",
    "has_embedded_cover",
  ].map((field) => ({
    field: field as LibraryFileMetadataSearchField,
    icon: AudioLines,
    labelKey: `libraryStatistics.items.${field}`,
    placeholderKey: `libraryDetail.searchFields.${field}.placeholder`,
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  })),
  {
    field: "audio_channels",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.audio_channels",
    placeholderKey: "libraryDetail.searchFields.audio_channels.placeholder",
    tooltipKey: "libraryDetail.searchFields.audio_channels.tooltip",
    validate: isValidBitDepthValue,
  },
  {
    field: "sample_rate",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.sample_rate",
    placeholderKey: "libraryDetail.searchFields.sample_rate.placeholder",
    tooltipKey: "libraryDetail.searchFields.sample_rate.tooltip",
    validate: isValidBitDepthValue,
  },
  {
    field: "chapter_count",
    icon: BookOpen,
    labelKey: "libraryStatistics.items.chapter_count",
    placeholderKey: "libraryDetail.searchFields.chapter_count.placeholder",
    tooltipKey: "libraryDetail.searchFields.chapter_count.tooltip",
    validate: isValidCountValue,
  },
  ...[
    "chapter_titles",
    "audiobook_narrator",
    "audiobook_author",
    "audiobook_publisher",
    "audiobook_series",
    "audiobook_series_part",
    "audiobook_description",
    "audiobook_copyright",
    "audiobook_asin",
    "audiobook_isbn",
    "audiobook_language",
    "audiobook_abridged",
  ].map((field) => ({
    field: field as LibraryFileMetadataSearchField,
    icon: BookOpen,
    labelKey: `libraryStatistics.items.${field}`,
    placeholderKey: `libraryDetail.searchFields.${field}.placeholder`,
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  })),
  {
    field: "video_codec",
    icon: Film,
    labelKey: "libraryStatistics.items.videoCodec",
    placeholderKey: "libraryDetail.searchFields.videoCodec.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "resolution",
    icon: Frame,
    labelKey: "libraryStatistics.items.resolution",
    placeholderKey: "libraryDetail.searchFields.resolution.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "hdr_type",
    icon: SunMedium,
    labelKey: "libraryStatistics.items.hdrProfile",
    placeholderKey: "libraryDetail.searchFields.hdr.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "duration",
    icon: Clock3,
    labelKey: "libraryStatistics.items.duration",
    placeholderKey: "libraryDetail.searchFields.duration.placeholder",
    tooltipKey: "libraryDetail.searchFields.duration.tooltip",
    validate: isValidDurationValue,
  },
  {
    field: "audio_codecs",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.audioCodecs",
    placeholderKey: "libraryDetail.searchFields.audioCodecs.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "audio_spatial_profiles",
    icon: AudioLines,
    labelKey: "libraryStatistics.items.audioSpatialProfiles",
    placeholderKey: "libraryDetail.searchFields.audioSpatialProfiles.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "audio_languages",
    icon: Languages,
    labelKey: "libraryStatistics.items.audioLanguages",
    placeholderKey: "libraryDetail.searchFields.audioLanguages.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "subtitle_languages",
    icon: Captions,
    labelKey: "libraryStatistics.items.subtitleLanguages",
    placeholderKey: "libraryDetail.searchFields.subtitleLanguages.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "subtitle_codecs",
    icon: FileText,
    labelKey: "libraryStatistics.items.subtitleCodecs",
    placeholderKey: "libraryDetail.searchFields.subtitleCodecs.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
  {
    field: "subtitle_sources",
    icon: Waypoints,
    labelKey: "libraryStatistics.items.subtitleSources",
    placeholderKey: "libraryDetail.searchFields.subtitleSources.placeholder",
    tooltipKey: TEXT_FILTER_TOOLTIP_KEY,
  },
];

const SEARCH_CONFIG_MAP = new Map(LIBRARY_FILE_SEARCH_CONFIGS.map((config) => [config.field, config]));

export const LIBRARY_METADATA_SEARCH_FIELDS = LIBRARY_FILE_SEARCH_CONFIGS
  .map((definition) => definition.field)
  .filter((field): field is LibraryFileMetadataSearchField => field !== "file");

export function getLibraryFileSearchConfig(field: "file" | LibraryFileMetadataSearchField): LibraryFileSearchConfig {
  return SEARCH_CONFIG_MAP.get(field) ?? LIBRARY_FILE_SEARCH_CONFIGS[0];
}

export function serializeLibraryFileSearchFilters(
  filters: Partial<Record<"file" | LibraryFileMetadataSearchField, string>>,
): string {
  const orderedEntries = [
    ["file", filters.file?.trim() ?? ""],
    ...LIBRARY_METADATA_SEARCH_FIELDS.map((field) => [field, filters[field]?.trim() ?? ""] as const),
  ].filter(([, value]) => value);

  return JSON.stringify(orderedEntries);
}

export function deserializeLibraryFileSearchFilters(
  value: string,
): Partial<Record<"file" | LibraryFileMetadataSearchField, string>> {
  if (!value) {
    return {};
  }

  try {
    const parsed = JSON.parse(value) as Array<[string, string]>;
    const filters: Partial<Record<"file" | LibraryFileMetadataSearchField, string>> = {};
    for (const [field, fieldValue] of parsed) {
      if (
        (field === "file" || LIBRARY_METADATA_SEARCH_FIELDS.includes(field as LibraryFileMetadataSearchField))
        && fieldValue
      ) {
        filters[field as "file" | LibraryFileMetadataSearchField] = fieldValue;
      }
    }
    return filters;
  } catch {
    return {};
  }
}

export function validateLibraryFileSearchField(
  field: LibraryFileMetadataSearchField,
  value: string,
): string | null {
  const config = getLibraryFileSearchConfig(field);
  if (!config.validate || config.validate(value)) {
    return null;
  }
  return `libraryDetail.searchFields.validation.${field}`;
}

export function syncMetadataSearchWidth(headerSearch: HTMLDivElement | null) {
  const panel = headerSearch?.closest<HTMLElement>(".library-layout-panel-analyzed-files");
  if (!headerSearch || !panel) return;

  const setWidth = (width: number) => panel.style.setProperty("--metadata-search-width", `${width}px`);
  setWidth(headerSearch.clientWidth);
  const observer = typeof ResizeObserver === "undefined"
    ? undefined
    : new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
  observer?.observe(headerSearch);

  return () => {
    observer?.disconnect();
    panel.style.removeProperty("--metadata-search-width");
  };
}
