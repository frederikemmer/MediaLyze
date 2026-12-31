import { identityGeneration } from "../lib/access-session";
import { useOptionalNotifications } from "../lib/notifications";
import { preferenceStorage } from "../lib/preference-storage";
import { useAuth } from "../lib/auth";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  ChevronDown,
  ChevronRight,
  Clock3,
  EyeOff,
  Files,
  FileText,
  HardDrive,
  Hash,
  History,
  Layers3,
  PanelBottomClose,
  PanelLeftClose,
  PanelRightClose,
  PanelTopClose,
  Plus,
  Search,
  Trash2,
  X,
} from "lucide-react";
import type { CSSProperties, InputHTMLAttributes, KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode } from "react";
import {
  startTransition,
  useDeferredValue,
  useEffect,
  useEffectEvent,
  useCallback,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";

import { AsyncPanel } from "../components/AsyncPanel";
import { AnimatedSearchIcon, type AnimatedSearchIconHandle } from "../components/AnimatedSearchIcon";
import { ComparisonChartPanel } from "../components/ComparisonChartPanel";
import { DistributionChartPanel } from "../components/DistributionChartPanel";
import { DuplicatePanelEmptyState } from "../components/DuplicatePanelEmptyState";
import { EyeIcon } from "../components/EyeIcon";
import { EyeOffIcon } from "../components/EyeOffIcon";
import { FolderInputIcon } from "../components/FolderInputIcon";
import { GitCompareArrowsIcon } from "../components/GitCompareArrowsIcon";
import { DistributionList, type DistributionListEntry } from "../components/DistributionList";
import { historyQuery } from "../lib/history-query";
import { trackExplicitJobStart } from "../lib/notification-job-tracking";
import { LibraryHistoryPanel, readHistoryRangeSelection } from "../components/LibraryHistoryPanel";
import { JellyfinIcon } from "../components/JellyfinIcon";
import { LoaderPinwheelIcon } from "../components/LoaderPinwheelIcon";
import { SettingsIcon } from "../components/SettingsIcon";
import { StatisticPanelLayoutControls } from "../components/StatisticPanelLayoutControls";
import { StatisticPanelLayoutMigrationNotice } from "../components/StatisticPanelLayoutMigrationNotice";
import { StreamDetailsList } from "../components/StreamDetailsList";
import { SlidingTogglePill } from "../components/SlidingTogglePill";
import { SummaryMetrics } from "../components/SummaryMetrics";
import { TableViewSettingsEditor } from "../components/TableViewSettingsEditor";
import { TableQualityScore } from "../components/TableQualityScore";
import { TooltipTrigger } from "../components/TooltipTrigger";
import { useAppData } from "../lib/app-data";
import { shouldShowField } from "../lib/media-fields-catalog";
import {
  api,
  type ComparisonResponse,
  type DuplicateGroupPage,
  type DuplicateDetectionMode,
  type GroupedMediaTableEntry,
  type GroupedMediaTablePage,
  type GroupedSeriesTableRow,
  type LibraryHistoryResponse,
  type LibraryStatistics,
  type LibrarySummary,
  type MediaFileQualityScoreDetail,
  type MediaFileRow,
  type MediaFileSortKey,
  type MediaSeriesGroupedDetail,
  type MediaFileStreamDetails,
} from "../lib/api";
import { formatBitrate, formatBytes, formatCodecLabel, formatContainerLabel, formatDate, formatDuration } from "../lib/format";
import { isLibraryHistoryMetricId, type LibraryHistoryMetricId } from "../lib/history-metrics";
import { LruCache } from "../lib/lru-cache";
import { readSessionCache, writeSessionCache, type SessionCacheOptions } from "../lib/session-cache";
import { collapseHdrDistribution, formatHdrType } from "../lib/hdr";
import {
  LIBRARY_METADATA_SEARCH_FIELDS,
  deserializeLibraryFileSearchFilters,
  getLibraryFileSearchConfig,
  serializeLibraryFileSearchFilters,
  validateLibraryFileSearchField,
  type LibraryFileMetadataSearchField,
  syncMetadataSearchWidth,
} from "../lib/library-file-search";
import {
  getLibraryFileColumnWidths,
  saveLibraryFileColumnWidths,
  type LibraryFileColumnWidths,
} from "../lib/library-file-column-widths";
import {
  buildDefaultLibraryStatisticsSettings,
  cloneLibraryStatisticsSettings,
  getEnabledLibraryStatisticTableTooltipColumns,
  isLibraryStatisticDefinitionVisibleForLibraryType,
  LIBRARY_STATISTIC_DEFINITIONS,
  getLibraryStatisticNumericDistribution,
  getLibraryStatisticPanelItems,
  getLibraryStatisticsSettings,
  getVisibleLibraryStatisticTableColumns,
  saveLibraryStatisticsSettings,
  type LibraryStatisticId,
  type LibraryStatisticsSettings,
} from "../lib/library-statistics-settings";
import { buildNumericDistributionFilterExpression } from "../lib/numeric-distributions";
import {
  getComparisonFieldDefinitionsForLibraryType,
  getComparisonSelection,
  normalizeComparisonSelectionForLibraryType,
  sanitizeComparisonRenderer,
  saveComparisonSelection,
  type ComparisonSelection,
} from "../lib/statistic-comparisons";
import {
  InflightPageRequestGate,
  buildFilePageRequestKey,
  mergeUniqueFiles,
  resolveFileLoadTransition,
} from "../lib/paginated-files";
import {
  addStatisticPanelLayoutItem,
  buildDefaultStatisticPanelLayout,
  cloneStatisticPanelLayout,
  getStatisticPanelSizeConfigForItem,
  getAvailableStatisticPanelDefinitions,
  getStatisticPanelLayout,
  getStatisticPanelLayoutReadResult,
  moveStatisticPanelLayoutItem,
  removeStatisticPanelLayoutItem,
  resizeStatisticPanelLayoutItem,
  saveStatisticPanelLayout,
  type ExtraLibraryStatisticPanelId,
  type StatisticPanelLayoutId,
  updateStatisticPanelLayoutComparisonSelection,
} from "../lib/statistic-panel-layout";
import { useScanJobs } from "../lib/scan-jobs";

type FileColumnKey = MediaFileSortKey;
type SortDirection = "asc" | "desc";
type FileColumnRenderableRow = MediaFileRow | AnalyzedTableRow;

type GroupedAnalyzedFilesMetrics = {
  size_bytes: number;
  duration: number | null;
  container: string | null;
  video_codec: string | null;
  resolution: string | null;
  resolution_category_label: string | null;
  hdr_type: string | null;
  bitrate: number | null;
  audio_bitrate: number | null;
  jellyfin_play_count?: number | null;
  bit_depth?: number | null;
  audio_codecs: string[];
  audio_spatial_profiles: string[];
  audio_languages: string[];
  subtitle_languages: string[];
  subtitle_codecs: string[];
  subtitle_sources: string[];
  quality_score: number | null;
};

type GroupedAnalyzedFilesRow = {
  kind: "series" | "season";
  row_key: string;
  tree_depth: number;
  title: string;
  subtitle: string | null;
  episode_count: number;
  season_count: number | null;
  expanded: boolean;
  onToggle: () => void;
  metrics: GroupedAnalyzedFilesMetrics;
  loadingChildren?: boolean;
  loadingLabel?: string | null;
  errorMessage?: string | null;
};

type TreeFileRow = MediaFileRow & {
  row_key: string;
  tree_depth: number;
};

type AnalyzedTableRow = TreeFileRow | GroupedAnalyzedFilesRow;

type FileColumnSizing =
  | {
      mode: "content";
      minPx?: number;
      maxPx?: number;
    }
  | {
      mode: "flex";
      minPx: number;
      fr: number;
      maxPx?: number;
    };

type FileColumnDefinition = {
  key: FileColumnKey;
  labelKey: string;
  sizing: FileColumnSizing;
  sticky?: boolean;
  hideable?: boolean;
  measureValue: (row: FileColumnRenderableRow) => string;
  render: (row: FileColumnRenderableRow) => ReactNode;
};

type CachedFileList = {
  total: number | null;
  nextCursor: string | null;
  hasMore: boolean;
  items: MediaFileRow[];
};

type CachedGroupedFileList = {
  total: number | null;
  nextCursor: string | null;
  hasMore: boolean;
  items: GroupedMediaTableEntry[];
};

type FilePageLoadBehavior = {
  showFullLoader?: boolean;
  showInlineRefresh?: boolean;
};

type LibraryFileSearchFilters = Partial<Record<"file" | LibraryFileMetadataSearchField, string>>;
type DuplicatePanelViewMode = "all" | "filehash" | "filename" | "hidden";
type AnalyzedFileNameSource = "file" | "jellyfin";

type LibraryDetailTableState = {
  sortKey: FileColumnKey;
  sortDirection: SortDirection;
  baseSearch: string;
  selectedMetadataFields: LibraryFileMetadataSearchField[];
  fieldValues: Partial<Record<LibraryFileMetadataSearchField, string>>;
  appliedSearchFilters: LibraryFileSearchFilters;
};

type CaretStableSearchInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "onChange" | "type" | "value"> & {
  value: string;
  onValueChange: (value: string) => void;
};

type LibraryLayoutPanelDefinition =
  | {
      id: LibraryStatisticId;
      kind: "statistic";
      statisticDefinition: (typeof LIBRARY_STATISTIC_DEFINITIONS)[number];
      nameKey: string;
    }
  | {
      id: ExtraLibraryStatisticPanelId;
      kind: ExtraLibraryStatisticPanelId;
      nameKey: string;
    };

type VisibleLibraryLayoutPanel = {
  item: ReturnType<typeof getStatisticPanelLayout>["items"][number];
  definition: LibraryLayoutPanelDefinition;
};

const PAGE_SIZE = 100;
const FILE_SEARCH_DEBOUNCE_MS = 300;
const LOAD_MORE_THRESHOLD_ROWS = 40;
const ROW_ESTIMATE_PX = 54;
const OVERSCAN_ROWS = 12;
const FALLBACK_VISIBLE_ROWS = 50;
const HISTORY_SELECTED_METRIC_STORAGE_KEY = "medialyze-library-detail-history-selected-metric";
const HISTORY_RANGE_STORAGE_KEY = "medialyze-library-detail-history-range-selection";
const DEFAULT_HISTORY_METRIC: LibraryHistoryMetricId = "resolution_mix";
const HEADER_FONT_SIZE_PX = 12.48;
const BODY_FONT_SIZE_PX = 16;
const HEADER_FONT = `600 ${HEADER_FONT_SIZE_PX}px "Space Grotesk", system-ui, sans-serif`;
const BODY_FONT = `400 ${BODY_FONT_SIZE_PX}px "Space Grotesk", system-ui, sans-serif`;
const HEADER_LETTER_SPACING_PX = HEADER_FONT_SIZE_PX * 0.08;
const CELL_HORIZONTAL_PADDING_PX = 20;
const LIBRARY_DETAIL_TABLE_STATE_STORAGE_PREFIX = "medialyze-library-detail-table-state";
const MEDIA_FILE_SORT_KEYS = new Set<FileColumnKey>([
  "file",
  "container",
  "size",
  "video_codec",
  "resolution",
  "hdr_type",
  "duration",
  "bitrate",
  "audio_bitrate",
  "bit_depth",
  "audio_title",
  "audio_artist",
  "audio_album",
  "audio_album_artist",
  "audio_genre",
  "audio_date",
  "audio_disc",
  "audio_composer",
  "audio_channels",
  "sample_rate",
  "track_number",
  "bit_rate_mode",
  "has_embedded_cover",
  "chapter_count",
  "audiobook_narrator",
  "audiobook_author",
  "audiobook_publisher",
  "audiobook_series",
  "audiobook_series_part",
  "audiobook_description",
  "audiobook_copyright",
  "audiobook_language",
  "audiobook_abridged",
  "audiobook_asin",
  "audiobook_isbn",
  "audio_codecs",
  "audio_spatial_profiles",
  "audio_languages",
  "subtitle_languages",
  "subtitle_codecs",
  "subtitle_sources",
  "mtime",
  "last_analyzed_at",
  "quality_score",
]);
const SORT_INDICATOR_WIDTH_PX = 18;
const librarySummaryCache = new LruCache<string, LibrarySummary>(32, { ttlMs: 2 * 60 * 1000 });
const libraryStatisticsCache = new LruCache<string, LibraryStatistics>(16, { ttlMs: 5 * 60 * 1000 });
const libraryHistoryCache = new LruCache<string, LibraryHistoryResponse>(16, { ttlMs: 5 * 60 * 1000 });
const libraryComparisonCache = new LruCache<string, ComparisonResponse>(48, { ttlMs: 5 * 60 * 1000 });
const libraryDuplicateGroupsCache = new LruCache<string, DuplicateGroupPage>(16, { ttlMs: 2 * 60 * 1000 });
const libraryFileListCache = new LruCache<string, CachedFileList>(12, { ttlMs: 2 * 60 * 1000, maxWeight: 5000, weigh: (value) => value.items.length });
const libraryGroupedFileListCache = new LruCache<string, CachedGroupedFileList>(12, { ttlMs: 2 * 60 * 1000, maxWeight: 5000, weigh: (value) => value.items.length });
const librarySeriesGroupedDetailCache = new LruCache<string, MediaSeriesGroupedDetail>(32, { ttlMs: 2 * 60 * 1000 });
const libraryLayoutPanelDefinitionMap = new Map<StatisticPanelLayoutId, LibraryLayoutPanelDefinition>([
  ...LIBRARY_STATISTIC_DEFINITIONS.map(
    (definition) =>
      [
        definition.id,
        {
          id: definition.id,
          kind: "statistic",
          statisticDefinition: definition,
          nameKey: definition.nameKey,
        },
      ] as const,
  ),
  ["history", { id: "history", kind: "history", nameKey: "libraryDetail.history.title" }],
  ["duplicates", { id: "duplicates", kind: "duplicates", nameKey: "libraryDetail.duplicates.title" }],
  ["analyzed_files", { id: "analyzed_files", kind: "analyzed_files", nameKey: "libraryDetail.analyzedFiles" }],
]);

function librarySessionStorageKey(kind: "summary" | "history" | "statistics", key: string): string {
  return `medialyze-library-${kind}-cache:${key}`;
}

function librarySessionCacheOptions(kind: "summary" | "history" | "statistics"): SessionCacheOptions {
  const prefix = `medialyze-library-${kind}-cache:`;
  return {
    prefix,
    ttlMs: kind === "summary" ? 2 * 60 * 1000 : 5 * 60 * 1000,
    maxEntries: kind === "summary" ? 24 : 16,
    maxTotalBytes: kind === "summary" ? 2 * 1024 * 1024 : 6 * 1024 * 1024,
    maxEntryBytes: kind === "summary" ? 256 * 1024 : 2 * 1024 * 1024,
  };
}

function readLibrarySessionCache<T>(kind: "summary" | "history" | "statistics", key: string): T | null {
  return readSessionCache<T>(librarySessionStorageKey(kind, key), librarySessionCacheOptions(kind));
}

function writeLibrarySessionCache(kind: "summary" | "history" | "statistics", key: string, value: unknown): void {
  writeSessionCache(librarySessionStorageKey(kind, key), value, librarySessionCacheOptions(kind));
}

function deleteLibrarySessionCache(kind: "summary" | "history" | "statistics", key: string): void {
  try {
    window.sessionStorage.removeItem(librarySessionStorageKey(kind, key));
  } catch {
    // Ignore disabled-storage failures.
  }
}

function buildLibraryStatisticsCacheKey(libraryId: string, panelIds: readonly string[]): string {
  const panelKey = panelIds.length ? [...new Set(panelIds)].sort().join(",") : "none";
  return `${libraryId}:${panelKey}`;
}
let measurementCanvasContext: CanvasRenderingContext2D | null | undefined;

const DEFAULT_COLUMN_RESIZE_MIN_PX = 72;
const DEFAULT_COLUMN_RESIZE_MAX_PX = 960;

function CaretStableSearchInput({ value, onValueChange, ...props }: CaretStableSearchInputProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const selectionRef = useRef<{ value: string; start: number | null; end: number | null } | null>(null);

  useLayoutEffect(() => {
    const input = inputRef.current;
    const selection = selectionRef.current;
    if (!input || !selection) {
      return;
    }
    selectionRef.current = null;
    if (document.activeElement !== input || input.value !== selection.value) {
      return;
    }
    if (selection.start !== null && selection.end !== null) {
      input.setSelectionRange(selection.start, selection.end);
    }
  }, [value]);

  return (
    <input
      {...props}
      ref={inputRef}
      type="search"
      value={value}
      onChange={(event) => {
        selectionRef.current = {
          value: event.currentTarget.value,
          start: event.currentTarget.selectionStart,
          end: event.currentTarget.selectionEnd,
        };
        onValueChange(event.currentTarget.value);
      }}
    />
  );
}

function compactValues(values: string[], limit = 4): string {
  if (values.length === 0) {
    return "n/a";
  }
  const visible = values.slice(0, limit);
  return values.length > limit ? `${visible.join(", ")}, ...` : visible.join(", ");
}

function listValues(values: string[]): string {
  return values.length === 0 ? "n/a" : values.join(", ");
}

function isGroupedAnalyzedFilesRow(row: FileColumnRenderableRow): row is GroupedAnalyzedFilesRow {
  return "kind" in row && (row.kind === "series" || row.kind === "season");
}

function isTreeFileRow(row: FileColumnRenderableRow): row is TreeFileRow {
  return "row_key" in row && !("kind" in row);
}

function rowDepth(row: FileColumnRenderableRow): number {
  if (isGroupedAnalyzedFilesRow(row) || isTreeFileRow(row)) {
    return row.tree_depth;
  }
  return 0;
}

function rowFile(row: FileColumnRenderableRow): MediaFileRow | null {
  return isGroupedAnalyzedFilesRow(row) ? null : row;
}

function commonScalar<T>(values: T[], isEmpty: (value: T) => boolean = (value) => value == null): T | null {
  if (values.length === 0) {
    return null;
  }
  const [first, ...rest] = values;
  if (isEmpty(first)) {
    return null;
  }
  return rest.every((value) => value === first) ? first : null;
}

function commonArray(values: string[][]): string[] {
  if (values.length === 0) {
    return [];
  }
  const normalized = values.map((entry) => [...entry].sort());
  const [first, ...rest] = normalized;
  if (first.length === 0) {
    return [];
  }
  return rest.every((entry) => entry.length === first.length && entry.every((value, index) => value === first[index]))
    ? first
    : [];
}

function averageNumber(values: Array<number | null | undefined>): number | null {
  const presentValues = values.filter((value): value is number => value != null);
  if (presentValues.length === 0) {
    return null;
  }
  return presentValues.reduce((sum, value) => sum + value, 0) / presentValues.length;
}

function groupedEntryKey(entry: GroupedMediaTableEntry): string {
  return entry.kind === "series" ? `series-${entry.series_id}` : `file-${entry.file.id}`;
}

function mergeUniqueGroupedEntries(
  currentEntries: GroupedMediaTableEntry[],
  nextEntries: GroupedMediaTableEntry[],
): GroupedMediaTableEntry[] {
  const seenKeys = new Set(currentEntries.map((entry) => groupedEntryKey(entry)));
  const merged = [...currentEntries];
  for (const entry of nextEntries) {
    const key = groupedEntryKey(entry);
    if (seenKeys.has(key)) {
      continue;
    }
    seenKeys.add(key);
    merged.push(entry);
  }
  return merged;
}

function buildGroupedAnalyzedFilesMetrics(files: MediaFileRow[]): GroupedAnalyzedFilesMetrics {
  return {
    size_bytes: files.reduce((sum, file) => sum + file.size_bytes, 0),
    duration: files.reduce((sum, file) => sum + (file.duration ?? 0), 0),
    container: commonScalar(files.map((file) => file.container), (value) => !value),
    video_codec: commonScalar(files.map((file) => file.video_codec), (value) => !value),
    resolution: commonScalar(
      files.map((file) => file.resolution_category_label ?? file.resolution),
      (value) => !value,
    ),
    resolution_category_label: commonScalar(
      files.map((file) => file.resolution_category_label ?? null),
      (value) => !value,
    ),
    hdr_type: commonScalar(files.map((file) => file.hdr_type ?? "sdr"), () => false),
    bitrate: averageNumber(files.map((file) => file.bitrate)),
    audio_bitrate: averageNumber(files.map((file) => file.audio_bitrate)),
    jellyfin_play_count: files.some((file) => file.jellyfin_play_count !== null && file.jellyfin_play_count !== undefined)
      ? files.reduce((sum, file) => sum + (file.jellyfin_play_count ?? 0), 0)
      : null,
    bit_depth: commonScalar(files.map((file) => file.bit_depth), (value) => value == null),
    audio_codecs: commonArray(files.map((file) => file.audio_codecs)),
    audio_spatial_profiles: commonArray(files.map((file) => file.audio_spatial_profiles)),
    audio_languages: commonArray(files.map((file) => file.audio_languages)),
    subtitle_languages: commonArray(files.map((file) => file.subtitle_languages)),
    subtitle_codecs: commonArray(files.map((file) => file.subtitle_codecs)),
    subtitle_sources: commonArray(files.map((file) => file.subtitle_sources)),
    quality_score: averageNumber(files.map((file) => file.quality_score)),
  };
}

function buildGroupedAnalyzedFilesMetricsFromSeries(entry: GroupedSeriesTableRow): GroupedAnalyzedFilesMetrics {
  return {
    size_bytes: entry.total_size_bytes,
    duration: entry.total_duration_seconds,
    container: null,
    video_codec: null,
    resolution: null,
    resolution_category_label: null,
    hdr_type: null,
    bitrate: entry.bitrate_average,
    audio_bitrate: entry.audio_bitrate_average,
    jellyfin_play_count: entry.play_count_total,
    bit_depth: null,
    audio_codecs: [],
    audio_spatial_profiles: [],
    audio_languages: [],
    subtitle_languages: [],
    subtitle_codecs: [],
    subtitle_sources: [],
    quality_score: entry.quality_score_average,
  };
}

function buildGroupedAnalyzedRows(
  topLevelEntries: GroupedMediaTableEntry[],
  seriesDetailsById: Record<number, MediaSeriesGroupedDetail>,
  loadingSeriesDetailsById: Record<number, boolean>,
  seriesDetailErrorById: Record<number, string | null>,
  expandedSeriesIds: Record<number, boolean>,
  expandedSeasonKeys: Record<string, boolean>,
  toggleSeries: (seriesId: number) => void,
  toggleSeason: (seasonKey: string) => void,
  t: (key: string, options?: Record<string, unknown>) => string,
): AnalyzedTableRow[] {
  const rows: AnalyzedTableRow[] = [];
  for (const entry of topLevelEntries) {
    if (entry.kind === "file") {
      rows.push({
        ...entry.file,
        row_key: `file-${entry.file.id}`,
        tree_depth: 0,
      });
      continue;
    }

    const detail = seriesDetailsById[entry.series_id];
    const seriesExpanded = expandedSeriesIds[entry.series_id] ?? false;
    rows.push({
      kind: "series",
      row_key: `series-${entry.series_id}`,
      tree_depth: 0,
      title: entry.title,
      subtitle: null,
      episode_count: entry.episode_count,
      season_count: entry.season_count,
      expanded: seriesExpanded,
      onToggle: () => toggleSeries(entry.series_id),
      metrics: buildGroupedAnalyzedFilesMetricsFromSeries(entry),
      loadingChildren: loadingSeriesDetailsById[entry.series_id] ?? false,
      loadingLabel: loadingSeriesDetailsById[entry.series_id] ? t("libraryDetail.loadingFiles") : null,
      errorMessage: seriesDetailErrorById[entry.series_id] ?? null,
    });

    if (!seriesExpanded || !detail) {
      continue;
    }

    for (const season of detail.seasons) {
      const seasonKey = `series-${entry.series_id}-season-${season.id ?? season.season_number ?? 0}`;
      const seasonExpanded = expandedSeasonKeys[seasonKey] ?? false;
      rows.push({
        kind: "season",
        row_key: seasonKey,
        tree_depth: 1,
        title: season.title,
        subtitle: null,
        episode_count: season.episode_count,
        season_count: null,
        expanded: seasonExpanded,
        onToggle: () => toggleSeason(seasonKey),
        metrics: buildGroupedAnalyzedFilesMetrics(season.episodes),
      });

      if (!seasonExpanded) {
        continue;
      }

      for (const file of season.episodes) {
        rows.push({
          ...file,
          row_key: `file-${file.id}`,
          tree_depth: 2,
        });
      }
    }

    for (const file of detail.episodes_without_season) {
      rows.push({
        ...file,
        row_key: `file-${file.id}`,
        tree_depth: 1,
      });
    }
  }

  return rows;
}

function buildGroupedRowAriaLabel(
  row: GroupedAnalyzedFilesRow,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  const parts = [row.title];
  if (row.kind === "series" && row.season_count) {
    parts.push(t("libraryDetail.series.seasonCount", { count: row.season_count }));
  }
  parts.push(t("libraryDetail.series.episodeCount", { count: row.episode_count }));
  return parts.join(" ");
}

function formatGroupedQualityScore(score: number | null, t: (key: string, options?: Record<string, unknown>) => string): string {
  if (score === null) {
    return t("fileTable.na");
  }
  const rounded = Math.round(score * 10) / 10;
  return Number.isInteger(rounded) ? `${rounded.toFixed(0)}/10` : `${rounded.toFixed(1)}/10`;
}

function sortIndicator(direction: SortDirection): string {
  return direction === "asc" ? "↑" : "↓";
}

function ariaSortValue(isActive: boolean, direction: SortDirection): "none" | "ascending" | "descending" {
  if (!isActive) {
    return "none";
  }
  return direction === "asc" ? "ascending" : "descending";
}

function getMeasurementContext(): CanvasRenderingContext2D | null {
  if (measurementCanvasContext !== undefined) {
    return measurementCanvasContext;
  }

  if (typeof document === "undefined") {
    measurementCanvasContext = null;
    return measurementCanvasContext;
  }

  if (typeof navigator !== "undefined" && navigator.userAgent.includes("jsdom")) {
    measurementCanvasContext = null;
    return measurementCanvasContext;
  }

  measurementCanvasContext = document.createElement("canvas").getContext("2d");
  return measurementCanvasContext;
}

function measureTextWidth(text: string, font: string, letterSpacingPx = 0): number {
  const content = text.trim();
  if (content.length === 0) {
    return 0;
  }

  const context = getMeasurementContext();
  if (!context) {
    const estimatedFontSize = font.includes(`${HEADER_FONT_SIZE_PX}px`) ? HEADER_FONT_SIZE_PX : BODY_FONT_SIZE_PX;
    return content.length * estimatedFontSize * 0.62 + Math.max(content.length - 1, 0) * letterSpacingPx;
  }

  context.font = font;
  return context.measureText(content).width + Math.max(content.length - 1, 0) * letterSpacingPx;
}

function clampWidth(widthPx: number, minPx?: number, maxPx?: number): number {
  const min = minPx ?? 0;
  const max = maxPx ?? Number.POSITIVE_INFINITY;
  return Math.min(Math.max(widthPx, min), max);
}

function buildColumnTemplate(
  columns: FileColumnDefinition[],
  rows: FileColumnRenderableRow[],
  t: (key: string, options?: Record<string, unknown>) => string,
  widthOverrides: LibraryFileColumnWidths,
): string {
  return columns
    .map((column) => {
      const overrideWidth = widthOverrides[column.key];
      if (overrideWidth !== undefined) {
        return `${Math.ceil(clampWidth(overrideWidth, columnResizeBounds(column).minPx, columnResizeBounds(column).maxPx))}px`;
      }

      const headerWidth =
        measureTextWidth(t(column.labelKey).toUpperCase(), HEADER_FONT, HEADER_LETTER_SPACING_PX) +
        SORT_INDICATOR_WIDTH_PX +
        CELL_HORIZONTAL_PADDING_PX;
      const contentWidth = rows.reduce((maxWidth, row) => {
        const valueWidth = measureTextWidth(column.measureValue(row), BODY_FONT) + CELL_HORIZONTAL_PADDING_PX;
        return Math.max(maxWidth, valueWidth);
      }, 0);
      const measuredWidth = Math.ceil(Math.max(headerWidth, contentWidth));

      if (column.sizing.mode === "content") {
        return `${Math.ceil(clampWidth(measuredWidth, column.sizing.minPx, column.sizing.maxPx))}px`;
      }

      const flexibleMinWidth = clampWidth(measuredWidth, column.sizing.minPx, column.sizing.maxPx);
      return `minmax(${Math.ceil(flexibleMinWidth)}px, ${column.sizing.fr}fr)`;
    })
    .join(" ");
}

function columnResizeBounds(column: FileColumnDefinition): { minPx: number; maxPx: number } {
  const minPx =
    column.sizing.mode === "flex"
      ? Math.max(column.sizing.minPx, 180)
      : Math.max(column.sizing.minPx ?? DEFAULT_COLUMN_RESIZE_MIN_PX, DEFAULT_COLUMN_RESIZE_MIN_PX);
  const maxPx = column.key === "file" ? 1400 : DEFAULT_COLUMN_RESIZE_MAX_PX;

  return { minPx, maxPx };
}

function buildQualityTooltipContent(
  detail: MediaFileQualityScoreDetail | undefined,
  isLoading: boolean,
  t: (key: string, options?: Record<string, unknown>) => string,
): ReactNode {
  if (isLoading) {
    return t("quality.loading");
  }
  if (!detail) {
    return t("quality.unavailable");
  }
  return (
    <div className="quality-tooltip-content">
      <div className="quality-tooltip-summary">
        <strong>{detail.score}/10</strong>
        <span>{t("quality.rawScore", { value: detail.score_raw.toFixed(2) })}</span>
      </div>
      {detail.breakdown.categories.map((category) => (
        <div className="quality-tooltip-row" key={category.key}>
          <div className="quality-tooltip-head">
            <strong>{t(`quality.category.${category.key}`)}</strong>
            <span>{category.score.toFixed(1)}</span>
          </div>
          <div>{t("quality.weight", { value: category.weight })}</div>
          {category.skipped ? <div>{t("quality.skipped")}</div> : null}
          {category.unknown_mapping ? <div>{t("quality.unknownMapping")}</div> : null}
        </div>
      ))}
    </div>
  );
}

export function buildFileColumns(
  t: (key: string, options?: Record<string, unknown>) => string,
  qualityDetailCache: Record<number, MediaFileQualityScoreDetail>,
  qualityDetailLoading: Record<number, boolean>,
  streamDetailCache: Record<number, MediaFileStreamDetails>,
  streamDetailLoading: Record<number, boolean>,
  loadQualityDetail: (fileId: number) => void,
  loadStreamDetail: (fileId: number) => void,
  tooltipEnabledColumns: Set<FileColumnKey>,
  _hideQualityScoreMeter: boolean,
  libraryType?: string | null,
  inDepthDolbyVisionProfiles = false,
  fileNameSource: AnalyzedFileNameSource = "file",
  hideRootName = false,
): FileColumnDefinition[] {
  const audioCodecsLabelKey =
    libraryType === "music" || libraryType === "audiobooks" ? "fileTable.formatsAndCodecs" : "fileTable.audioCodecs";
  function textOrNa(value: string | null | undefined): string {
    return value ? value : t("fileTable.na");
  }

  function formatRowVideoCodec(row: FileColumnRenderableRow): string | null {
    if (isGroupedAnalyzedFilesRow(row)) {
      return row.metrics.video_codec ? formatCodecLabel(row.metrics.video_codec, "video") : null;
    }
    return row.video_codec ? formatCodecLabel(row.video_codec, "video") : null;
  }

  function formatRowResolution(row: FileColumnRenderableRow): string | null {
    if (isGroupedAnalyzedFilesRow(row)) {
      return row.metrics.resolution;
    }
    return row.resolution;
  }

  function formatRowHdr(row: FileColumnRenderableRow): string {
    if (isGroupedAnalyzedFilesRow(row)) {
      const value = formatHdrType(row.metrics.hdr_type, { inDepthDolbyVisionProfiles }) ?? row.metrics.hdr_type;
      return value === "sdr" ? t("fileTable.sdr") : (value ?? t("fileTable.na"));
    }
    return formatHdrType(row.hdr_type, { inDepthDolbyVisionProfiles }) ?? t("fileTable.sdr");
  }

  function renderListValue(values: string[]): string {
    return values.length === 0 ? t("fileTable.na") : values.join(", ");
  }

  function renderCompactValue(values: string[], limit = 4): string {
    return values.length === 0 ? t("fileTable.na") : compactValues(values, limit);
  }

  return [
    {
      key: "file",
      labelKey: "fileTable.file",
      sizing: { mode: "flex", minPx: 240, fr: 2.2, maxPx: 420 },
      sticky: true,
      hideable: false,
      measureValue: (row) =>
        isGroupedAnalyzedFilesRow(row)
          ? row.title
          : fileNameSource === "jellyfin"
            ? (row.jellyfin_title ?? row.filename)
            : row.filename,
      render: (row) =>
        isGroupedAnalyzedFilesRow(row) ? (
          <button
            type="button"
            className="media-tree-cell-button"
            aria-expanded={row.expanded}
            aria-label={buildGroupedRowAriaLabel(row, t)}
            onClick={row.onToggle}
          >
            <span className={`media-tree-indent media-tree-indent-${rowDepth(row)}`} aria-hidden="true" />
            {row.expanded ? <ChevronDown aria-hidden="true" className="nav-icon" /> : <ChevronRight aria-hidden="true" className="nav-icon" />}
            <span className="media-tree-copy">
              <strong className="media-tree-title">{row.title}</strong>
              {row.loadingChildren ? <span className="media-tree-subtitle">{row.loadingLabel}</span> : null}
              {!row.loadingChildren && row.errorMessage ? <span className="media-tree-subtitle">{row.errorMessage}</span> : null}
            </span>
          </button>
        ) : (
          <div className="media-file-cell">
            <span className={`media-tree-indent media-tree-indent-${rowDepth(row)}`} aria-hidden="true" />
            <span className="media-file-cell-copy">
              <Link to={`/files/${row.id}`} className="file-link">
                {fileNameSource === "jellyfin" ? (row.jellyfin_title ?? row.filename) : row.filename}
              </Link>
              {row.root_name && !hideRootName ? (
                <span className="media-tree-subtitle">{row.root_name}</span>
              ) : null}
            </span>
          </div>
        ),
    },
    {
      key: "size",
      labelKey: "fileTable.size",
      sizing: { mode: "content", minPx: 82, maxPx: 110 },
      measureValue: (row) => formatBytes(isGroupedAnalyzedFilesRow(row) ? row.metrics.size_bytes : row.size_bytes),
      render: (row) => formatBytes(isGroupedAnalyzedFilesRow(row) ? row.metrics.size_bytes : row.size_bytes),
    },
    {
      key: "container",
      labelKey: "fileTable.container",
      sizing: { mode: "content", minPx: 86, maxPx: 108 },
      measureValue: (row) =>
        isGroupedAnalyzedFilesRow(row)
          ? textOrNa(row.metrics.container ? formatContainerLabel(row.metrics.container) : null)
          : formatContainerLabel(row.container),
      render: (row) =>
        isGroupedAnalyzedFilesRow(row)
          ? textOrNa(row.metrics.container ? formatContainerLabel(row.metrics.container) : null)
          : formatContainerLabel(row.container),
    },
    {
      key: "video_codec",
      labelKey: "fileTable.codec",
      sizing: { mode: "content", minPx: 112, maxPx: 168 },
      measureValue: (row) => textOrNa(formatRowVideoCodec(row)),
      render: (row) =>
        rowFile(row)?.video_codec && tooltipEnabledColumns.has("video_codec") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.videoTooltipAria", { file: rowFile(row)?.filename ?? "" })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="video"
                detail={streamDetailCache[rowFile(row)?.id ?? 0]}
                isLoading={Boolean(streamDetailLoading[rowFile(row)?.id ?? 0])}
                t={t}
                inDepthDolbyVisionProfiles={inDepthDolbyVisionProfiles}
              />
            }
            onOpen={() => {
              const file = rowFile(row);
              if (file) {
                loadStreamDetail(file.id);
              }
            }}
          >
            <span className="media-data-text-ellipsis">{formatRowVideoCodec(row)}</span>
          </TooltipTrigger>
        ) : formatRowVideoCodec(row) ? (
          formatRowVideoCodec(row)
        ) : (
          t("fileTable.na")
        ),
    },
    {
      key: "resolution",
      labelKey: "fileTable.resolution",
      sizing: { mode: "content", minPx: 120, maxPx: 156 },
      measureValue: (row) => textOrNa(formatRowResolution(row)),
      render: (row) => textOrNa(formatRowResolution(row)),
    },
    {
      key: "hdr_type",
      labelKey: "fileTable.hdr",
      sizing: { mode: "content", minPx: 72, maxPx: inDepthDolbyVisionProfiles ? 220 : 104 },
      measureValue: (row) => formatRowHdr(row),
      render: (row) => formatRowHdr(row),
    },
    {
      key: "duration",
      labelKey: "fileTable.duration",
      sizing: { mode: "content", minPx: 90, maxPx: 110 },
      measureValue: (row) =>
        formatDuration(isGroupedAnalyzedFilesRow(row) ? row.metrics.duration : row.duration),
      render: (row) =>
        formatDuration(isGroupedAnalyzedFilesRow(row) ? row.metrics.duration : row.duration),
    },
    {
      key: "bitrate",
      labelKey: "fileTable.bitrate",
      sizing: { mode: "content", minPx: 92, maxPx: 122 },
      measureValue: (row) => formatBitrate(isGroupedAnalyzedFilesRow(row) ? row.metrics.bitrate : row.bitrate),
      render: (row) => formatBitrate(isGroupedAnalyzedFilesRow(row) ? row.metrics.bitrate : row.bitrate),
    },
    {
      key: "audio_bitrate",
      labelKey: "fileTable.audioBitrate",
      sizing: { mode: "content", minPx: 108, maxPx: 138 },
      measureValue: (row) =>
        formatBitrate(isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_bitrate : row.audio_bitrate),
      render: (row) =>
        formatBitrate(isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_bitrate : row.audio_bitrate),
    },
    {
      key: "play_count",
      labelKey: "libraryStatistics.items.playCount",
      sizing: { mode: "content", minPx: 92, maxPx: 124 },
      measureValue: (row) => {
        const value = isGroupedAnalyzedFilesRow(row) ? row.metrics.jellyfin_play_count : row.jellyfin_play_count;
        return value === null || value === undefined ? t("fileTable.na") : String(Math.trunc(value));
      },
      render: (row) => {
        const value = isGroupedAnalyzedFilesRow(row) ? row.metrics.jellyfin_play_count : row.jellyfin_play_count;
        return value === null || value === undefined ? t("fileTable.na") : String(Math.trunc(value));
      },
    },
    {
      key: "bit_depth",
      labelKey: "fileTable.bitDepth",
      sizing: { mode: "content", minPx: 88, maxPx: 124 },
      measureValue: (row) => {
        const bitDepth = isGroupedAnalyzedFilesRow(row) ? row.metrics.bit_depth : row.bit_depth;
        return bitDepth ? `${bitDepth}-bit` : t("fileTable.na");
      },
      render: (row) => {
        const bitDepth = isGroupedAnalyzedFilesRow(row) ? row.metrics.bit_depth : row.bit_depth;
        return bitDepth ? `${bitDepth}-bit` : t("fileTable.na");
      },
    },
    ...([
      ["audio_title", "fileTable.audioTitle", (row: any) => row.audio_title],
      ["audio_artist", "fileTable.audioArtist", (row: any) => row.audio_artist],
      ["audio_album", "fileTable.audioAlbum", (row: any) => row.audio_album],
      ["audio_album_artist", "fileTable.audioAlbumArtist", (row: any) => row.audio_album_artist],
      ["audio_genre", "fileTable.audioGenre", (row: any) => row.audio_genre],
      ["audio_date", "fileTable.audioDate", (row: any) => row.audio_date],
      ["audio_disc", "fileTable.audioDisc", (row: any) => row.audio_disc],
      ["audio_composer", "fileTable.audioComposer", (row: any) => row.audio_composer],
      ["audio_channels", "fileTable.audioChannels", (row: any) => row.audio_channels],
      ["sample_rate", "fileTable.sampleRate", (row: any) => row.sample_rate ? `${row.sample_rate} Hz` : null],
      ["track_number", "fileTable.trackNumber", (row: any) => row.track_number],
      ["bit_rate_mode", "fileTable.bitRateMode", (row: any) => row.bit_rate_mode],
      ["has_embedded_cover", "fileTable.embeddedCover", (row: any) => row.has_embedded_cover ? t("common.yes") : t("common.no")],
      ["chapter_count", "fileTable.chapterCount", (row: any) => row.chapter_count],
      ["audiobook_narrator", "fileTable.audiobookNarrator", (row: any) => row.audiobook_narrator],
      ["audiobook_author", "fileTable.audiobookAuthor", (row: any) => row.audiobook_author],
      ["audiobook_publisher", "fileTable.audiobookPublisher", (row: any) => row.audiobook_publisher],
      ["audiobook_series", "fileTable.audiobookSeries", (row: any) => row.audiobook_series],
      ["audiobook_series_part", "fileTable.audiobookSeriesPart", (row: any) => row.audiobook_series_part],
      ["audiobook_description", "fileTable.audiobookDescription", (row: any) => row.audiobook_description],
      ["audiobook_copyright", "fileTable.audiobookCopyright", (row: any) => row.audiobook_copyright],
      ["audiobook_language", "fileTable.audiobookLanguage", (row: any) => row.audiobook_language],
      ["audiobook_abridged", "fileTable.audiobookAbridged", (row: any) => row.audiobook_abridged],
      ["audiobook_asin", "fileTable.audiobookAsin", (row: any) => row.audiobook_asin],
      ["audiobook_isbn", "fileTable.audiobookIsbn", (row: any) => row.audiobook_isbn],
    ] as const).map(([key, labelKey, getValue]) => ({
      key,
      labelKey,
      sizing: { mode: "content" as const, minPx: 96, maxPx: 220 },
      measureValue: (row: any) => String(getValue(isGroupedAnalyzedFilesRow(row) ? row.metrics : row) ?? t("fileTable.na")),
      render: (row: any) => textOrNa(getValue(isGroupedAnalyzedFilesRow(row) ? row.metrics : row)),
    })),
    {
      key: "audio_codecs",
      labelKey: audioCodecsLabelKey,
      sizing: { mode: "content", minPx: 132, maxPx: 220 },
      measureValue: (row) =>
        renderCompactValue(
          (isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_codecs : row.audio_codecs).map((codec) =>
            formatCodecLabel(codec, "audio"),
          ),
        ),
      render: (row) => {
        const file = rowFile(row);
        const value = renderCompactValue(
          (isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_codecs : row.audio_codecs).map((codec) =>
            formatCodecLabel(codec, "audio"),
          ),
        );
        return file && file.audio_codecs.length > 0 && tooltipEnabledColumns.has("audio_codecs") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.audioTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="audio"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          value
        );
      },
    },
    {
      key: "audio_spatial_profiles",
      labelKey: "fileTable.audioSpatialProfiles",
      sizing: { mode: "content", minPx: 138, maxPx: 204 },
      measureValue: (row) =>
        renderCompactValue(isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_spatial_profiles : row.audio_spatial_profiles),
      render: (row) => {
        const file = rowFile(row);
        const value = renderCompactValue(
          isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_spatial_profiles : row.audio_spatial_profiles,
        );
        return file && file.audio_spatial_profiles.length > 0 && tooltipEnabledColumns.has("audio_spatial_profiles") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.audioTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="audio"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          <span className="media-data-text-ellipsis" title={value}>
            {value}
          </span>
        );
      },
    },
    {
      key: "audio_languages",
      labelKey: "fileTable.audioLanguages",
      sizing: { mode: "content", minPx: 112, maxPx: 176 },
      measureValue: (row) =>
        renderListValue(isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_languages : row.audio_languages),
      render: (row) => {
        const file = rowFile(row);
        const value = renderListValue(
          isGroupedAnalyzedFilesRow(row) ? row.metrics.audio_languages : row.audio_languages,
        );
        return file && file.audio_languages.length > 0 && tooltipEnabledColumns.has("audio_languages") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.audioTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="audio"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          <span className="media-data-text-ellipsis" title={value}>
            {value}
          </span>
        );
      },
    },
    {
      key: "subtitle_languages",
      labelKey: "fileTable.subtitleLanguages",
      sizing: { mode: "content", minPx: 112, maxPx: 176 },
      measureValue: (row) =>
        renderListValue(isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_languages : row.subtitle_languages),
      render: (row) => {
        const file = rowFile(row);
        const value = renderListValue(
          isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_languages : row.subtitle_languages,
        );
        return file && file.subtitle_languages.length > 0 && tooltipEnabledColumns.has("subtitle_languages") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.subtitleTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="subtitle"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          <span className="media-data-text-ellipsis" title={value}>
            {value}
          </span>
        );
      },
    },
    {
      key: "subtitle_codecs",
      labelKey: "fileTable.subtitleCodecs",
      sizing: { mode: "content", minPx: 126, maxPx: 220 },
      measureValue: (row) =>
        renderCompactValue(
          (isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_codecs : row.subtitle_codecs).map((codec) =>
            formatCodecLabel(codec, "subtitle"),
          ),
        ),
      render: (row) => {
        const file = rowFile(row);
        const value = renderCompactValue(
          (isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_codecs : row.subtitle_codecs).map((codec) =>
            formatCodecLabel(codec, "subtitle"),
          ),
        );
        return file && file.subtitle_codecs.length > 0 && tooltipEnabledColumns.has("subtitle_codecs") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.subtitleTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="subtitle"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          value
        );
      },
    },
    {
      key: "subtitle_sources",
      labelKey: "fileTable.subtitleSources",
      sizing: { mode: "content", minPx: 110, maxPx: 170 },
      measureValue: (row) =>
        renderCompactValue(isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_sources : row.subtitle_sources, 2),
      render: (row) => {
        const file = rowFile(row);
        const value = renderCompactValue(
          isGroupedAnalyzedFilesRow(row) ? row.metrics.subtitle_sources : row.subtitle_sources,
          2,
        );
        return file && file.subtitle_sources.length > 0 && tooltipEnabledColumns.has("subtitle_sources") ? (
          <TooltipTrigger
            ariaLabel={t("streamDetails.subtitleTooltipAria", { file: file.filename })}
            className="stream-details-tooltip-trigger"
            tooltipClassName="stream-details-tooltip-portal"
            maxWidth={420}
            content={
              <StreamDetailsList
                kind="subtitle"
                detail={streamDetailCache[file.id]}
                isLoading={Boolean(streamDetailLoading[file.id])}
                t={t}
              />
            }
            onOpen={() => loadStreamDetail(file.id)}
          >
            <span className="media-data-text-ellipsis">{value}</span>
          </TooltipTrigger>
        ) : (
          value
        );
      },
    },
    {
      key: "mtime",
      labelKey: "fileTable.modified",
      sizing: { mode: "content", minPx: 128, maxPx: 164 },
      measureValue: (row) =>
        isGroupedAnalyzedFilesRow(row) ? t("fileTable.na") : formatDate(new Date(row.mtime * 1000).toISOString()),
      render: (row) =>
        isGroupedAnalyzedFilesRow(row) ? t("fileTable.na") : formatDate(new Date(row.mtime * 1000).toISOString()),
    },
    {
      key: "last_analyzed_at",
      labelKey: "fileTable.lastAnalyzed",
      sizing: { mode: "content", minPx: 138, maxPx: 172 },
      measureValue: (row) =>
        isGroupedAnalyzedFilesRow(row) ? t("fileTable.na") : formatDate(row.last_analyzed_at),
      render: (row) =>
        isGroupedAnalyzedFilesRow(row) ? t("fileTable.na") : formatDate(row.last_analyzed_at),
    },
    {
      key: "quality_score",
      labelKey: "fileTable.score",
      sizing: { mode: "content", minPx: 120, maxPx: 120 },
      measureValue: (row) =>
        isGroupedAnalyzedFilesRow(row)
          ? formatGroupedQualityScore(row.metrics.quality_score, t)
          : `${row.quality_score}/10`,
      render: (row) => (
        !isGroupedAnalyzedFilesRow(row) && tooltipEnabledColumns.has("quality_score") ? (
          <TooltipTrigger
            ariaLabel={t("quality.tooltipAria")}
            className="quality-score-tooltip-trigger"
            content={buildQualityTooltipContent(qualityDetailCache[row.id], Boolean(qualityDetailLoading[row.id]), t)}
            onOpen={() => loadQualityDetail(row.id)}
          >
            <TableQualityScore score={row.quality_score} />
          </TooltipTrigger>
        ) : isGroupedAnalyzedFilesRow(row) ? (
          <TableQualityScore score={row.metrics.quality_score} emptyLabel={t("fileTable.na")} />
        ) : (
          <TableQualityScore score={row.quality_score} />
        )
      ),
    },
  ];
}

function findLibrarySummary(libraries: LibrarySummary[], libraryId: string) {
  return libraries.find((entry) => String(entry.id) === libraryId) ?? null;
}

function buildFileCacheKey(
  libraryId: string,
  searchFilters: string,
  sortKey: FileColumnKey,
  sortDirection: SortDirection,
) {
  return `${libraryId}::${searchFilters}::${sortKey}::${sortDirection}`;
}

function buildLibraryDetailTableStateStorageKey(libraryId: string) {
  return `${LIBRARY_DETAIL_TABLE_STATE_STORAGE_PREFIX}:${libraryId}`;
}

function isSortDirection(value: unknown): value is SortDirection {
  return value === "asc" || value === "desc";
}

function isFileColumnKey(value: unknown): value is FileColumnKey {
  return typeof value === "string" && MEDIA_FILE_SORT_KEYS.has(value as FileColumnKey);
}

function sanitizeMetadataFieldValues(value: unknown): Partial<Record<LibraryFileMetadataSearchField, string>> {
  if (!value || typeof value !== "object") {
    return {};
  }

  const next: Partial<Record<LibraryFileMetadataSearchField, string>> = {};
  for (const field of LIBRARY_METADATA_SEARCH_FIELDS) {
    const fieldValue = (value as Record<string, unknown>)[field];
    if (typeof fieldValue === "string") {
      next[field] = fieldValue;
    }
  }
  return next;
}

function sanitizeLibraryFileSearchFilters(value: unknown): LibraryFileSearchFilters {
  if (!value || typeof value !== "object") {
    return {};
  }

  const next: LibraryFileSearchFilters = {};
  const fileValue = (value as Record<string, unknown>).file;
  if (typeof fileValue === "string") {
    next.file = fileValue;
  }
  for (const field of LIBRARY_METADATA_SEARCH_FIELDS) {
    const fieldValue = (value as Record<string, unknown>)[field];
    if (typeof fieldValue === "string") {
      next[field] = fieldValue;
    }
  }
  return next;
}

function readLibraryDetailTableState(libraryId: string): LibraryDetailTableState {
  const fallback: LibraryDetailTableState = {
    sortKey: "file",
    sortDirection: "asc",
    baseSearch: "",
    selectedMetadataFields: [],
    fieldValues: {},
    appliedSearchFilters: {},
  };

  if (typeof window === "undefined") {
    return fallback;
  }

  const raw = window.sessionStorage.getItem(buildLibraryDetailTableStateStorageKey(libraryId));
  if (!raw) {
    return fallback;
  }

  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const selectedMetadataFields = Array.isArray(parsed.selectedMetadataFields)
      ? parsed.selectedMetadataFields.filter(
          (field): field is LibraryFileMetadataSearchField =>
            typeof field === "string" && LIBRARY_METADATA_SEARCH_FIELDS.includes(field as LibraryFileMetadataSearchField),
        )
      : [];

    return {
      sortKey: isFileColumnKey(parsed.sortKey) ? parsed.sortKey : fallback.sortKey,
      sortDirection: isSortDirection(parsed.sortDirection) ? parsed.sortDirection : fallback.sortDirection,
      baseSearch: typeof parsed.baseSearch === "string" ? parsed.baseSearch : fallback.baseSearch,
      selectedMetadataFields,
      fieldValues: sanitizeMetadataFieldValues(parsed.fieldValues),
      appliedSearchFilters: sanitizeLibraryFileSearchFilters(parsed.appliedSearchFilters),
    };
  } catch {
    window.sessionStorage.removeItem(buildLibraryDetailTableStateStorageKey(libraryId));
    return fallback;
  }
}

function saveLibraryDetailTableState(libraryId: string, state: LibraryDetailTableState) {
  if (typeof window === "undefined") {
    return;
  }

  window.sessionStorage.setItem(buildLibraryDetailTableStateStorageKey(libraryId), JSON.stringify(state));
}

function hasActiveSearchFilters(filters: LibraryFileSearchFilters): boolean {
  return Object.values(filters).some((value) => Boolean(value?.trim()));
}

function buildSearchFieldErrorMap(
  fieldValues: Partial<Record<LibraryFileMetadataSearchField, string>>,
): Partial<Record<LibraryFileMetadataSearchField, string>> {
  const nextErrors: Partial<Record<LibraryFileMetadataSearchField, string>> = {};
  for (const field of LIBRARY_METADATA_SEARCH_FIELDS) {
    const rawValue = fieldValues[field] ?? "";
    const errorKey = validateLibraryFileSearchField(field, rawValue);
    if (errorKey) {
      nextErrors[field] = errorKey;
    }
  }
  return nextErrors;
}

function buildActiveSearchFilters(
  baseSearch: string,
  selectedFields: LibraryFileMetadataSearchField[],
  fieldValues: Partial<Record<LibraryFileMetadataSearchField, string>>,
): LibraryFileSearchFilters {
  const filters: LibraryFileSearchFilters = {};
  const normalizedBaseSearch = baseSearch.trim();
  if (normalizedBaseSearch) {
    filters.file = normalizedBaseSearch;
  }

  for (const field of selectedFields) {
    const value = fieldValues[field]?.trim();
    if (value) {
      filters[field] = value;
    }
  }

  return filters;
}

function searchValueTokens(value: string): string[] {
  return value
    .trim()
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean);
}

function hasSearchValueTokens(existingValue: string | undefined, candidateValue: string): boolean {
  const existingTokens = new Set(searchValueTokens(existingValue ?? ""));
  const candidateTokens = searchValueTokens(candidateValue);
  return candidateTokens.length > 0 && candidateTokens.every((token) => existingTokens.has(token));
}

function matchesSearchTokens(candidate: string, tokens: string[]): boolean {
  if (tokens.length === 0) {
    return true;
  }
  const normalizedCandidate = candidate.toLowerCase();
  return tokens.every((token) => normalizedCandidate.includes(token));
}

function buildDuplicatePanelCollapseStorageKey(libraryId: string): string {
  return `medialyze-library-detail-${libraryId}-duplicates-collapsed`;
}

function buildHistoryPanelCollapseStorageKey(libraryId: string): string {
  return `medialyze-library-detail-${libraryId}-history-collapsed`;
}

function readDuplicatePanelCollapsedPreference(libraryId: string): boolean {
  if (typeof window === "undefined") {
    return true;
  }
  const storedPreference = preferenceStorage.getItem(buildDuplicatePanelCollapseStorageKey(libraryId));
  if (storedPreference === null) {
    return true;
  }
  return storedPreference === "true";
}

function readHistoryPanelCollapsedPreference(libraryId: string): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  const storedPreference = preferenceStorage.getItem(buildHistoryPanelCollapseStorageKey(libraryId));
  if (storedPreference === null) {
    return false;
  }
  return storedPreference === "true";
}

function readHistoryMetricPreference(): LibraryHistoryMetricId {
  if (typeof window === "undefined") {
    return DEFAULT_HISTORY_METRIC;
  }
  const storedPreference = preferenceStorage.getItem(HISTORY_SELECTED_METRIC_STORAGE_KEY);
  if (isLibraryHistoryMetricId(storedPreference)) {
    return storedPreference;
  }
  return DEFAULT_HISTORY_METRIC;
}

function buildCsvFallbackFilename(libraryName: string): string {
  const safeLibraryName = libraryName.replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "") || "Library";
  const timestamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d{3}Z$/, "Z");
  return `MediaLyze_${safeLibraryName}_${timestamp}.csv`;
}

function buildLibraryComparisonQueryKey(libraryId: string, selection: ComparisonSelection): string {
  return `${libraryId}:${selection.xField}:${selection.yField}:${selection.renderer}`;
}

function buildLibrarySeriesGroupedDetailCacheKey(
  libraryId: string,
  seriesId: number,
  searchFilterKey: string,
): string {
  return `${libraryId}:${seriesId}:${searchFilterKey}`;
}

function buildLibraryTableViewSettingsScope(libraryId: string): string {
  return `library-${libraryId}`;
}

function buildDuplicateGroupsCacheKey(libraryId: string, includeSuppressed: boolean): string {
  return `${libraryId}:${includeSuppressed ? "with-suppressed" : "visible"}`;
}

function buildDuplicateGroupKey(mode: string, signature: string): string {
  return `${mode}:${signature}`;
}

export function LibraryDetailPage() {
  const { t } = useTranslation();
  const notifications = useOptionalNotifications();
  const notificationIdentity = identityGeneration();
  const { libraryId = "" } = useParams();
  const auth = useAuth();
  const authRef = useRef(auth);
  authRef.current = auth;
  const canQuickScan = !auth.identity || auth.identity.owner || (auth.has("library.read", Number(libraryId)) && auth.has("library.scan", Number(libraryId)));
  const canEditDuplicates = !auth.identity || auth.has("library.edit", Number(libraryId));
  const navigate = useNavigate();
  const { appSettings, libraries } = useAppData();
  const tableViewSettingsScope = useMemo(() => buildLibraryTableViewSettingsScope(libraryId), [libraryId]);
  const initialTableStateRef = useRef<LibraryDetailTableState | null>(null);
  if (initialTableStateRef.current === null) {
    initialTableStateRef.current = readLibraryDetailTableState(libraryId);
  }
  const skipNextTableStateSaveRef = useRef(false);
  const statisticLayoutOptions = useMemo(
    () => ({ unlimitedHeight: appSettings.feature_flags.unlimited_panel_size }),
    [appSettings.feature_flags.unlimited_panel_size],
  );
  const [librarySummary, setLibrarySummary] = useState<LibrarySummary | null>(null);
  const [libraryStatistics, setLibraryStatistics] = useState<LibraryStatistics | null>(null);
  const [knownHasVideoMetadata, setKnownHasVideoMetadata] = useState<boolean | undefined>(undefined);
  const [libraryHistory, setLibraryHistory] = useState<LibraryHistoryResponse | null>(null);
  const [analyzedFileNameSource, setAnalyzedFileNameSource] = useState<AnalyzedFileNameSource>("file");
  const [expandedGroupedSeriesIds, setExpandedGroupedSeriesIds] = useState<Record<number, boolean>>({});
  const [expandedGroupedSeasonKeys, setExpandedGroupedSeasonKeys] = useState<Record<string, boolean>>({});
  const [duplicateGroups, setDuplicateGroups] = useState<DuplicateGroupPage | null>(null);
  const [duplicateSearch, setDuplicateSearch] = useState("");
  const [duplicateViewMode, setDuplicateViewMode] = useState<DuplicatePanelViewMode>("all");
  const [duplicateSuppressionPendingKey, setDuplicateSuppressionPendingKey] = useState<string | null>(null);
  const initialStatisticLayoutResultRef = useRef<ReturnType<typeof getStatisticPanelLayoutReadResult> | null>(null);
  if (initialStatisticLayoutResultRef.current === null) {
    initialStatisticLayoutResultRef.current = getStatisticPanelLayoutReadResult(
      "library",
      libraryId,
      statisticLayoutOptions,
    );
  }
  const [savedStatisticLayout, setSavedStatisticLayout] = useState(
    () => initialStatisticLayoutResultRef.current!.layout,
  );
  const [draftStatisticLayout, setDraftStatisticLayout] = useState(() =>
    cloneStatisticPanelLayout(initialStatisticLayoutResultRef.current!.layout),
  );
  const [statisticLayoutMigrationIssues, setStatisticLayoutMigrationIssues] = useState(
    () => initialStatisticLayoutResultRef.current!.issues,
  );
  const [isEditingStatisticLayout, setIsEditingStatisticLayout] = useState(false);
  const [draggedStatisticPanelId, setDraggedStatisticPanelId] = useState<string | null>(null);
  const [dropTargetStatisticPanelId, setDropTargetStatisticPanelId] = useState<string | null>(null);
  const [comparisonByPanel, setComparisonByPanel] = useState<Record<string, ComparisonResponse | null>>({});
  const [comparisonErrorByPanel, setComparisonErrorByPanel] = useState<Record<string, string | null>>({});
  const [comparisonLoadingByPanel, setComparisonLoadingByPanel] = useState<Record<string, boolean>>({});
  const [savedTableViewSettings, setSavedTableViewSettings] = useState<LibraryStatisticsSettings>(() =>
    getLibraryStatisticsSettings(tableViewSettingsScope),
  );
  const [draftTableViewSettings, setDraftTableViewSettings] = useState<LibraryStatisticsSettings>(() =>
    cloneLibraryStatisticsSettings(getLibraryStatisticsSettings(tableViewSettingsScope)),
  );
  const [isEditingTableView, setIsEditingTableView] = useState(false);
  const [files, setFiles] = useState<MediaFileRow[]>([]);
  const [groupedTopLevelRows, setGroupedTopLevelRows] = useState<GroupedMediaTableEntry[]>([]);
  const [expandedSeriesDetailsById, setExpandedSeriesDetailsById] = useState<Record<number, MediaSeriesGroupedDetail>>({});
  const [loadingSeriesDetailsById, setLoadingSeriesDetailsById] = useState<Record<number, boolean>>({});
  const [seriesDetailErrorById, setSeriesDetailErrorById] = useState<Record<number, string | null>>({});
  const [filesTotal, setFilesTotal] = useState<number | null>(null);
  const [filesNextCursor, setFilesNextCursor] = useState<string | null>(null);
  const [hasMoreFilePages, setHasMoreFilePages] = useState(false);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [statisticsError, setStatisticsError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [duplicateGroupsError, setDuplicateGroupsError] = useState<string | null>(null);
  const [filesError, setFilesError] = useState<string | null>(null);
  const [isSummaryLoading, setIsSummaryLoading] = useState(true);
  const [isStatisticsLoading, setIsStatisticsLoading] = useState(true);
  const [isStatisticsRefreshing, setIsStatisticsRefreshing] = useState(false);
  const [isHistoryLoading, setIsHistoryLoading] = useState(true);
  const [isHistoryRefreshing, setIsHistoryRefreshing] = useState(false);
  const [isDuplicateGroupsLoading, setIsDuplicateGroupsLoading] = useState(true);
  const [isFilesLoading, setIsFilesLoading] = useState(true);
  const [isFilesRefreshing, setIsFilesRefreshing] = useState(false);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [isExporting, setIsExporting] = useState(false);
  const [visibleColumns, setVisibleColumns] = useState<FileColumnKey[]>(() => [
    "file",
    ...getVisibleLibraryStatisticTableColumns(getLibraryStatisticsSettings(tableViewSettingsScope)),
  ]);
  const [columnWidthOverrides, setColumnWidthOverrides] = useState<LibraryFileColumnWidths>(() =>
    getLibraryFileColumnWidths(),
  );
  const [sortKey, setSortKey] = useState<FileColumnKey>(() => initialTableStateRef.current!.sortKey);
  const [sortDirection, setSortDirection] = useState<SortDirection>(() => initialTableStateRef.current!.sortDirection);
  const [baseSearch, setBaseSearch] = useState(() => initialTableStateRef.current!.baseSearch);
  const [selectedMetadataFields, setSelectedMetadataFields] = useState<LibraryFileMetadataSearchField[]>(
    () => initialTableStateRef.current!.selectedMetadataFields,
  );
  const [fieldValues, setFieldValues] = useState<Partial<Record<LibraryFileMetadataSearchField, string>>>(
    () => initialTableStateRef.current!.fieldValues,
  );
  const [pickerOpen, setPickerOpen] = useState(false);
  const [appliedSearchFilters, setAppliedSearchFilters] = useState<LibraryFileSearchFilters>(
    () => initialTableStateRef.current!.appliedSearchFilters,
  );
  const [isDuplicatesPanelCollapsed, setIsDuplicatesPanelCollapsed] = useState(() =>
    readDuplicatePanelCollapsedPreference(libraryId),
  );
  const [isHistoryPanelCollapsed, setIsHistoryPanelCollapsed] = useState(() =>
    readHistoryPanelCollapsedPreference(libraryId),
  );
  const [historyRange, setHistoryRange] = useState(() => readHistoryRangeSelection(HISTORY_RANGE_STORAGE_KEY));
  const [selectedHistoryMetric, setSelectedHistoryMetric] = useState<LibraryHistoryMetricId>(() =>
    readHistoryMetricPreference(),
  );
  const [qualityScoreDetails, setQualityScoreDetails] = useState<Record<number, MediaFileQualityScoreDetail>>({});
  const [qualityScoreLoading, setQualityScoreLoading] = useState<Record<number, boolean>>({});
  const [streamDetails, setStreamDetails] = useState<Record<number, MediaFileStreamDetails>>({});
  const [streamDetailsLoading, setStreamDetailsLoading] = useState<Record<number, boolean>>({});
  const { activeJobs, trackJob } = useScanJobs();
  const activeJob = activeJobs.find((job) => String(job.library_id) === libraryId) ?? null;
  const quickScanIconRef = useRef<AnimatedSearchIconHandle>(null);
  const [isQuickScanStarting, setIsQuickScanStarting] = useState(false);
  const hadActiveJobRef = useRef(Boolean(activeJob));
  const fallbackSummary = findLibrarySummary(libraries, libraryId);
  const displayLibrary = librarySummary ?? fallbackSummary;
  const duplicateDetectionMode: DuplicateDetectionMode = displayLibrary?.duplicate_detection_mode ?? "off";
  const duplicateDetectionDisabled = Boolean(displayLibrary) && duplicateDetectionMode === "off";
  const supportsHashDuplicateView = duplicateDetectionMode === "filehash" || duplicateDetectionMode === "both";
  const supportsFilenameDuplicateView = duplicateDetectionMode === "filename" || duplicateDetectionMode === "both";
  const linkedJellyfinLibrary = displayLibrary?.linked_jellyfin_library ?? null;
  const hasPlaybackData = Boolean(linkedJellyfinLibrary);
  const activeLibraryType = displayLibrary?.type;
  const showMusicQualityScore = appSettings.feature_flags.show_music_quality_score;
  const hasVideoMetadata =
    libraryStatistics === null
      ? knownHasVideoMetadata
      : libraryStatistics.video_bit_depth_distribution.length > 0;
  const supportsSeriesGrouping = displayLibrary?.type === "series" || displayLibrary?.type === "mixed";
  const activeStatisticLayout = isEditingStatisticLayout ? draftStatisticLayout : savedStatisticLayout;
  const showAnalyzedFilesCsvExport = appSettings.feature_flags.show_analyzed_files_csv_export;
  const hideQualityScoreMeter = appSettings.feature_flags.hide_quality_score_meter;
  const inDepthDolbyVisionProfiles = appSettings.feature_flags.in_depth_dolby_vision_profiles;
  const canStartQuickScan = Boolean(displayLibrary) && !activeJob && !isQuickScanStarting;
  const loadQualityScoreDetail = useEffectEvent(async (fileId: number) => {
    if (qualityScoreDetails[fileId] || qualityScoreLoading[fileId]) {
      return;
    }
    setQualityScoreLoading((current) => ({ ...current, [fileId]: true }));
    try {
      const payload = await api.fileQualityScore(fileId);
      setQualityScoreDetails((current) => ({ ...current, [fileId]: payload }));
    } catch {
      // Ignore transient tooltip fetch errors.
    } finally {
      setQualityScoreLoading((current) => {
        const next = { ...current };
        delete next[fileId];
        return next;
      });
    }
  });
  const loadStreamDetail = useEffectEvent(async (fileId: number) => {
    if (streamDetails[fileId] || streamDetailsLoading[fileId]) {
      return;
    }
    setStreamDetailsLoading((current) => ({ ...current, [fileId]: true }));
    try {
      const payload = await api.fileStreams(fileId);
      setStreamDetails((current) => ({ ...current, [fileId]: payload }));
    } catch {
      // Ignore transient tooltip fetch errors.
    } finally {
      setStreamDetailsLoading((current) => {
        const next = { ...current };
        delete next[fileId];
        return next;
      });
    }
  });

  async function startQuickScan() {
    const currentAuth = authRef.current;
    if (!displayLibrary || activeJob || isQuickScanStarting || (currentAuth.identity && !currentAuth.identity.owner && !(currentAuth.has("library.read", displayLibrary.id) && currentAuth.has("library.scan", displayLibrary.id)))) {
      return;
    }

    setIsQuickScanStarting(true);
    const attemptSync = Boolean(linkedJellyfinLibrary) && (!currentAuth.identity || currentAuth.identity.owner || (currentAuth.has("connector.view") && currentAuth.has("connector.manage")));
    const generation = identityGeneration();
    const source = { area: "library" as const, href: `/libraries/${displayLibrary.id}`, label: displayLibrary.name };
    try {
      const [scanResult, syncResult] = await Promise.allSettled([
        api.scanLibrary(displayLibrary.id, "incremental"),
        attemptSync ? api.syncJellyfin() : Promise.resolve(null),
      ] as const);
      if (generation !== identityGeneration()) return;
      if (scanResult.status === "fulfilled") {
        trackJob(scanResult.value);
        trackExplicitJobStart({ kind: "scan", job: scanResult.value });
      }
      const scanFailed = scanResult.status === "rejected";
      const syncFailed = syncResult.status === "rejected";
      const key = scanFailed ? (syncFailed ? "quickScanBothFailed" : attemptSync ? "quickScanFailedSyncAccepted" : "quickScanFailed") : syncFailed ? "quickScanSyncFailed" : "quickScanAccepted";
      const fallback = scanFailed ? (syncFailed ? "Could not request the scan or synchronization." : attemptSync ? "Synchronization requested, but the scan could not be requested." : "Could not request the scan.") : syncFailed ? "Scan requested, but synchronization could not be requested." : "Scan requested.";
      notifications?.notify({ type: scanFailed ? "error" : syncFailed ? "warning" : "success", message: t(`notifications.actions.integration.${key}`, { defaultValue: fallback }), topicKey: `library:${displayLibrary.id}:quick-scan`, source });
    } finally {
      setIsQuickScanStarting(false);
    }
  }

  const tooltipEnabledColumns = useMemo(
    () =>
      new Set<FileColumnKey>(
        getEnabledLibraryStatisticTableTooltipColumns(savedTableViewSettings, activeLibraryType, {
          showMusicQualityScore,
          hasPlaybackProvider: hasPlaybackData,
        }),
      ),
    [savedTableViewSettings, activeLibraryType, hasPlaybackData, showMusicQualityScore],
  );
  const fileColumns = useMemo(
    () => {
      const allColumns = buildFileColumns(
        t,
        qualityScoreDetails,
        qualityScoreLoading,
        streamDetails,
        streamDetailsLoading,
        loadQualityScoreDetail,
        loadStreamDetail,
        tooltipEnabledColumns,
        hideQualityScoreMeter,
        activeLibraryType,
        inDepthDolbyVisionProfiles,
        analyzedFileNameSource,
        Boolean(linkedJellyfinLibrary),
      );
      // Filter columns by library type
      if (activeLibraryType) {
        return allColumns.filter((col) => {
          if ((activeLibraryType === "music" || activeLibraryType === "audiobooks") && col.key === "quality_score" && !showMusicQualityScore) {
            return false;
          }
          return shouldShowField(col.key, activeLibraryType);
        });
      }
      return allColumns;
    },
    [
      hideQualityScoreMeter,
      inDepthDolbyVisionProfiles,
      loadQualityScoreDetail,
      loadStreamDetail,
      qualityScoreDetails,
      qualityScoreLoading,
      streamDetails,
      streamDetailsLoading,
      t,
      tooltipEnabledColumns,
      activeLibraryType,
      analyzedFileNameSource,
      linkedJellyfinLibrary,
      showMusicQualityScore,
    ],
  );
  const baseSearchConfig = useMemo(() => getLibraryFileSearchConfig("file"), []);
  const BaseSearchIcon = baseSearchConfig.icon;
  const visibleStatisticColumns = useMemo(
    () => getVisibleLibraryStatisticTableColumns(savedTableViewSettings, activeLibraryType, {
      showMusicQualityScore,
      hasPlaybackProvider: hasPlaybackData,
    }),
    [savedTableViewSettings, activeLibraryType, hasPlaybackData, showMusicQualityScore],
  );
  const availableComparisonFields = useMemo(
    () => getComparisonFieldDefinitionsForLibraryType(activeLibraryType, { showMusicQualityScore, hasPlaybackData }),
    [activeLibraryType, hasPlaybackData, showMusicQualityScore],
  );
  const visibleLayoutPanels = useMemo(
    () =>
      activeStatisticLayout.items
        .map((item) => {
          const definition = libraryLayoutPanelDefinitionMap.get(item.statisticId);
          if (!definition) {
            return null;
          }
          if (
            definition.kind === "statistic" &&
            !isLibraryStatisticDefinitionVisibleForLibraryType(definition.statisticDefinition, activeLibraryType, {
              showMusicQualityScore,
              hasVideoMetadata,
              hasPlaybackProvider: hasPlaybackData,
            })
          ) {
            return null;
          }
          return { item, definition };
        })
        .filter((entry): entry is VisibleLibraryLayoutPanel => Boolean(entry)),
    [activeStatisticLayout.items, activeLibraryType, hasPlaybackData, hasVideoMetadata, showMusicQualityScore],
  );
  const visibleLibraryStatisticPanelIds = useMemo(
    () =>
      visibleLayoutPanels
        .filter((panel) => panel.definition.kind === "statistic")
        .map((panel) => panel.item.statisticId),
    [visibleLayoutPanels],
  );
  const visibleLibraryStatisticPanelIdsKey = useMemo(
    () => visibleLibraryStatisticPanelIds.slice().sort().join("|"),
    [visibleLibraryStatisticPanelIds],
  );
  const comparisonPanels = useMemo(
    () =>
      visibleLayoutPanels.filter(
        (panel): panel is VisibleLibraryLayoutPanel & { definition: Extract<LibraryLayoutPanelDefinition, { kind: "statistic" }> } =>
          panel.item.statisticId === "comparison" && panel.definition.kind === "statistic",
      ),
    [visibleLayoutPanels],
  );
  const comparisonPanelsKey = useMemo(
    () =>
      comparisonPanels
        .map(({ item }) => {
          const selection = item.comparisonSelection ?? getComparisonSelection("library");
          const normalizedSelection = normalizeComparisonSelectionForLibraryType(selection, activeLibraryType, {
            showMusicQualityScore,
            hasPlaybackData,
          });
          return `${item.instanceId}:${normalizedSelection.xField}:${normalizedSelection.yField}:${normalizedSelection.renderer}`;
        })
        .join("|"),
    [comparisonPanels, activeLibraryType, hasPlaybackData, showMusicQualityScore],
  );
  const availableStatisticPanelDefinitions = useMemo(
    () =>
      getAvailableStatisticPanelDefinitions("library", draftStatisticLayout).filter((definition) => {
        const panelDefinition = libraryLayoutPanelDefinitionMap.get(definition.id);
        if (!panelDefinition || panelDefinition.kind !== "statistic") {
          return true;
        }
        return isLibraryStatisticDefinitionVisibleForLibraryType(panelDefinition.statisticDefinition, activeLibraryType, {
          showMusicQualityScore,
          hasVideoMetadata,
          hasPlaybackProvider: hasPlaybackData,
        });
      }),
    [draftStatisticLayout, activeLibraryType, hasPlaybackData, hasVideoMetadata, showMusicQualityScore],
  );
  const activeColumns = useMemo(
    () => fileColumns.filter((column) => visibleColumns.includes(column.key)),
    [fileColumns, visibleColumns],
  );
  const activeColumnMap = useMemo(
    () => new Map(activeColumns.map((column) => [column.key, column] as const)),
    [activeColumns],
  );
  const activeColumnSignature = useMemo(
    () => activeColumns.map((column) => column.key).join("|"),
    [activeColumns],
  );
  const groupedAnalyzedFilesEnabled = supportsSeriesGrouping && sortKey === "file";
  const analyzedTableRows = useMemo(
    () =>
      groupedAnalyzedFilesEnabled
        ? buildGroupedAnalyzedRows(
            groupedTopLevelRows,
            expandedSeriesDetailsById,
            loadingSeriesDetailsById,
            seriesDetailErrorById,
            expandedGroupedSeriesIds,
            expandedGroupedSeasonKeys,
            (seriesId) =>
              setExpandedGroupedSeriesIds((current) => ({ ...current, [seriesId]: !(current[seriesId] ?? false) })),
            (seasonKey) =>
              setExpandedGroupedSeasonKeys((current) => ({ ...current, [seasonKey]: !(current[seasonKey] ?? false) })),
            t,
          )
        : files.map((file) => ({ ...file, row_key: `file-${file.id}`, tree_depth: 0 })),
    [
      expandedGroupedSeasonKeys,
      expandedGroupedSeriesIds,
      expandedSeriesDetailsById,
      files,
      groupedAnalyzedFilesEnabled,
      groupedTopLevelRows,
      loadingSeriesDetailsById,
      seriesDetailErrorById,
      t,
    ],
  );
  const analyzedTableRowMeasurementKey = useMemo(
    () =>
      analyzedTableRows
        .map((row) =>
          isGroupedAnalyzedFilesRow(row)
            ? `${row.row_key}:${row.expanded ? 1 : 0}:${row.loadingChildren ? 1 : 0}:${row.errorMessage ?? ""}`
            : row.row_key,
        )
        .join("|"),
    [analyzedTableRows],
  );
  const columnTemplate = useMemo(
    () => buildColumnTemplate(activeColumns, analyzedTableRows, t, columnWidthOverrides),
    [activeColumns, analyzedTableRows, columnWidthOverrides, t],
  );
  const orderedMetadataFieldDefinitions = useMemo(
    () =>
      LIBRARY_METADATA_SEARCH_FIELDS
        .filter((field) =>
          field === "jellyfin_name"
            ? Boolean(linkedJellyfinLibrary)
            : !activeLibraryType || shouldShowField(field, activeLibraryType),
        )
        .map((id) => ({ id })),
    [activeLibraryType, linkedJellyfinLibrary],
  );
  const orderedSelectedMetadataFields = useMemo(
    () =>
      orderedMetadataFieldDefinitions
        .map((definition) => definition.id)
        .filter((field) => selectedMetadataFields.includes(field)),
    [orderedMetadataFieldDefinitions, selectedMetadataFields],
  );
  const searchFieldErrors = useMemo(() => buildSearchFieldErrorMap(fieldValues), [fieldValues]);
  const hasInvalidSearchField = useMemo(
    () => Object.keys(searchFieldErrors).length > 0,
    [searchFieldErrors],
  );
  const nextSearchFilters = useMemo(
    () => buildActiveSearchFilters(baseSearch, orderedSelectedMetadataFields, fieldValues),
    [baseSearch, fieldValues, orderedSelectedMetadataFields],
  );
  const appliedSearchFilterKey = useMemo(
    () => serializeLibraryFileSearchFilters(appliedSearchFilters),
    [appliedSearchFilters],
  );
  const [debouncedAppliedSearchFilterKey, setDebouncedAppliedSearchFilterKey] =
    useState(appliedSearchFilterKey);
  const deferredDuplicateSearch = useDeferredValue(duplicateSearch);
  const debouncedAppliedSearchFilters = useMemo(
    () => deserializeLibraryFileSearchFilters(debouncedAppliedSearchFilterKey),
    [debouncedAppliedSearchFilterKey],
  );
  const hasAppliedSearchFilters = useMemo(
    () => hasActiveSearchFilters(debouncedAppliedSearchFilters),
    [debouncedAppliedSearchFilters],
  );
  useEffect(() => {
    const timeoutId = window.setTimeout(
      () => setDebouncedAppliedSearchFilterKey(appliedSearchFilterKey),
      FILE_SEARCH_DEBOUNCE_MS,
    );
    return () => window.clearTimeout(timeoutId);
  }, [appliedSearchFilterKey]);
  const duplicateSearchTokens = useMemo(
    () => searchValueTokens(deferredDuplicateSearch),
    [deferredDuplicateSearch],
  );
  const includeSuppressedDuplicateGroups = duplicateViewMode === "hidden";
  const resolvedDuplicateGroups = useMemo(() => {
    if (!duplicateGroups || duplicateGroups.include_suppressed !== includeSuppressedDuplicateGroups) {
      return null;
    }
    return duplicateGroups;
  }, [duplicateGroups, includeSuppressedDuplicateGroups]);
  const duplicateViewOptions = useMemo(
    () =>
      [
        { key: "all", label: t("libraryDetail.duplicates.view.all"), icon: Layers3 },
        { key: "filehash", label: t("libraryDetail.duplicates.view.onlyHash"), icon: Hash },
        { key: "filename", label: t("libraryDetail.duplicates.view.onlyFilename"), icon: FileText },
        { key: "hidden", label: t("libraryDetail.duplicates.view.hidden"), icon: EyeOff },
      ] as const,
    [t],
  );
  const duplicateViewUnavailableTooltip = (key: DuplicatePanelViewMode): string | null => {
    if (key === "filehash" && !supportsHashDuplicateView) {
      return t("libraryDetail.duplicates.view.onlyHashUnavailable");
    }
    if (key === "filename" && !supportsFilenameDuplicateView) {
      return t("libraryDetail.duplicates.view.onlyFilenameUnavailable");
    }
    return null;
  };
  const duplicateViewFilteredGroups = useMemo(() => {
    if (!resolvedDuplicateGroups) {
      return [];
    }
    switch (duplicateViewMode) {
      case "all":
        return resolvedDuplicateGroups.items;
      case "filehash":
        return resolvedDuplicateGroups.items.filter((group) => group.mode === "filehash");
      case "filename":
        return resolvedDuplicateGroups.items.filter((group) => group.mode === "filename");
      case "hidden":
        return resolvedDuplicateGroups.items.filter((group) => group.suppressed);
    }
  }, [duplicateViewMode, resolvedDuplicateGroups]);
  const filteredDuplicateGroups = useMemo(() => {
    if (duplicateViewFilteredGroups.length === 0) {
      return [];
    }
    if (duplicateSearchTokens.length === 0) {
      return duplicateViewFilteredGroups;
    }
    return duplicateViewFilteredGroups.flatMap((group) => {
      const groupMatches = matchesSearchTokens(`${group.label} ${group.signature}`, duplicateSearchTokens);
      if (groupMatches) {
        return [group];
      }

      const matchingItems = group.items.filter((item) =>
        matchesSearchTokens(`${item.filename} ${item.display_path ?? item.relative_path}`, duplicateSearchTokens),
      );
      if (matchingItems.length === 0) {
        return [];
      }

      return [{ ...group, items: matchingItems }];
    });
  }, [duplicateSearchTokens, duplicateViewFilteredGroups]);
  const hasAnyDuplicateGroupsAvailable = Boolean(
    duplicateGroups && (duplicateGroups.total_groups > 0 || duplicateGroups.suppressed_group_count > 0),
  );
  const fileQueryKey = useMemo(
    () => buildFileCacheKey(libraryId, debouncedAppliedSearchFilterKey, sortKey, sortDirection),
    [debouncedAppliedSearchFilterKey, libraryId, sortDirection, sortKey],
  );
  const activeFileQueryKeyRef = useRef(fileQueryKey);
  const hasLoadedFilesOnceRef = useRef(false);
  const filesRef = useRef<MediaFileRow[]>([]);
  const groupedTopLevelRowsRef = useRef<GroupedMediaTableEntry[]>([]);
  const analyzedFilesPanelRef = useRef<HTMLDivElement | null>(null);
  const pendingStatisticFocusFieldRef = useRef<LibraryFileMetadataSearchField | null>(null);
  const dataTableShellRef = useRef<HTMLDivElement | null>(null);
  const headerCellRefs = useRef<Partial<Record<FileColumnKey, HTMLDivElement | null>>>({});
  const searchToolsHeaderRef = useRef<HTMLDivElement | null>(null);
  const attachSearchToolsHeader = useCallback((element: HTMLDivElement | null) => {
    searchToolsHeaderRef.current = element;
    const cleanupWidth = syncMetadataSearchWidth(element);
    return () => {
      cleanupWidth?.();
      searchToolsHeaderRef.current = null;
    };
  }, []);
  const searchToolsBodyRef = useRef<HTMLDivElement | null>(null);
  const inflightRequestGateRef = useRef(new InflightPageRequestGate());
  const resizeStateRef = useRef<{
    columnKey: FileColumnKey;
    startX: number;
    startWidth: number;
    minPx: number;
    maxPx: number;
  } | null>(null);
  const previousLibraryIdRef = useRef(libraryId);
  const summaryAbortRef = useRef<AbortController | null>(null);
  const statisticsAbortRef = useRef<AbortController | null>(null);
  const historyQueryRef = useRef<string | null>(null);
  const historyAbortRef = useRef<AbortController | null>(null);
  const comparisonAbortRef = useRef<Map<string, AbortController>>(new Map());
  const duplicateGroupsAbortRef = useRef<AbortController | null>(null);
  const filesAbortRef = useRef<AbortController | null>(null);
  const filesCountAbortRef = useRef<AbortController | null>(null);
  const seriesDetailAbortRef = useRef<Map<number, AbortController>>(new Map());
  const exportAbortRef = useRef<AbortController | null>(null);
  const hasMoreFiles = hasMoreFilePages;
  const visibleSourceLength = groupedAnalyzedFilesEnabled ? groupedTopLevelRows.length : files.length;
  const filesTotalLabel = filesTotal === null ? "..." : String(filesTotal);
  const filesTotalAriaCount = filesTotal ?? visibleSourceLength;
  const rowVirtualizer = useVirtualizer({
    count: analyzedTableRows.length,
    getScrollElement: () => dataTableShellRef.current,
    estimateSize: () => ROW_ESTIMATE_PX,
    initialRect: {
      width: 0,
      height: ROW_ESTIMATE_PX * 8,
    },
    overscan: OVERSCAN_ROWS,
  });
  const virtualRows = rowVirtualizer.getVirtualItems();
  const renderedRows = virtualRows.length
    ? virtualRows
    : analyzedTableRows.slice(0, FALLBACK_VISIBLE_ROWS).map((_, index) => ({
        index,
        start: index * ROW_ESTIMATE_PX,
      }));

  useLayoutEffect(() => {
    rowVirtualizer.measure();
    const frame = requestAnimationFrame(() => {
      rowVirtualizer.measure();
    });
    return () => cancelAnimationFrame(frame);
  }, [analyzedTableRowMeasurementKey, columnTemplate, rowVirtualizer]);

  const toggleMetadataField = useEffectEvent((field: LibraryFileMetadataSearchField) => {
    startTransition(() => {
      setSelectedMetadataFields((current) => {
        if (current.includes(field)) {
          return current.filter((entry) => entry !== field);
        }
        return [...current, field];
      });
      setFieldValues((current) => {
        if (!(field in current)) {
          return current;
        }
        const next = { ...current };
        delete next[field];
        return next;
      });
    });
  });

  const removeMetadataField = useEffectEvent((field: LibraryFileMetadataSearchField) => {
    startTransition(() => {
      setSelectedMetadataFields((current) => current.filter((entry) => entry !== field));
      setFieldValues((current) => {
        const next = { ...current };
        delete next[field];
        return next;
      });
    });
  });

  const updateMetadataFieldValue = useEffectEvent((field: LibraryFileMetadataSearchField, value: string) => {
    startTransition(() => {
      setFieldValues((current) => ({ ...current, [field]: value }));
    });
  });

  const beginColumnResize = useEffectEvent((columnKey: FileColumnKey, event: ReactPointerEvent<HTMLButtonElement>) => {
    event.preventDefault();
    event.stopPropagation();

    const column = activeColumnMap.get(columnKey);
    const headerCell = headerCellRefs.current[columnKey];
    if (!column || !headerCell) {
      return;
    }

    const bounds = columnResizeBounds(column);
    resizeStateRef.current = {
      columnKey,
      startX: event.clientX,
      startWidth: headerCell.getBoundingClientRect().width,
      minPx: bounds.minPx,
      maxPx: bounds.maxPx,
    };
    document.body.classList.add("is-column-resizing");
  });

  const resetColumnWidth = useEffectEvent((columnKey: FileColumnKey) => {
    setColumnWidthOverrides((current) => {
      if (!(columnKey in current)) {
        return current;
      }
      const next = { ...current };
      delete next[columnKey];
      return saveLibraryFileColumnWidths(next);
    });
  });

  const applyMetadataFilters = useEffectEvent((nextFilters: Partial<Record<LibraryFileMetadataSearchField, string>>) => {
    const filterEntries = Object.entries(nextFilters)
      .map(([field, value]) => [field as LibraryFileMetadataSearchField, value?.trim() ?? ""] as const)
      .filter(([, value]) => Boolean(value));

    if (filterEntries.length === 0) {
      return;
    }

    const firstNewField = filterEntries.find(([field]) => !selectedMetadataFields.includes(field))?.[0] ?? null;

    startTransition(() => {
      setSelectedMetadataFields((current) => {
        const next = new Set(current);
        for (const [field] of filterEntries) {
          next.add(field);
        }
        return LIBRARY_METADATA_SEARCH_FIELDS.filter((field) => next.has(field));
      });
      setFieldValues((current) => {
        let changed = false;
        const next = { ...current };
        for (const [field, value] of filterEntries) {
          if ((current[field]?.trim() ?? "") === value) {
            continue;
          }
          next[field] = value;
          changed = true;
        }
        if (!changed) {
          return current;
        }
        return next;
      });
    });

    if (firstNewField) {
      pendingStatisticFocusFieldRef.current = firstNewField;
    }
    requestAnimationFrame(() => {
      analyzedFilesPanelRef.current?.scrollIntoView?.({ behavior: "smooth", block: "start" });
    });
  });

  const applyStatisticFilter = useEffectEvent((field: LibraryFileMetadataSearchField, rawValue: string) => {
    const normalizedValue = rawValue.trim();
    if (!normalizedValue) {
      return;
    }
    applyMetadataFilters({ [field]: normalizedValue });
  });

  const loadLibrarySummary = useEffectEvent(async (showLoading = false) => {
    summaryAbortRef.current?.abort();
    const controller = new AbortController();
    summaryAbortRef.current = controller;

    if (showLoading) {
      setIsSummaryLoading(true);
    }

    try {
      const payload = await api.librarySummary(libraryId, controller.signal);
      librarySummaryCache.set(libraryId, payload);
      writeLibrarySessionCache("summary", libraryId, payload);
      setLibrarySummary(payload);
      setSummaryError(null);
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      setSummaryError((reason as Error).message);
    } finally {
      if (summaryAbortRef.current === controller) {
        summaryAbortRef.current = null;
      }
      if (showLoading) {
        setIsSummaryLoading(false);
      }
    }
  });

  const loadLibraryStatistics = useEffectEvent(async (showLoading = false) => {
    statisticsAbortRef.current?.abort();
    const controller = new AbortController();
    statisticsAbortRef.current = controller;

    if (showLoading) {
      setIsStatisticsLoading(true);
    } else {
      setIsStatisticsRefreshing(true);
    }
    setStatisticsError(null);

    try {
      const payload = await api.libraryStatistics(libraryId, controller.signal, visibleLibraryStatisticPanelIds);
      const cacheKey = buildLibraryStatisticsCacheKey(libraryId, visibleLibraryStatisticPanelIds);
      libraryStatisticsCache.set(cacheKey, payload);
      writeLibrarySessionCache("statistics", cacheKey, payload);
      setLibraryStatistics(payload);
      setStatisticsError(null);
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      setStatisticsError((reason as Error).message);
    } finally {
      if (statisticsAbortRef.current === controller) {
        statisticsAbortRef.current = null;
        if (showLoading) {
          setIsStatisticsLoading(false);
        } else {
          setIsStatisticsRefreshing(false);
        }
      }
    }
  });

  const loadLibraryHistory = useEffectEvent(async (showLoading = false) => {
    historyAbortRef.current?.abort();
    const controller = new AbortController();
    historyAbortRef.current = controller;

    if (showLoading) {
      setIsHistoryLoading(true);
    } else {
      setIsHistoryRefreshing(true);
    }
    const queryKey = JSON.stringify([libraryId, historyQuery(selectedHistoryMetric, historyRange)]);
    if (historyQueryRef.current !== queryKey) {
      setLibraryHistory(null);
      setIsHistoryLoading(true);
    }
    historyQueryRef.current = queryKey;
    setHistoryError(null);

    try {
      const payload = await api.libraryHistory(libraryId, controller.signal, historyQuery(selectedHistoryMetric, historyRange));
      if (controller.signal.aborted) return;
      libraryHistoryCache.set(libraryId, payload);
      writeLibrarySessionCache("history", libraryId, payload);
      setLibraryHistory(payload);
      setHistoryError(null);
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      setHistoryError((reason as Error).message);
    } finally {
      if (historyAbortRef.current === controller) {
        historyAbortRef.current = null;
        setIsHistoryLoading(false);
        setIsHistoryRefreshing(false);
      }
    }
  });

  const loadDuplicateGroups = useEffectEvent(async (showLoading = false) => {
    duplicateGroupsAbortRef.current?.abort();
    const controller = new AbortController();
    duplicateGroupsAbortRef.current = controller;

    if (showLoading) {
      setIsDuplicateGroupsLoading(true);
    }

    try {
      const payload = await api.libraryDuplicates(libraryId, {
        offset: 0,
        limit: 25,
        includeSuppressed: includeSuppressedDuplicateGroups,
        signal: controller.signal,
      });
      libraryDuplicateGroupsCache.set(buildDuplicateGroupsCacheKey(libraryId, includeSuppressedDuplicateGroups), payload);
      setDuplicateGroups(payload);
      setDuplicateGroupsError(null);
      return true;
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      setDuplicateGroupsError((reason as Error).message);
      return false;
    } finally {
      if (duplicateGroupsAbortRef.current === controller) {
        duplicateGroupsAbortRef.current = null;
      }
      if (showLoading) {
        setIsDuplicateGroupsLoading(false);
      }
    }
  });

  const toggleDuplicateSuppression = useEffectEvent(async (
    mode: "filename" | "filehash",
    signature: string,
    suppressed: boolean,
  ) => {
    if (!canEditDuplicates) return;
    const pendingKey = buildDuplicateGroupKey(mode, signature);
    setDuplicateSuppressionPendingKey(pendingKey);
    const generation = identityGeneration();
    const notice = (type: "success" | "error" | "warning", key: string, fallback: string) => {
      if (generation !== identityGeneration()) return;
      notifications?.notify({ type, message: t(`notifications.actions.integration.${key}`, { defaultValue: fallback }), topicKey: `library:${libraryId}:duplicates`, source: { area: "library", href: `/libraries/${libraryId}`, label: displayLibrary?.name ?? t("settings.title", { defaultValue: "Library" }) } });
    };
    try {
      if (suppressed) {
        await api.unsuppressDuplicateGroup(libraryId, { mode, signature });
      } else {
        await api.suppressDuplicateGroup(libraryId, { mode, signature });
      }
      libraryDuplicateGroupsCache.delete(buildDuplicateGroupsCacheKey(libraryId, false));
      libraryDuplicateGroupsCache.delete(buildDuplicateGroupsCacheKey(libraryId, true));
      notice("success", suppressed ? "duplicateRestored" : "duplicateHidden", suppressed ? "Duplicate group restored." : "Duplicate group hidden.");
      const refreshed = await loadDuplicateGroups(false);
      if (refreshed === false) notice("warning", "duplicateRefreshFailed", "The group was updated, but the list could not be refreshed.");
    } catch {
      notice("error", "duplicateUpdateFailed", "Could not update the duplicate group.");
    } finally {
      setDuplicateSuppressionPendingKey(null);
    }
  });

  const loadFilesPage = useEffectEvent(async (
    offset: number,
    append: boolean,
    queryKey: string,
    behavior: FilePageLoadBehavior = {},
  ) => {
    const cursor = append ? filesNextCursor : null;
    const requestKey = buildFilePageRequestKey(queryKey, cursor ?? offset);
    if (!inflightRequestGateRef.current.begin(requestKey)) {
      return;
    }

    filesAbortRef.current?.abort();
    const controller = new AbortController();
    filesAbortRef.current = controller;

    if (append) {
      setIsLoadingMore(true);
    } else {
      const transition = resolveFileLoadTransition({
        hasCachedFiles: false,
        currentFilesLength: filesRef.current.length,
        isSameLibrary: previousLibraryIdRef.current === libraryId,
        hasLoadedFilesOnce: hasLoadedFilesOnceRef.current,
      });
      const showFullLoader = behavior.showFullLoader ?? transition.showFullLoader;
      const showInlineRefresh = behavior.showInlineRefresh ?? transition.showInlineRefresh;
      setIsFilesLoading(showFullLoader);
      setIsFilesRefreshing(showInlineRefresh);
    }

    try {
      const payload = await api.libraryFiles(libraryId, {
        offset: cursor ? 0 : offset,
        limit: PAGE_SIZE,
        cursor,
        includeTotal: false,
        filters: debouncedAppliedSearchFilters,
        sortKey,
        sortDirection,
        signal: controller.signal,
      });
      if (activeFileQueryKeyRef.current !== queryKey) {
        return;
      }

      const nextItems = append ? mergeUniqueFiles(filesRef.current, payload.items) : payload.items;
      if (!append) {
        hasLoadedFilesOnceRef.current = true;
      }
      libraryFileListCache.set(queryKey, {
        total: payload.total ?? filesTotal,
        nextCursor: payload.next_cursor,
        hasMore: payload.has_more,
        items: nextItems,
      });
      startTransition(() => {
        setFiles(nextItems);
        setFilesTotal(payload.total ?? filesTotal);
        setFilesNextCursor(payload.next_cursor);
        setHasMoreFilePages(payload.has_more);
      });
      setFilesError(null);
      if (!append && payload.total === null) {
        filesCountAbortRef.current?.abort();
        const countController = new AbortController();
        filesCountAbortRef.current = countController;
        api.libraryFiles(libraryId, {
          offset: 0,
          limit: 0,
          includeTotal: true,
          filters: debouncedAppliedSearchFilters,
          sortKey,
          sortDirection,
          signal: countController.signal,
        })
          .then((countPayload) => {
            if (activeFileQueryKeyRef.current !== queryKey) {
              return;
            }
            setFilesTotal(countPayload.total);
            const cached = libraryFileListCache.get(queryKey);
            if (cached) {
              libraryFileListCache.set(queryKey, { ...cached, total: countPayload.total });
            }
          })
          .catch((reason: Error) => {
            if (reason.name !== "AbortError" && activeFileQueryKeyRef.current === queryKey) {
              setFilesError(reason.message);
            }
          })
          .finally(() => {
            if (filesCountAbortRef.current === countController) {
              filesCountAbortRef.current = null;
            }
          });
      }
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      if (activeFileQueryKeyRef.current === queryKey) {
        setFilesError((reason as Error).message);
      }
    } finally {
      inflightRequestGateRef.current.end(requestKey);
      const isActiveRequest = filesAbortRef.current === controller;
      if (isActiveRequest) {
        filesAbortRef.current = null;
      }
      if (append) {
        setIsLoadingMore(false);
      } else if (isActiveRequest) {
        setIsFilesLoading(false);
        setIsFilesRefreshing(false);
      }
    }
  });

  const loadGroupedFilesPage = useEffectEvent(async (
    offset: number,
    append: boolean,
    queryKey: string,
    behavior: FilePageLoadBehavior = {},
  ) => {
    const cursor = append ? filesNextCursor : null;
    const requestKey = buildFilePageRequestKey(`grouped:${queryKey}`, cursor ?? offset);
    if (!inflightRequestGateRef.current.begin(requestKey)) {
      return;
    }

    filesAbortRef.current?.abort();
    const controller = new AbortController();
    filesAbortRef.current = controller;

    if (append) {
      setIsLoadingMore(true);
    } else {
      const transition = resolveFileLoadTransition({
        hasCachedFiles: false,
        currentFilesLength: groupedTopLevelRowsRef.current.length,
        isSameLibrary: previousLibraryIdRef.current === libraryId,
        hasLoadedFilesOnce: hasLoadedFilesOnceRef.current,
      });
      const showFullLoader = behavior.showFullLoader ?? transition.showFullLoader;
      const showInlineRefresh = behavior.showInlineRefresh ?? transition.showInlineRefresh;
      setIsFilesLoading(showFullLoader);
      setIsFilesRefreshing(showInlineRefresh);
    }

    try {
      const payload = await api.libraryGroupedFiles(libraryId, {
        offset: cursor ? 0 : offset,
        limit: PAGE_SIZE,
        cursor,
        includeTotal: true,
        filters: debouncedAppliedSearchFilters,
        sortKey,
        sortDirection,
        signal: controller.signal,
      });
      if (activeFileQueryKeyRef.current !== queryKey) {
        return;
      }

      const nextItems = append
        ? mergeUniqueGroupedEntries(groupedTopLevelRowsRef.current, payload.items)
        : payload.items;
      if (!append) {
        hasLoadedFilesOnceRef.current = true;
      }
      libraryGroupedFileListCache.set(queryKey, {
        total: payload.total,
        nextCursor: payload.next_cursor,
        hasMore: payload.has_more,
        items: nextItems,
      });
      startTransition(() => {
        setGroupedTopLevelRows(nextItems);
        setFilesTotal(payload.total);
        setFilesNextCursor(payload.next_cursor);
        setHasMoreFilePages(payload.has_more);
      });
      setFilesError(null);
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      if (activeFileQueryKeyRef.current === queryKey) {
        setFilesError((reason as Error).message);
      }
    } finally {
      inflightRequestGateRef.current.end(requestKey);
      const isActiveRequest = filesAbortRef.current === controller;
      if (isActiveRequest) {
        filesAbortRef.current = null;
      }
      if (append) {
        setIsLoadingMore(false);
      } else if (isActiveRequest) {
        setIsFilesLoading(false);
        setIsFilesRefreshing(false);
      }
    }
  });

  const loadGroupedSeriesDetail = useEffectEvent(async (seriesId: number, queryKey: string) => {
    const cacheKey = buildLibrarySeriesGroupedDetailCacheKey(
      libraryId,
      seriesId,
      debouncedAppliedSearchFilterKey,
    );
    const cachedDetail = librarySeriesGroupedDetailCache.get(cacheKey);
    if (cachedDetail) {
      setExpandedSeriesDetailsById((current) => (current[seriesId] ? current : { ...current, [seriesId]: cachedDetail }));
      setSeriesDetailErrorById((current) => ({ ...current, [seriesId]: null }));
      return;
    }

    if (loadingSeriesDetailsById[seriesId]) {
      return;
    }

    seriesDetailAbortRef.current.get(seriesId)?.abort();
    const controller = new AbortController();
    seriesDetailAbortRef.current.set(seriesId, controller);
    setLoadingSeriesDetailsById((current) => ({ ...current, [seriesId]: true }));
    setSeriesDetailErrorById((current) => ({ ...current, [seriesId]: null }));

    try {
      const payload = await api.librarySeriesGroupedDetail(libraryId, seriesId, {
        filters: debouncedAppliedSearchFilters,
        signal: controller.signal,
      });
      if (activeFileQueryKeyRef.current !== queryKey) {
        return;
      }
      librarySeriesGroupedDetailCache.set(cacheKey, payload);
      setExpandedSeriesDetailsById((current) => ({ ...current, [seriesId]: payload }));
      setSeriesDetailErrorById((current) => ({ ...current, [seriesId]: null }));
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      if (activeFileQueryKeyRef.current === queryKey) {
        setSeriesDetailErrorById((current) => ({ ...current, [seriesId]: (reason as Error).message }));
      }
    } finally {
      if (seriesDetailAbortRef.current.get(seriesId) === controller) {
        seriesDetailAbortRef.current.delete(seriesId);
      }
      setLoadingSeriesDetailsById((current) => ({ ...current, [seriesId]: false }));
    }
  });

  const exportCsv = useEffectEvent(async () => {
    if (!displayLibrary || hasInvalidSearchField || isExporting) {
      return;
    }

    exportAbortRef.current?.abort();
    const controller = new AbortController();
    exportAbortRef.current = controller;
    setIsExporting(true);

    try {
      const payload = await api.downloadLibraryFilesCsv(libraryId, {
        filters: appliedSearchFilters,
        sortKey,
        sortDirection,
        signal: controller.signal,
      });
      const objectUrl = window.URL.createObjectURL(payload.blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = payload.filename ?? buildCsvFallbackFilename(displayLibrary.name);
      document.body.append(anchor);
      anchor.click();
      anchor.remove();
      window.URL.revokeObjectURL(objectUrl);
      if (notificationIdentity === identityGeneration()) notifications?.notify({ type: "info", message: t("notifications.actions.libraries.exportStarted", { defaultValue: "CSV download started." }), topicKey: `libraries:export:${libraryId}`, source: { area: "library", href: `/libraries/${libraryId}`, label: displayLibrary.name } });
    } catch (reason) {
      if ((reason as Error).name === "AbortError") {
        return;
      }
      if (notificationIdentity === identityGeneration()) notifications?.notify({ type: "error", message: t("notifications.actions.libraries.exportFailed", { defaultValue: "Could not export the file list." }), topicKey: `libraries:export:${libraryId}`, source: { area: "library", href: `/libraries/${libraryId}`, label: displayLibrary.name } });
    } finally {
      if (exportAbortRef.current === controller) {
        exportAbortRef.current = null;
      }
      setIsExporting(false);
    }
  });

  function updateSort(nextKey: FileColumnKey) {
    startTransition(() => {
      if (sortKey === nextKey) {
        setSortDirection((current) => (current === "asc" ? "desc" : "asc"));
        return;
      }

      setSortKey(nextKey);
      setSortDirection(nextKey === "quality_score" ? "desc" : "asc");
    });
  }

  useEffect(() => {
    activeFileQueryKeyRef.current = fileQueryKey;
  }, [fileQueryKey]);

  useEffect(() => {
    setAnalyzedFileNameSource("file");
  }, [libraryId]);

  useEffect(() => {
    const nextTableState = readLibraryDetailTableState(libraryId);
    initialTableStateRef.current = nextTableState;
    skipNextTableStateSaveRef.current = true;
    setSortKey(nextTableState.sortKey);
    setSortDirection(nextTableState.sortDirection);
    setBaseSearch(nextTableState.baseSearch);
    setSelectedMetadataFields(nextTableState.selectedMetadataFields);
    setFieldValues(nextTableState.fieldValues);
    setAppliedSearchFilters(nextTableState.appliedSearchFilters);
    setIsDuplicatesPanelCollapsed(readDuplicatePanelCollapsedPreference(libraryId));
    setIsHistoryPanelCollapsed(readHistoryPanelCollapsedPreference(libraryId));
  }, [libraryId]);

  useEffect(() => {
    if (skipNextTableStateSaveRef.current) {
      skipNextTableStateSaveRef.current = false;
      return;
    }

    saveLibraryDetailTableState(libraryId, {
      sortKey,
      sortDirection,
      baseSearch,
      selectedMetadataFields,
      fieldValues,
      appliedSearchFilters,
    });
  }, [appliedSearchFilters, baseSearch, fieldValues, libraryId, selectedMetadataFields, sortDirection, sortKey]);

  useEffect(() => {
    preferenceStorage.setItem(
      buildDuplicatePanelCollapseStorageKey(libraryId),
      isDuplicatesPanelCollapsed ? "true" : "false",
    );
  }, [isDuplicatesPanelCollapsed, libraryId]);

  useEffect(() => {
    preferenceStorage.setItem(
      buildHistoryPanelCollapseStorageKey(libraryId),
      isHistoryPanelCollapsed ? "true" : "false",
    );
  }, [isHistoryPanelCollapsed, libraryId]);

  useEffect(() => {
    preferenceStorage.setItem(HISTORY_SELECTED_METRIC_STORAGE_KEY, selectedHistoryMetric);
  }, [selectedHistoryMetric]);

  useEffect(() => {
    function handlePointerMove(event: PointerEvent) {
      const resizeState = resizeStateRef.current;
      if (!resizeState) {
        return;
      }

      const nextWidth = clampWidth(
        resizeState.startWidth + (event.clientX - resizeState.startX),
        resizeState.minPx,
        resizeState.maxPx,
      );

      setColumnWidthOverrides((current) => {
        if (current[resizeState.columnKey] === nextWidth) {
          return current;
        }
        return saveLibraryFileColumnWidths({
          ...current,
          [resizeState.columnKey]: nextWidth,
        });
      });
    }

    function handlePointerUp() {
      if (!resizeStateRef.current) {
        return;
      }
      resizeStateRef.current = null;
      document.body.classList.remove("is-column-resizing");
    }

    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", handlePointerUp);
    window.addEventListener("pointercancel", handlePointerUp);

    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", handlePointerUp);
      window.removeEventListener("pointercancel", handlePointerUp);
      document.body.classList.remove("is-column-resizing");
    };
  }, []);

  useEffect(() => {
    setDuplicateSearch("");
    setDuplicateViewMode("all");
  }, [libraryId]);

  useEffect(() => {
    const nextLayoutResult = getStatisticPanelLayoutReadResult("library", libraryId, statisticLayoutOptions);
    setSavedStatisticLayout(nextLayoutResult.layout);
    setDraftStatisticLayout(cloneStatisticPanelLayout(nextLayoutResult.layout));
    setStatisticLayoutMigrationIssues(nextLayoutResult.issues);
    setIsEditingStatisticLayout(false);
    setDraggedStatisticPanelId(null);
    setDropTargetStatisticPanelId(null);
  }, [libraryId, statisticLayoutOptions]);

  useEffect(() => {
    const nextSettings = getLibraryStatisticsSettings(tableViewSettingsScope);
    setSavedTableViewSettings(nextSettings);
    setDraftTableViewSettings(cloneLibraryStatisticsSettings(nextSettings));
    setIsEditingTableView(false);
  }, [tableViewSettingsScope]);

  useEffect(() => {
    if (hasInvalidSearchField) {
      return;
    }
    setAppliedSearchFilters(nextSearchFilters);
  }, [hasInvalidSearchField, nextSearchFilters]);

  function applySearchImmediately(event: ReactKeyboardEvent<HTMLInputElement>) {
    if (event.key !== "Enter" || event.nativeEvent.isComposing || hasInvalidSearchField) return;
    event.preventDefault();
    setAppliedSearchFilters(nextSearchFilters);
    setDebouncedAppliedSearchFilterKey(serializeLibraryFileSearchFilters(nextSearchFilters));
  }

  useEffect(() => {
    filesRef.current = files;
  }, [files]);

  useEffect(() => {
    groupedTopLevelRowsRef.current = groupedTopLevelRows;
  }, [groupedTopLevelRows]);

  useEffect(() => {
    if (!pickerOpen) {
      return;
    }

    const handlePointerDown = (event: PointerEvent) => {
      if (
        searchToolsHeaderRef.current?.contains(event.target as Node) ||
        searchToolsBodyRef.current?.contains(event.target as Node)
      ) {
        return;
      }
      setPickerOpen(false);
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPickerOpen(false);
      }
    };

    document.addEventListener("pointerdown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("pointerdown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [pickerOpen]);

  useEffect(() => {
    const pendingField = pendingStatisticFocusFieldRef.current;
    if (!pendingField || !orderedSelectedMetadataFields.includes(pendingField)) {
      return;
    }

    document.getElementById(`library-metadata-search-${pendingField}`)?.focus();
    pendingStatisticFocusFieldRef.current = null;
  }, [orderedSelectedMetadataFields]);

  useEffect(() => {
    setVisibleColumns(["file", ...visibleStatisticColumns]);
  }, [visibleStatisticColumns]);

  useEffect(() => {
    if (visibleColumns.includes(sortKey)) {
      return;
    }
    setSortKey("file");
    setSortDirection("asc");
  }, [sortKey, visibleColumns]);

  useEffect(() => {
    setKnownHasVideoMetadata(undefined);
  }, [libraryId]);

  useEffect(() => {
    if (libraryStatistics !== null) {
      setKnownHasVideoMetadata(libraryStatistics.video_bit_depth_distribution.length > 0);
    }
  }, [libraryStatistics]);

  useEffect(() => {
    const storedSummary =
      librarySummaryCache.get(libraryId) ??
      readLibrarySessionCache<LibrarySummary>("summary", libraryId) ??
      null;
    const cachedSummary =
      storedSummary && fallbackSummary
      && storedSummary.linked_jellyfin_library?.id !== fallbackSummary.linked_jellyfin_library?.id
        ? { ...storedSummary, linked_jellyfin_library: fallbackSummary.linked_jellyfin_library ?? null }
        : storedSummary ?? fallbackSummary ?? null;
    const cachedHistory =
      libraryHistoryCache.get(libraryId) ??
      readLibrarySessionCache<LibraryHistoryResponse>("history", libraryId) ??
      null;

    setComparisonByPanel({});
    setComparisonErrorByPanel({});
    setComparisonLoadingByPanel({});
    setLibrarySummary(cachedSummary);
    setLibraryHistory(cachedHistory);
    setGroupedTopLevelRows([]);
    setExpandedSeriesDetailsById({});
    setLoadingSeriesDetailsById({});
    setSeriesDetailErrorById({});
    setExpandedGroupedSeriesIds({});
    setExpandedGroupedSeasonKeys({});
    setSummaryError(null);
    setHistoryError(null);
    setIsSummaryLoading(cachedSummary === null);
    setIsHistoryLoading(cachedHistory === null);
    setIsHistoryRefreshing(false);

    void loadLibrarySummary(cachedSummary === null);
  }, [libraryId]);

  useEffect(() => {
    void loadLibraryHistory(true);
  }, [libraryId, selectedHistoryMetric, historyRange]);

  useEffect(() => {
    const duplicateGroupsCacheKey = buildDuplicateGroupsCacheKey(libraryId, includeSuppressedDuplicateGroups);
    const cachedDuplicateGroups = libraryDuplicateGroupsCache.get(duplicateGroupsCacheKey) ?? null;
    setDuplicateGroups(cachedDuplicateGroups);
    setDuplicateGroupsError(null);
    setIsDuplicateGroupsLoading(cachedDuplicateGroups === null);
    void loadDuplicateGroups(cachedDuplicateGroups === null);
  }, [includeSuppressedDuplicateGroups, libraryId]);

  useEffect(() => {
    const statisticsCacheKey = buildLibraryStatisticsCacheKey(libraryId, visibleLibraryStatisticPanelIds);
    const cachedStatistics =
      libraryStatisticsCache.get(statisticsCacheKey) ??
      readLibrarySessionCache<LibraryStatistics>("statistics", statisticsCacheKey) ??
      null;

    setLibraryStatistics(cachedStatistics);
    setStatisticsError(null);
    setIsStatisticsLoading(cachedStatistics === null);
    setIsStatisticsRefreshing(false);
    void loadLibraryStatistics(cachedStatistics === null);
  }, [libraryId, visibleLibraryStatisticPanelIdsKey]);

  useEffect(() => {
    if (!groupedAnalyzedFilesEnabled) {
      return;
    }

    setExpandedGroupedSeriesIds((current) => {
      let changed = false;
      const next = { ...current };
      for (const entry of groupedTopLevelRows) {
        if (entry.kind === "series" && next[entry.series_id] === undefined) {
          next[entry.series_id] = false;
          changed = true;
        }
      }
      return changed ? next : current;
    });

    setExpandedGroupedSeasonKeys((current) => {
      let changed = false;
      const next = { ...current };
      for (const detail of Object.values(expandedSeriesDetailsById)) {
        for (const season of detail.seasons) {
          const seasonKey = `series-${detail.id}-season-${season.id ?? season.season_number ?? 0}`;
          if (next[seasonKey] !== undefined) {
            continue;
          }
          next[seasonKey] = false;
          changed = true;
        }
      }
      return changed ? next : current;
    });
  }, [expandedSeriesDetailsById, groupedAnalyzedFilesEnabled, groupedTopLevelRows]);

  useEffect(() => {
    if (!groupedAnalyzedFilesEnabled) {
      return;
    }
    for (const [seriesIdKey, expanded] of Object.entries(expandedGroupedSeriesIds)) {
      if (!expanded) {
        continue;
      }
      const seriesId = Number(seriesIdKey);
      if (!Number.isFinite(seriesId) || expandedSeriesDetailsById[seriesId] || loadingSeriesDetailsById[seriesId]) {
        continue;
      }
      void loadGroupedSeriesDetail(seriesId, fileQueryKey);
    }
  }, [
    expandedGroupedSeriesIds,
    expandedSeriesDetailsById,
    fileQueryKey,
    groupedAnalyzedFilesEnabled,
    loadGroupedSeriesDetail,
    loadingSeriesDetailsById,
  ]);

  const syncComparisonPanels = useEffectEvent((force = false) => {
    const activeIds = new Set(comparisonPanels.map(({ item }) => item.instanceId));
    for (const [instanceId, controller] of comparisonAbortRef.current.entries()) {
      if (!activeIds.has(instanceId)) {
        controller.abort();
        comparisonAbortRef.current.delete(instanceId);
      }
    }

    if (comparisonPanels.length === 0) {
      return;
    }

    for (const { item } of comparisonPanels) {
      const selection = normalizeComparisonSelectionForLibraryType(
        item.comparisonSelection ?? getComparisonSelection("library"),
        activeLibraryType,
        { showMusicQualityScore, hasPlaybackData },
      );
      const queryKey = buildLibraryComparisonQueryKey(libraryId, selection);
      const cachedComparison = !force ? libraryComparisonCache.get(queryKey) ?? null : null;

      setComparisonErrorByPanel((current) => ({ ...current, [item.instanceId]: null }));
      setComparisonByPanel((current) =>
        cachedComparison === null && force
          ? current
          : current[item.instanceId] === cachedComparison
            ? current
            : { ...current, [item.instanceId]: cachedComparison },
      );
      setComparisonLoadingByPanel((current) => ({
        ...current,
        [item.instanceId]: cachedComparison === null,
      }));

      if (cachedComparison) {
        continue;
      }

      const controller = new AbortController();
      comparisonAbortRef.current.get(item.instanceId)?.abort();
      comparisonAbortRef.current.set(item.instanceId, controller);

      api.libraryComparison(libraryId, {
        xField: selection.xField,
        yField: selection.yField,
        renderer: selection.renderer,
        signal: controller.signal,
      })
        .then((payload) => {
          libraryComparisonCache.set(queryKey, payload);
          setComparisonByPanel((current) => ({ ...current, [item.instanceId]: payload }));
          setComparisonErrorByPanel((current) => ({ ...current, [item.instanceId]: null }));
        })
        .catch((reason: Error) => {
          if (reason.name === "AbortError") {
            return;
          }
          setComparisonErrorByPanel((current) => ({ ...current, [item.instanceId]: reason.message }));
        })
        .finally(() => {
          if (comparisonAbortRef.current.get(item.instanceId) === controller) {
            comparisonAbortRef.current.delete(item.instanceId);
            setComparisonLoadingByPanel((current) => ({ ...current, [item.instanceId]: false }));
          }
        });
    }
  });

  useEffect(() => {
    syncComparisonPanels();
  }, [comparisonPanelsKey, libraryId]);

  useEffect(() => {
    const cachedFiles = groupedAnalyzedFilesEnabled
      ? libraryGroupedFileListCache.get(fileQueryKey)
      : libraryFileListCache.get(fileQueryKey);
    const isSameLibrary = previousLibraryIdRef.current === libraryId;
    if (!isSameLibrary) {
      hasLoadedFilesOnceRef.current = false;
    }
    const currentFilesLength = groupedAnalyzedFilesEnabled ? groupedTopLevelRowsRef.current.length : filesRef.current.length;
    const transition = resolveFileLoadTransition({
      hasCachedFiles: Boolean(cachedFiles),
      currentFilesLength,
      isSameLibrary,
      hasLoadedFilesOnce: hasLoadedFilesOnceRef.current,
    });

    setFilesError(null);
    setIsLoadingMore(false);
    if (cachedFiles) {
      hasLoadedFilesOnceRef.current = true;
      if (groupedAnalyzedFilesEnabled) {
        setGroupedTopLevelRows(cachedFiles.items as GroupedMediaTableEntry[]);
      } else {
        setFiles(cachedFiles.items as MediaFileRow[]);
      }
      setFilesTotal(cachedFiles.total);
      setFilesNextCursor(cachedFiles.nextCursor);
      setHasMoreFilePages(cachedFiles.hasMore);
      setIsFilesLoading(false);
      setIsFilesRefreshing(true);
      previousLibraryIdRef.current = libraryId;
      if (groupedAnalyzedFilesEnabled) {
        void loadGroupedFilesPage(0, false, fileQueryKey, { showFullLoader: false, showInlineRefresh: true });
      } else {
        void loadFilesPage(0, false, fileQueryKey, { showFullLoader: false, showInlineRefresh: true });
      }
      return;
    }

    if (transition.clearExisting) {
      setFiles([]);
      setGroupedTopLevelRows([]);
      setExpandedSeriesDetailsById({});
      setLoadingSeriesDetailsById({});
      setSeriesDetailErrorById({});
      setFilesTotal(null);
      setFilesNextCursor(null);
      setHasMoreFilePages(false);
    }
    setIsFilesLoading(transition.showFullLoader);
    setIsFilesRefreshing(transition.showInlineRefresh);

    previousLibraryIdRef.current = libraryId;
    if (groupedAnalyzedFilesEnabled) {
      void loadGroupedFilesPage(0, false, fileQueryKey, {
        showFullLoader: transition.showFullLoader,
        showInlineRefresh: transition.showInlineRefresh,
      });
    } else {
      void loadFilesPage(0, false, fileQueryKey, {
        showFullLoader: transition.showFullLoader,
        showInlineRefresh: transition.showInlineRefresh,
      });
    }
  }, [fileQueryKey, groupedAnalyzedFilesEnabled, libraryId]);

  useEffect(() => {
    if (!dataTableShellRef.current) {
      return;
    }
    dataTableShellRef.current.scrollTop = 0;
  }, [fileQueryKey]);

  useEffect(() => {
    setQualityScoreDetails({});
    setQualityScoreLoading({});
  }, [fileQueryKey]);

  useEffect(() => {
    rowVirtualizer.measure();
  }, [activeColumnSignature, analyzedTableRowMeasurementKey, columnTemplate, rowVirtualizer]);

  useEffect(() => {
    const lastVirtualRow = virtualRows.at(-1);
    if (groupedAnalyzedFilesEnabled || !lastVirtualRow || !hasMoreFiles || isFilesLoading || isLoadingMore) {
      return;
    }
    if (lastVirtualRow.index < analyzedTableRows.length - LOAD_MORE_THRESHOLD_ROWS) {
      return;
    }
    void loadFilesPage(files.length, true, fileQueryKey);
  }, [
    analyzedTableRows.length,
    fileQueryKey,
    files.length,
    groupedAnalyzedFilesEnabled,
    groupedTopLevelRows.length,
    hasMoreFiles,
    isFilesLoading,
    isLoadingMore,
    virtualRows,
  ]);

  useEffect(() => {
    if (!groupedAnalyzedFilesEnabled || !hasMoreFiles || isFilesLoading || isLoadingMore) {
      return;
    }
    const scrollElement = dataTableShellRef.current;
    if (!scrollElement) {
      return;
    }

    const maybeLoadMore = () => {
      const remaining = scrollElement.scrollHeight - scrollElement.scrollTop - scrollElement.clientHeight;
      if (remaining > 640 || isFilesLoading || isLoadingMore || !hasMoreFiles) {
        return;
      }
      void loadGroupedFilesPage(groupedTopLevelRows.length, true, fileQueryKey);
    };

    maybeLoadMore();
    scrollElement.addEventListener("scroll", maybeLoadMore, { passive: true });
    return () => {
      scrollElement.removeEventListener("scroll", maybeLoadMore);
    };
  }, [
    fileQueryKey,
    groupedAnalyzedFilesEnabled,
    groupedTopLevelRows.length,
    hasMoreFiles,
    isFilesLoading,
    isLoadingMore,
    loadGroupedFilesPage,
  ]);

  useEffect(() => {
    if (hadActiveJobRef.current && !activeJob) {
      for (const { item } of comparisonPanels) {
        const selection = normalizeComparisonSelectionForLibraryType(
          item.comparisonSelection ?? getComparisonSelection("library"),
          activeLibraryType,
          { showMusicQualityScore, hasPlaybackData },
        );
        libraryComparisonCache.delete(buildLibraryComparisonQueryKey(libraryId, selection));
      }
      libraryDuplicateGroupsCache.delete(buildDuplicateGroupsCacheKey(libraryId, false));
      libraryDuplicateGroupsCache.delete(buildDuplicateGroupsCacheKey(libraryId, true));
      libraryFileListCache.delete(fileQueryKey);
      libraryGroupedFileListCache.delete(fileQueryKey);
      setQualityScoreDetails({});
      setQualityScoreLoading({});
      void loadLibrarySummary(false);
      void loadLibraryStatistics(false);
      void loadLibraryHistory(false);
      void loadDuplicateGroups(false);
      if (groupedAnalyzedFilesEnabled) {
        void loadGroupedFilesPage(0, false, fileQueryKey);
      } else {
        void loadFilesPage(0, false, fileQueryKey);
      }
      syncComparisonPanels(true);
    }
    hadActiveJobRef.current = Boolean(activeJob);
  }, [
    activeJob,
    activeLibraryType,
    comparisonPanelsKey,
    fileQueryKey,
    groupedAnalyzedFilesEnabled,
    libraryId,
    visibleLibraryStatisticPanelIdsKey,
  ]);

  useEffect(() => {
    return () => {
      summaryAbortRef.current?.abort();
      statisticsAbortRef.current?.abort();
      historyAbortRef.current?.abort();
      for (const controller of comparisonAbortRef.current.values()) {
        controller.abort();
      }
      comparisonAbortRef.current.clear();
      duplicateGroupsAbortRef.current?.abort();
      filesAbortRef.current?.abort();
      filesCountAbortRef.current?.abort();
      for (const controller of seriesDetailAbortRef.current.values()) {
        controller.abort();
      }
      seriesDetailAbortRef.current.clear();
      exportAbortRef.current?.abort();
      inflightRequestGateRef.current.reset();
    };
  }, []);

  function renderExportButton(className: string) {
    return (
      <button
        type="button"
        className={className}
        aria-label={t("libraryDetail.export.aria")}
        disabled={!displayLibrary || isExporting || hasInvalidSearchField}
        onClick={() => void exportCsv()}
      >
        <span>export CSV</span>
      </button>
    );
  }

  function persistStatisticLayout(nextLayout: typeof savedStatisticLayout) {
    const normalized = saveStatisticPanelLayout("library", libraryId, nextLayout, statisticLayoutOptions);
    setSavedStatisticLayout(normalized);
    setDraftStatisticLayout(cloneStatisticPanelLayout(normalized));
    setStatisticLayoutMigrationIssues([]);
  }

  function persistTableViewSettings(nextSettings: LibraryStatisticsSettings) {
    const normalized = saveLibraryStatisticsSettings(nextSettings, tableViewSettingsScope);
    setSavedTableViewSettings(normalized);
    setDraftTableViewSettings(cloneLibraryStatisticsSettings(normalized));
  }

  function updateStatisticLayout(
    transform: (current: typeof activeStatisticLayout) => typeof activeStatisticLayout,
    persistWhenViewing = false,
  ) {
    if (isEditingStatisticLayout) {
      setDraftStatisticLayout((current) => transform(current));
      return;
    }

    const nextLayout = transform(savedStatisticLayout);
    if (persistWhenViewing) {
      persistStatisticLayout(nextLayout);
      return;
    }

    setSavedStatisticLayout(nextLayout);
    setDraftStatisticLayout(cloneStatisticPanelLayout(nextLayout));
  }

  function handleStatisticPanelDrop(targetInstanceId: string) {
    if (!draggedStatisticPanelId) {
      return;
    }

    updateStatisticLayout((current) =>
      moveStatisticPanelLayoutItem(current, draggedStatisticPanelId, targetInstanceId),
    );
    setDraggedStatisticPanelId(null);
    setDropTargetStatisticPanelId(null);
  }

  function updateComparisonSelection(instanceId: string, nextSelection: ComparisonSelection) {
    const normalized = saveComparisonSelection(
      "library",
      normalizeComparisonSelectionForLibraryType(
        {
          ...nextSelection,
          renderer: sanitizeComparisonRenderer(nextSelection.xField, nextSelection.yField, nextSelection.renderer),
        },
        activeLibraryType,
        { showMusicQualityScore, hasPlaybackData },
      ),
    );
    updateStatisticLayout(
      (current) =>
        updateStatisticPanelLayoutComparisonSelection("library", current, instanceId, normalized),
      true,
    );
  }

  function renderStatisticPanelResizeControls(panel: VisibleLibraryLayoutPanel) {
    const { item } = panel;
    const sizeConfig = getStatisticPanelSizeConfigForItem("library", item.statisticId, statisticLayoutOptions);
    return (
      <>
        <div className="statistic-layout-size-controls statistic-layout-size-controls-top-left">
          <button
            type="button"
            className="statistic-layout-size-button"
            aria-label={t("panelLayout.remove")}
            title={t("panelLayout.remove")}
            onClick={() =>
              updateStatisticLayout((current) => removeStatisticPanelLayoutItem(current, item.instanceId))
            }
          >
            <Trash2 className="nav-icon" aria-hidden="true" />
          </button>
        </div>
        <div className="statistic-layout-size-controls statistic-layout-size-controls-right">
          {sizeConfig.allowWidthResize && item.width < sizeConfig.maxWidth ? (
            <button
              type="button"
              className="statistic-layout-size-button"
              aria-label={t("panelLayout.expandWidth")}
              title={t("panelLayout.expandWidth")}
              onClick={() =>
                updateStatisticLayout((current) =>
                  resizeStatisticPanelLayoutItem("library", current, item.instanceId, { width: item.width + 1 }),
                )
              }
            >
              <PanelRightClose className="nav-icon" aria-hidden="true" />
            </button>
          ) : null}
          {sizeConfig.allowWidthResize && item.width > sizeConfig.minWidth ? (
            <button
              type="button"
              className="statistic-layout-size-button"
              aria-label={t("panelLayout.shrinkWidth")}
              title={t("panelLayout.shrinkWidth")}
              onClick={() =>
                updateStatisticLayout((current) =>
                  resizeStatisticPanelLayoutItem("library", current, item.instanceId, { width: item.width - 1 }),
                )
              }
            >
              <PanelLeftClose className="nav-icon" aria-hidden="true" />
            </button>
          ) : null}
        </div>
        <div className="statistic-layout-size-controls statistic-layout-size-controls-bottom">
          {sizeConfig.allowHeightResize && item.height < sizeConfig.maxHeight ? (
            <button
              type="button"
              className="statistic-layout-size-button"
              aria-label={t("panelLayout.expandHeight")}
              title={t("panelLayout.expandHeight")}
              onClick={() =>
                updateStatisticLayout((current) =>
                  resizeStatisticPanelLayoutItem(
                    "library",
                    current,
                    item.instanceId,
                    { height: item.height + 1 },
                    statisticLayoutOptions,
                  ),
                )
              }
            >
              <PanelBottomClose className="nav-icon" aria-hidden="true" />
            </button>
          ) : null}
          {sizeConfig.allowHeightResize && item.height > sizeConfig.minHeight ? (
            <button
              type="button"
              className="statistic-layout-size-button"
              aria-label={t("panelLayout.shrinkHeight")}
              title={t("panelLayout.shrinkHeight")}
              onClick={() =>
                updateStatisticLayout((current) =>
                  resizeStatisticPanelLayoutItem(
                    "library",
                    current,
                    item.instanceId,
                    { height: item.height - 1 },
                    statisticLayoutOptions,
                  ),
                )
              }
            >
              <PanelTopClose className="nav-icon" aria-hidden="true" />
            </button>
          ) : null}
        </div>
      </>
    );
  }

  const libraryMetricItems = [
    {
      id: "files",
      label: t("libraryDetail.files"),
      description: t("libraryDetail.filesMetricTooltip"),
      value: String(displayLibrary?.file_count ?? filesTotal ?? 0),
      Icon: Files,
    },
    {
      id: "storage",
      label: t("libraryDetail.storage"),
      description: t("libraryDetail.storageMetricTooltip"),
      detail: displayLibrary?.path
        ? t("libraryDetail.libraryPathMetricTooltip", { path: displayLibrary.path })
        : undefined,
      value: formatBytes(displayLibrary?.total_size_bytes ?? 0),
      Icon: HardDrive,
    },
    {
      id: "duration",
      label: t("libraryDetail.duration"),
      description: t("libraryDetail.durationMetricTooltip"),
      value: formatDuration(displayLibrary?.total_duration_seconds ?? 0),
      Icon: Clock3,
    },
    {
      id: "last-scan",
      label: t("libraryDetail.lastScan"),
      description: t("libraryDetail.lastScanMetricTooltip"),
      value: formatDate(displayLibrary?.last_scan_at ?? null),
      Icon: History,
    },
  ];

  return (
    <>
      <section className="panel stack statistic-layout-header-panel">
        <div className="panel-title-row panel-title-row-with-actions">
          <div className="panel-title-row library-statistic-title-row">
            <h2>{displayLibrary?.name ?? t("libraryDetail.loading")}</h2>
            {linkedJellyfinLibrary ? (
              <TooltipTrigger
                ariaLabel={t("jellyfin.linkedLibraryTooltipAria", { name: linkedJellyfinLibrary.name })}
                className="library-jellyfin-icon-trigger"
                content={(
                  <span className="library-jellyfin-icon-tooltip">
                    <strong>{t("jellyfin.linkedLibraryTooltip", { name: linkedJellyfinLibrary.name })}</strong>
                    <span>
                      {linkedJellyfinLibrary.last_synced_at
                        ? t("jellyfin.lastSyncValue", { date: formatDate(linkedJellyfinLibrary.last_synced_at) })
                        : t("jellyfin.notSynced")}
                    </span>
                  </span>
                )}
              >
                <JellyfinIcon aria-hidden="true" />
              </TooltipTrigger>
            ) : null}
            <SummaryMetrics className="library-statistic-metrics" items={libraryMetricItems} />
            <StatisticPanelLayoutControls
              availableDefinitions={availableStatisticPanelDefinitions}
              isEditing={isEditingStatisticLayout}
              onStartEditing={() => {
                setDraftStatisticLayout(cloneStatisticPanelLayout(savedStatisticLayout));
                setIsEditingStatisticLayout(true);
              }}
              onCancelEditing={() => {
                setDraftStatisticLayout(cloneStatisticPanelLayout(savedStatisticLayout));
                setDraggedStatisticPanelId(null);
                setDropTargetStatisticPanelId(null);
                setIsEditingStatisticLayout(false);
              }}
              onRestoreDefault={() => {
                setDraftStatisticLayout(buildDefaultStatisticPanelLayout("library", statisticLayoutOptions));
                setDraggedStatisticPanelId(null);
                setDropTargetStatisticPanelId(null);
              }}
              onSaveEditing={() => {
                persistStatisticLayout(draftStatisticLayout);
                setDraggedStatisticPanelId(null);
                setDropTargetStatisticPanelId(null);
                setIsEditingStatisticLayout(false);
              }}
              onAddPanel={(statisticId) =>
                updateStatisticLayout((current) =>
                  addStatisticPanelLayoutItem("library", current, statisticId, statisticLayoutOptions)
                )
              }
            />
            {canQuickScan ? <button
              type="button"
              className="icon-button icon-button-borderless icon-button-animated statistic-layout-action-button library-quickscan-button"
              aria-label={activeJob ? t("libraryDetail.scanInProgress") : t("libraryDetail.quickScan")}
              title={activeJob ? t("libraryDetail.scanInProgress") : t("libraryDetail.quickScan")}
              disabled={!canStartQuickScan}
              onMouseEnter={() => quickScanIconRef.current?.startAnimation()}
              onMouseLeave={() => quickScanIconRef.current?.stopAnimation()}
              onFocus={() => quickScanIconRef.current?.startAnimation()}
              onBlur={() => quickScanIconRef.current?.stopAnimation()}
              onClick={() => void startQuickScan()}
            >
              <AnimatedSearchIcon
                ref={quickScanIconRef}
                className="statistic-layout-action-icon"
                size={18}
                aria-hidden="true"
              />
            </button> : null}
          </div>
        </div>
        {summaryError && !displayLibrary ? <div className="notice">{summaryError}</div> : null}
        <StatisticPanelLayoutMigrationNotice scope="library" issues={statisticLayoutMigrationIssues} />
        {isSummaryLoading && !displayLibrary ? (
          <div className="panel-loader">
            <LoaderPinwheelIcon className="panel-loader-icon" size={30} />
            <span>{t("libraryDetail.loading")}</span>
          </div>
        ) : null}
      </section>

      <div className={`media-grid statistic-layout-grid${isEditingStatisticLayout ? " is-editing" : ""}`}>
        {(() => {
          let collapsedPanelsBefore = 0;

          return visibleLayoutPanels.map((panel) => {
            const offsetCount = collapsedPanelsBefore;
            const duplicatePanelCanExpand =
              panel.definition.kind === "duplicates"
                ? Boolean(
                    !duplicateDetectionDisabled &&
                      (duplicateGroups ||
                        duplicateGroupsError ||
                        (isDuplicateGroupsLoading && !resolvedDuplicateGroups) ||
                        hasAnyDuplicateGroupsAvailable ||
                        duplicateSearchTokens.length > 0 ||
                        duplicateViewMode !== "all"),
                  )
                : true;
            const isDuplicatePanelCollapsed =
              panel.definition.kind === "duplicates" && (!duplicatePanelCanExpand || isDuplicatesPanelCollapsed);
            const isCollapsedLargePanel =
              (panel.definition.kind === "history" && isHistoryPanelCollapsed) ||
              isDuplicatePanelCollapsed;
            const isAnalyzedFilesEmptyState =
              panel.definition.kind === "analyzed_files" &&
              !isEditingTableView &&
              !isFilesLoading &&
              !filesError &&
              visibleSourceLength === 0;
            if (isCollapsedLargePanel) {
              collapsedPanelsBefore += 1;
            }

            const shellClassName = [
              "statistic-layout-panel-shell",
              `span-x-${panel.item.width}`,
              `span-y-${panel.item.height}`,
              panel.definition.kind === "history" ? "library-layout-panel-history" : "",
              panel.definition.kind === "duplicates" ? "library-layout-panel-duplicates" : "",
              panel.definition.kind === "analyzed_files" ? "library-layout-panel-analyzed-files" : "",
              panel.definition.kind === "history" && isHistoryPanelCollapsed ? "is-collapsed-panel" : "",
              isDuplicatePanelCollapsed ? "is-collapsed-panel" : "",
              isAnalyzedFilesEmptyState ? "is-empty-analyzed-files" : "",
              draggedStatisticPanelId === panel.item.instanceId ? "is-dragging" : "",
              dropTargetStatisticPanelId === panel.item.instanceId ? "is-drop-target" : "",
            ]
              .filter(Boolean)
              .join(" ");

            let content: ReactNode;
            if (panel.definition.kind === "statistic" && panel.definition.statisticDefinition.panelKind === "comparison") {
              const selection = normalizeComparisonSelectionForLibraryType(
                panel.item.comparisonSelection ?? getComparisonSelection("library"),
                activeLibraryType,
                { showMusicQualityScore, hasPlaybackData },
              );
              content = (
                <ComparisonChartPanel
                  comparison={comparisonByPanel[panel.item.instanceId] ?? null}
                  selection={selection}
                  availableFields={availableComparisonFields}
                  resizeToken={`${panel.item.width}:${panel.item.height}`}
                  loading={
                    !comparisonByPanel[panel.item.instanceId] &&
                    (Boolean(comparisonLoadingByPanel[panel.item.instanceId]) ||
                      !comparisonErrorByPanel[panel.item.instanceId])
                  }
                  refreshing={
                    Boolean(comparisonByPanel[panel.item.instanceId]) &&
                    Boolean(comparisonLoadingByPanel[panel.item.instanceId])
                  }
                  refreshError={
                    comparisonByPanel[panel.item.instanceId]
                      ? comparisonErrorByPanel[panel.item.instanceId] ?? null
                      : null
                  }
                  error={
                    !comparisonByPanel[panel.item.instanceId]
                      ? comparisonErrorByPanel[panel.item.instanceId] ?? null
                      : null
                  }
                  onChangeXField={(xField) =>
                    updateComparisonSelection(panel.item.instanceId, { ...selection, xField })
                  }
                  onChangeYField={(yField) =>
                    updateComparisonSelection(panel.item.instanceId, { ...selection, yField })
                  }
                  onSwapAxes={() =>
                    updateComparisonSelection(panel.item.instanceId, {
                      ...selection,
                      xField: selection.yField,
                      yField: selection.xField,
                    })
                  }
                  onChangeRenderer={(renderer) =>
                    updateComparisonSelection(panel.item.instanceId, { ...selection, renderer })
                  }
                  onOpenFile={(fileId) => navigate(`/files/${fileId}`)}
                  onSelectFilters={(filters) =>
                    applyMetadataFilters(filters as Partial<Record<LibraryFileMetadataSearchField, string>>)
                  }
                  inDepthDolbyVisionProfiles={inDepthDolbyVisionProfiles}
                />
              );
            } else if (
              panel.definition.kind === "statistic" &&
              panel.definition.statisticDefinition.panelKind === "numeric-chart" &&
              panel.definition.statisticDefinition.numericMetricId
            ) {
              const statisticDefinition = panel.definition.statisticDefinition;
              const metricId = statisticDefinition.numericMetricId;
              if (!metricId) {
                content = null;
              } else {
              const distribution = getLibraryStatisticNumericDistribution(libraryStatistics, statisticDefinition);
              content = (
                <DistributionChartPanel
                  title={t(statisticDefinition.panelTitleKey ?? statisticDefinition.nameKey)}
                  distribution={distribution}
                  metricId={metricId}
                  resizeToken={`${panel.item.width}:${panel.item.height}`}
                  loading={isStatisticsLoading && !libraryStatistics && !statisticsError}
                  refreshing={isStatisticsRefreshing && Boolean(libraryStatistics)}
                  refreshError={libraryStatistics ? statisticsError : null}
                  error={!libraryStatistics ? statisticsError : null}
                  interactive={!statisticsError && !libraryStatistics ? false : true}
                  onSelectBin={
                    statisticsError || !libraryStatistics
                      ? undefined
                      : (bin) =>
                          applyStatisticFilter(
                            statisticDefinition.id,
                            buildNumericDistributionFilterExpression(metricId, bin),
                          )
                  }
                />
              );
              }
            } else if (panel.definition.kind === "statistic") {
              const statisticDefinition = panel.definition.statisticDefinition;
              const panelTitle =
                (activeLibraryType === "music" || activeLibraryType === "audiobooks") && statisticDefinition.id === "audio_codecs"
                  ? t("libraryDetail.formatsAndCodecs")
                  : t(statisticDefinition.panelTitleKey ?? statisticDefinition.nameKey);
              const items =
                statisticDefinition.id === "hdr_type"
                  ? collapseHdrDistribution(getLibraryStatisticPanelItems(libraryStatistics, statisticDefinition) ?? [], {
                      inDepthDolbyVisionProfiles,
                    })
                  : (getLibraryStatisticPanelItems(libraryStatistics, statisticDefinition) ?? []);
              const formattedItems: DistributionListEntry[] = items.map((item) => {
                const rawLabel = item.label;
                const filterValue = item.filter_value ?? rawLabel;
                const label = statisticDefinition.id === "hdr_type"
                  ? formatHdrType(rawLabel, { inDepthDolbyVisionProfiles }) ?? rawLabel
                  : statisticDefinition.panelFormatKind
                  ? formatCodecLabel(rawLabel, statisticDefinition.panelFormatKind)
                  : rawLabel;
                const isFilterable =
                  statisticDefinition.id !== "video_bit_depth" &&
                  statisticDefinition.id !== "user_plays";
                const isApplied = hasSearchValueTokens(fieldValues[statisticDefinition.id], filterValue);
                return {
                  key: `${statisticDefinition.id}:${rawLabel}`,
                  label,
                  value: item.value,
                  disabled: isFilterable && isApplied,
                  ariaLabel: isFilterable && isApplied
                    ? t("libraryDetail.statistics.filterAlreadyApplied", {
                        field: t(statisticDefinition.nameKey),
                        value: label,
                      })
                    : t("libraryDetail.statistics.filterByValue", {
                        field: t(statisticDefinition.nameKey),
                        value: label,
                      }),
                  onClick:
                    !isFilterable || statisticsError || !libraryStatistics
                      ? undefined
                      : () => applyStatisticFilter(statisticDefinition.id, filterValue),
                };
              });
              content = (
                <AsyncPanel
                  title={panelTitle}
                  loading={isStatisticsLoading && !libraryStatistics && !statisticsError}
                  refreshing={isStatisticsRefreshing && Boolean(libraryStatistics)}
                  refreshError={libraryStatistics ? statisticsError : null}
                  error={!libraryStatistics ? statisticsError : null}
                  bodyClassName="async-panel-body-scroll"
                >
                  <DistributionList items={formattedItems} maxVisibleRows={5} scrollable />
                </AsyncPanel>
              );
            } else if (panel.definition.kind === "history") {
              content = (
                <LibraryHistoryPanel
                  history={libraryHistory}
                  loading={
                    !historyError &&
                    ((isHistoryLoading && !libraryHistory) ||
                      (isHistoryRefreshing && (libraryHistory?.points.length ?? 0) === 0))
                  }
                  refreshing={isHistoryRefreshing && Boolean(libraryHistory?.points.length)}
                  refreshError={libraryHistory ? historyError : null}
                  error={!libraryHistory ? historyError : null}
                  selectedMetric={selectedHistoryMetric}
                  onChangeMetric={setSelectedHistoryMetric}
                  collapsed={isHistoryPanelCollapsed}
                  onToggleCollapsed={() => setIsHistoryPanelCollapsed((current) => !current)}
                  currentResolutionCategoryIds={appSettings.resolution_categories?.map((category) => category.id) ?? []}
                  onRangeChange={setHistoryRange}
                  rangeStorageKey={HISTORY_RANGE_STORAGE_KEY}
                  bodyId={`library-history-panel-body-${panel.item.instanceId}`}
                  inDepthDolbyVisionProfiles={inDepthDolbyVisionProfiles}
                />
              );
            } else if (panel.definition.kind === "duplicates") {
              const duplicatePanelShownGroupCount = resolvedDuplicateGroups
                ? duplicateViewMode === "all"
                  ? resolvedDuplicateGroups.total_groups
                  : duplicateViewMode === "hidden"
                    ? resolvedDuplicateGroups.suppressed_group_count
                    : duplicateViewFilteredGroups.length
                : 0;
              const duplicatePanelCollapsed = isDuplicatePanelCollapsed;
              const showDuplicateViewToggle =
                isDuplicateGroupsLoading || hasAnyDuplicateGroupsAvailable || duplicateViewMode !== "all";
              content = (
                <AsyncPanel
                  title={t("libraryDetail.duplicates.title")}
                  titleTooltip={
                    duplicateDetectionDisabled
                      ? t("libraryDetail.duplicates.disabledTooltip")
                      : undefined
                  }
                  titleTooltipAriaLabel={
                    duplicateDetectionDisabled
                      ? t("libraryDetail.duplicates.title")
                      : undefined
                  }
                  loading={isDuplicateGroupsLoading && !duplicateGroups && !duplicateGroupsError}
                  error={duplicateGroupsError}
                  bodyClassName="async-panel-body-scroll"
                  collapseActions={
                    <div className="duplicate-panel-title-actions">
                      {duplicateGroups && duplicatePanelShownGroupCount > 0 ? (
                        <span className="badge">{duplicatePanelShownGroupCount}</span>
                      ) : null}
                      {showDuplicateViewToggle ? (
                        <div
                          className="distribution-chart-mode-toggle duplicate-panel-view-toggle"
                          role="group"
                          aria-label={t("libraryDetail.duplicates.view.label")}
                          >
                            <SlidingTogglePill
                              activeKey={duplicateViewMode}
                              className="nav-active-pill distribution-chart-mode-pill"
                            />
                          {duplicateViewOptions.map(({ key, label, icon: Icon }) => {
                            const unavailableTooltip = duplicateViewUnavailableTooltip(key);
                            const className = `distribution-chart-mode-button duplicate-panel-view-button${
                              duplicateViewMode === key ? " active" : ""
                            }`;
                            const handleViewChange = () => {
                              setDuplicateViewMode(key);
                              setIsDuplicatesPanelCollapsed(false);
                            };
                            if (unavailableTooltip) {
                              return (
                                <TooltipTrigger
                                  key={key}
                                  ariaLabel={label}
                                  ariaPressed={duplicateViewMode === key}
                                  className={className}
                                  content={unavailableTooltip}
                                  dataToggleKey={key}
                                  title={label}
                                  pinOnClick={false}
                                  onClick={handleViewChange}
                                >
                                  <span className="distribution-chart-mode-button-content">
                                    <Icon aria-hidden="true" className="distribution-chart-mode-icon" />
                                  </span>
                                </TooltipTrigger>
                              );
                            }
                            return (
                              <button
                                key={key}
                                type="button"
                                data-toggle-key={key}
                                className={className}
                                aria-label={label}
                                title={label}
                                aria-pressed={duplicateViewMode === key}
                                onClick={handleViewChange}
                              >
                                <span className="distribution-chart-mode-button-content">
                                  <Icon aria-hidden="true" className="distribution-chart-mode-icon" />
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      ) : null}
                      {duplicatePanelCanExpand && !duplicatePanelCollapsed ? (
                        <div className="data-table-search-layout duplicate-search-layout">
                          <div className="metadata-search-control duplicate-search-control">
                            <span className="metadata-search-icon-button" aria-hidden="true">
                              <Search size={18} />
                            </span>
                            <input
                              type="search"
                              value={duplicateSearch}
                              placeholder={t("libraryDetail.duplicates.searchPlaceholder")}
                              aria-label={t("libraryDetail.duplicates.searchLabel")}
                              autoComplete="off"
                              className={duplicateSearch ? "has-trailing-action" : undefined}
                              onChange={(event) => setDuplicateSearch(event.target.value)}
                            />
                            {duplicateSearch ? (
                              <button
                                type="button"
                                className="metadata-search-remove"
                                aria-label={t("libraryDetail.duplicates.clearSearch")}
                                onClick={() => setDuplicateSearch("")}
                              >
                                <X size={18} aria-hidden="true" />
                              </button>
                            ) : null}
                          </div>
                        </div>
                      ) : null}
                    </div>
                  }
                  collapseButtonClassName="async-panel-toggle-icon-button-flat"
                  collapseState={{
                    collapsed: duplicatePanelCollapsed,
                    disabled: !duplicatePanelCanExpand,
                    onToggle: () => {
                      if (duplicatePanelCanExpand) {
                        setIsDuplicatesPanelCollapsed((current) => !current);
                      }
                    },
                    bodyId: "library-duplicates-panel-body",
                  }}
                >
                  {duplicateGroups && filteredDuplicateGroups.length > 0 ? (
                    <div className="duplicate-group-list">
                      {filteredDuplicateGroups.map((group) => (
                        <div
                          key={`${group.mode}:${group.signature}`}
                          className={`media-card duplicate-group-card${group.suppressed ? " is-suppressed" : ""}`}
                        >
                          <div className="duplicate-group-summary">
                            <div className="duplicate-group-summary-main">
                              <div className="meta-tags">
                                <TooltipTrigger
                                  content={group.signature}
                                  ariaLabel={t("libraryDetail.duplicates.detectedValueTooltipAria", {
                                    mode: t(`libraries.duplicateDetectionModes.${group.mode}`),
                                  })}
                                  className="duplicate-group-badge-tooltip-trigger"
                                  maxWidth={480}
                                >
                                  <span className="badge">{t(`libraries.duplicateDetectionModes.${group.mode}`)}</span>
                                </TooltipTrigger>
                                <span className="badge">{t("libraryDetail.duplicates.fileCount", { count: group.file_count })}</span>
                                <span className="badge">{formatBytes(group.total_size_bytes)}</span>
                                {group.suppressed ? (
                                  <span className="badge">{t("libraryDetail.duplicates.suppressedBadge")}</span>
                                ) : null}
                              </div>
                            </div>
                            <TooltipTrigger
                              content={
                                group.items.length >= 2
                                  ? t("libraryDetail.duplicates.compareFiles")
                                  : t("libraryDetail.duplicates.compareFilesUnavailable")
                              }
                              ariaLabel={
                                group.items.length >= 2
                                  ? t("libraryDetail.duplicates.compareFiles")
                                  : t("libraryDetail.duplicates.compareFilesUnavailable")
                              }
                              className="secondary icon-only-button duplicate-group-action duplicate-group-compare-action"
                              disabled={group.items.length < 2}
                              maxWidth={240}
                              pinOnClick={false}
                              onClick={() => {
                                if (group.items.length >= 2) {
                                  navigate(`/files/compare?left=${group.items[0].id}&right=${group.items[1].id}`);
                                }
                              }}
                            >
                              <GitCompareArrowsIcon size={17} aria-hidden="true" className="duplicate-group-action-icon" />
                            </TooltipTrigger>
                            {canEditDuplicates && (group.mode === "filename" || group.mode === "filehash") ? (
                              <TooltipTrigger
                                content={
                                  group.suppressed
                                    ? t("libraryDetail.duplicates.restoreDuplicate")
                                    : t("libraryDetail.duplicates.markNotDuplicate")
                                }
                                ariaLabel={
                                  group.suppressed
                                    ? t("libraryDetail.duplicates.restoreDuplicate")
                                    : t("libraryDetail.duplicates.markNotDuplicate")
                                }
                                className="secondary icon-only-button duplicate-group-action duplicate-group-action-tooltip-trigger"
                                disabled={
                                  duplicateSuppressionPendingKey ===
                                  buildDuplicateGroupKey(group.mode as "filename" | "filehash", group.signature)
                                }
                                maxWidth={220}
                                pinOnClick={false}
                                onClick={() => {
                                  void toggleDuplicateSuppression(
                                    group.mode as "filename" | "filehash",
                                    group.signature,
                                    group.suppressed,
                                  );
                                }}
                              >
                                {group.suppressed ? (
                                  <EyeIcon size={17} aria-hidden="true" className="duplicate-group-action-icon" />
                                ) : (
                                  <EyeOffIcon size={17} aria-hidden="true" className="duplicate-group-action-icon" />
                                )}
                              </TooltipTrigger>
                            ) : null}
                          </div>
                          <div className="scan-log-path-list duplicate-group-items-scroll">
                            {group.items.map((item) => (
                              <div key={item.id} className="duplicate-group-item-card">
                                <TooltipTrigger
                                  content={item.display_path ?? item.relative_path}
                                  ariaLabel={item.display_path ?? item.relative_path}
                                  className="duplicate-group-item-name-tooltip-trigger"
                                  maxWidth={720}
                                  pinOnClick={false}
                                >
                                  <span className="duplicate-group-item-name">{item.filename}</span>
                                </TooltipTrigger>
                                <span className="duplicate-group-item-size">{formatBytes(item.size_bytes)}</span>
                                <button
                                  type="button"
                                  className="secondary icon-only-button duplicate-group-open-button"
                                  aria-label={t("libraryDetail.duplicates.openFileDetailAria", {
                                    filename: item.filename,
                                  })}
                                  title={t("libraryDetail.duplicates.openFileDetailAria", {
                                    filename: item.filename,
                                  })}
                                  onClick={() => navigate(`/files/${item.id}`)}
                                >
                                  <FolderInputIcon className="duplicate-group-open-icon" size={18} aria-hidden="true" />
                                </button>
                              </div>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <DuplicatePanelEmptyState
                      message={
                        duplicateSearchTokens.length > 0
                          ? t("libraryDetail.duplicates.emptySearch")
                          : duplicateViewMode !== "all"
                            ? t("libraryDetail.duplicates.emptyView")
                          : t("libraryDetail.duplicates.empty")
                      }
                    />
                  )}
                </AsyncPanel>
              );
            } else {
              content = (
                <AsyncPanel
                  title={t("libraryDetail.analyzedFiles")}
                  error={filesError}
                  bodyClassName="async-panel-body-scroll"
                  titleAddon={
                    <div className="analyzed-files-title-addon">
                      {!isEditingTableView && linkedJellyfinLibrary ? (
                        <div
                          className="distribution-chart-mode-toggle analyzed-file-name-source-toggle"
                          role="group"
                          aria-label={t("libraryDetail.fileNameSource.label")}
                        >
                          <SlidingTogglePill
                            activeKey={analyzedFileNameSource}
                            className="nav-active-pill distribution-chart-mode-pill"
                          />
                          <button
                            type="button"
                            data-toggle-key="file"
                            className={`distribution-chart-mode-button analyzed-file-name-source-button${
                              analyzedFileNameSource === "file" ? " active" : ""
                            }`}
                            aria-label={t("libraryDetail.fileNameSource.file")}
                            title={t("libraryDetail.fileNameSource.file")}
                            aria-pressed={analyzedFileNameSource === "file"}
                            onClick={() => setAnalyzedFileNameSource("file")}
                          >
                            <span className="distribution-chart-mode-button-content">
                              <FileText aria-hidden="true" className="distribution-chart-mode-icon" />
                            </span>
                          </button>
                          <button
                            type="button"
                            data-toggle-key="jellyfin"
                            className={`distribution-chart-mode-button analyzed-file-name-source-button${
                              analyzedFileNameSource === "jellyfin" ? " active" : ""
                            }`}
                            aria-label={t("libraryDetail.fileNameSource.jellyfin")}
                            title={t("libraryDetail.fileNameSource.jellyfin")}
                            aria-pressed={analyzedFileNameSource === "jellyfin"}
                            onClick={() => setAnalyzedFileNameSource("jellyfin")}
                          >
                            <span className="distribution-chart-mode-button-content">
                              <JellyfinIcon aria-hidden="true" className="distribution-chart-mode-icon" />
                            </span>
                          </button>
                        </div>
                      ) : null}
                      <StatisticPanelLayoutControls
                        availableDefinitions={[]}
                        isEditing={isEditingTableView}
                        showAddButton={false}
                        saveButtonFirst
                        editButtonLabel={t("libraryDetail.tableView.edit")}
                        editButtonTitle={t("libraryDetail.tableView.edit")}
                        editButtonIcon={<SettingsIcon className="statistic-layout-action-icon" size={18} />}
                        onStartEditing={() => {
                          setDraftTableViewSettings(cloneLibraryStatisticsSettings(savedTableViewSettings));
                          setIsEditingTableView(true);
                        }}
                        onCancelEditing={() => {
                          setDraftTableViewSettings(cloneLibraryStatisticsSettings(savedTableViewSettings));
                          setIsEditingTableView(false);
                        }}
                        onRestoreDefault={() => {
                          setDraftTableViewSettings(buildDefaultLibraryStatisticsSettings());
                        }}
                        onSaveEditing={() => {
                          persistTableViewSettings(draftTableViewSettings);
                          setIsEditingTableView(false);
                        }}
                        onAddPanel={() => undefined}
                      />
                      <span className="analyzed-files-count" aria-label={t("libraryDetail.indexedEntries", { count: filesTotalAriaCount })}>
                        {filesTotalLabel}
                      </span>
                      {!isEditingTableView && showAnalyzedFilesCsvExport
                        ? renderExportButton("analyzed-files-export-button analyzed-files-export-button-desktop")
                        : null}
                    </div>
                  }
                  subtitleAddon={
                    !isEditingTableView && showAnalyzedFilesCsvExport
                      ? renderExportButton("analyzed-files-export-button analyzed-files-export-button-mobile")
                      : null
                  }
                  headerAddon={
                    !isEditingTableView ? (
                      <div ref={attachSearchToolsHeader} className="data-table-search-layout">
                        <div className="metadata-search-control metadata-search-control-base search-filter-picker">
                          <button
                            type="button"
                            className={`search-filter-picker-button${pickerOpen ? " is-open" : ""}`}
                            aria-expanded={pickerOpen}
                            aria-controls="library-search-picker"
                            aria-label={t("libraryDetail.searchFields.addMetadataAria")}
                            onClick={() => setPickerOpen((current) => !current)}
                          >
                            <Plus size={18} aria-hidden="true" />
                          </button>
                          {pickerOpen ? (
                            <div
                              id="library-search-picker"
                              className="search-filter-picker-popover search-filter-picker-popover-scroll"
                              role="menu"
                            >
                              {orderedMetadataFieldDefinitions.map((definition) => {
                                const field = definition.id;
                                const config = getLibraryFileSearchConfig(field);
                                const Icon = config.icon;
                                const isSelected = selectedMetadataFields.includes(field);
                                return (
                                  <button
                                    key={field}
                                    type="button"
                                    role="menuitemcheckbox"
                                    aria-checked={isSelected}
                                    className={`search-filter-picker-item${isSelected ? " is-selected" : ""}`}
                                    onClick={() => {
                                      toggleMetadataField(field);
                                      setPickerOpen(false);
                                    }}
                                  >
                                    <Icon size={16} aria-hidden="true" />
                                    <span>{t(config.labelKey)}</span>
                                  </button>
                                );
                              })}
                            </div>
                          ) : null}
                          <label className="sr-only" htmlFor="library-file-search">
                            {t("libraryDetail.searchLabel")}
                          </label>
                          <TooltipTrigger
                            ariaLabel={t("libraryDetail.searchLabel")}
                            content={t(baseSearchConfig.labelKey)}
                            className="metadata-search-icon-button metadata-search-icon-button-middle"
                          >
                            <BaseSearchIcon size={16} aria-hidden="true" />
                          </TooltipTrigger>
                          <CaretStableSearchInput
                            id="library-file-search"
                            value={baseSearch}
                            onValueChange={setBaseSearch}
                            onKeyDown={applySearchImmediately}
                            placeholder={t("libraryDetail.searchFields.file.placeholder")}
                            autoComplete="off"
                          />
                        </div>
                      </div>
                    ) : null
                  }
                >
                  <div className={`analyzed-files-panel-content${isAnalyzedFilesEmptyState ? " is-empty" : ""}`}>
                    {isEditingTableView ? (
                      <TableViewSettingsEditor
                        settings={draftTableViewSettings}
                        libraryType={activeLibraryType}
                        showMusicQualityScore={showMusicQualityScore}
                        hasVideoMetadata={hasVideoMetadata}
                        hasPlaybackProvider={hasPlaybackData}
                        onChange={(nextSettings) => setDraftTableViewSettings(cloneLibraryStatisticsSettings(nextSettings))}
                      />
                    ) : (
                      <>
                        <div className="data-table-tools data-table-tools-search">
                          {isExporting ? <div className="media-meta">{t("libraryDetail.export.exporting")}</div> : null}
                          {orderedSelectedMetadataFields.length > 0 ? (
                            <div
                              ref={searchToolsBodyRef}
                              className="metadata-search-fields"
                              aria-label={t("libraryDetail.searchFields.activeMetadata")}
                            >
                              {orderedSelectedMetadataFields.map((field) => {
                                const config = getLibraryFileSearchConfig(field);
                                const Icon = config.icon;
                                const errorKey = searchFieldErrors[field];
                                return (
                                  <div key={field} className={`metadata-search-row${errorKey ? " is-invalid" : ""}`}>
                                    <div className="metadata-search-control">
                                      <TooltipTrigger
                                        ariaLabel={t("libraryDetail.searchFields.tooltipAria")}
                                        content={
                                          config.tooltipKey
                                            ? `${t(config.labelKey)}\n\n${t(config.tooltipKey)}`
                                            : t(config.labelKey)
                                        }
                                        preserveLineBreaks={Boolean(config.tooltipKey)}
                                        className="metadata-search-icon-button"
                                      >
                                        <Icon size={16} />
                                      </TooltipTrigger>
                                      <CaretStableSearchInput
                                        id={`library-metadata-search-${field}`}
                                        value={fieldValues[field] ?? ""}
                                        onValueChange={(nextValue) => updateMetadataFieldValue(field, nextValue)}
                                        onKeyDown={applySearchImmediately}
                                        placeholder={t(config.placeholderKey)}
                                        autoComplete="off"
                                      />
                                      <button
                                        type="button"
                                        className="metadata-search-remove"
                                        aria-label={t("libraryDetail.searchFields.removeAria", { field: t(config.labelKey) })}
                                        onClick={() => removeMetadataField(field)}
                                      >
                                        <Trash2 size={15} aria-hidden="true" />
                                      </button>
                                    </div>
                                    {errorKey ? <p className="metadata-search-error">{t(errorKey)}</p> : null}
                                  </div>
                                );
                              })}
                            </div>
                          ) : null}
                        </div>
                        {isFilesLoading && visibleSourceLength === 0 ? (
                          <div className="panel-loader">
                            <LoaderPinwheelIcon className="panel-loader-icon" size={30} />
                            <span>{t("libraryDetail.loadingFiles")}</span>
                          </div>
                        ) : visibleSourceLength === 0 ? (
                          <div className="analyzed-files-empty-state">{t("libraryDetail.noAnalyzedFiles")}</div>
                        ) : (
                          <div ref={dataTableShellRef} className="data-table-shell">
                            <span className="sr-only">
                              {t("libraryDetail.renderedEntries", { rendered: visibleSourceLength, total: filesTotalLabel })}
                            </span>
                            <div className="media-data-table" role="table" aria-rowcount={analyzedTableRows.length}>
                              <div className="media-data-table-head" role="rowgroup">
                                <div className="media-data-row media-data-head-row" role="row" style={{ gridTemplateColumns: columnTemplate }}>
                                  {activeColumns.map((column) => {
                                    const isActiveSort = sortKey === column.key;
                                    return (
                                      <div
                                        key={column.key}
                                        className={`media-data-cell media-data-header-cell${column.sticky ? " is-sticky" : ""}`}
                                        role="columnheader"
                                        aria-sort={ariaSortValue(isActiveSort, sortDirection)}
                                        ref={(element) => {
                                          headerCellRefs.current[column.key] = element;
                                        }}
                                      >
                                        <button type="button" className="column-sort" onClick={() => updateSort(column.key)}>
                                          <span>{t(column.labelKey)}</span>
                                          <span className={`sort-indicator${isActiveSort ? " is-active" : ""}`} aria-hidden="true">
                                            {isActiveSort ? sortIndicator(sortDirection) : ""}
                                          </span>
                                          {isActiveSort ? <span className="sr-only">{t(`sort.${sortDirection}`)}</span> : null}
                                        </button>
                                        <button
                                          type="button"
                                          className="column-resize-handle"
                                          aria-label={t("libraryDetail.resizeColumnAria", { column: t(column.labelKey) })}
                                          onPointerDown={(event) => beginColumnResize(column.key, event)}
                                          onDoubleClick={() => resetColumnWidth(column.key)}
                                        />
                                      </div>
                                    );
                                  })}
                                </div>
                              </div>

                              <div
                                className={`media-data-table-body${groupedAnalyzedFilesEnabled ? " is-static-body" : ""}`}
                                role="rowgroup"
                                style={groupedAnalyzedFilesEnabled ? undefined : { height: `${rowVirtualizer.getTotalSize()}px` }}
                              >
                                {groupedAnalyzedFilesEnabled
                                  ? analyzedTableRows.map((row) => (
                                      <div
                                        key={row.row_key}
                                        className={`media-data-row media-data-body-row is-static-row${
                                          isGroupedAnalyzedFilesRow(row) ? ` is-group-row is-${row.kind}-row` : ""
                                        }`}
                                        role="row"
                                        style={{ gridTemplateColumns: columnTemplate }}
                                      >
                                        {activeColumns.map((column) => (
                                          <div
                                            key={column.key}
                                            className={`media-data-cell${column.sticky ? " is-sticky" : ""}${isGroupedAnalyzedFilesRow(row) ? " is-group-cell" : ""}`}
                                            role="cell"
                                          >
                                            {column.render(row)}
                                          </div>
                                        ))}
                                      </div>
                                    ))
                                  : renderedRows.map((virtualRow) => {
                                      const row = analyzedTableRows[virtualRow.index];
                                      if (!row) {
                                        return null;
                                      }
                                      return (
                                        <div
                                          key={row.row_key}
                                          className={`media-data-row media-data-body-row${
                                            isGroupedAnalyzedFilesRow(row) ? ` is-group-row is-${row.kind}-row` : ""
                                          }`}
                                          role="row"
                                          data-index={virtualRow.index}
                                          ref={rowVirtualizer.measureElement}
                                          style={{
                                            gridTemplateColumns: columnTemplate,
                                            transform: `translateY(${virtualRow.start}px)`,
                                          }}
                                        >
                                          {activeColumns.map((column) => (
                                            <div
                                              key={column.key}
                                              className={`media-data-cell${column.sticky ? " is-sticky" : ""}${isGroupedAnalyzedFilesRow(row) ? " is-group-cell" : ""}`}
                                              role="cell"
                                            >
                                              {column.render(row)}
                                            </div>
                                          ))}
                                        </div>
                                      );
                                    })}
                              </div>
                            </div>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </AsyncPanel>
              );
            }

            return (
              <div
                key={panel.item.instanceId}
                className={shellClassName}
                draggable={isEditingStatisticLayout}
                ref={panel.definition.kind === "analyzed_files" ? analyzedFilesPanelRef : undefined}
                onDragStart={() => {
                  if (!isEditingStatisticLayout) {
                    return;
                  }
                  setDraggedStatisticPanelId(panel.item.instanceId);
                  setDropTargetStatisticPanelId(null);
                }}
                onDragOver={(event) => {
                  if (!isEditingStatisticLayout || draggedStatisticPanelId === panel.item.instanceId) {
                    return;
                  }
                  event.preventDefault();
                  setDropTargetStatisticPanelId(panel.item.instanceId);
                }}
                onDragLeave={() => {
                  if (dropTargetStatisticPanelId === panel.item.instanceId) {
                    setDropTargetStatisticPanelId(null);
                  }
                }}
                onDrop={(event) => {
                  event.preventDefault();
                  if (!isEditingStatisticLayout) {
                    return;
                  }
                  handleStatisticPanelDrop(panel.item.instanceId);
                }}
                onDragEnd={() => {
                  setDraggedStatisticPanelId(null);
                  setDropTargetStatisticPanelId(null);
                }}
                style={
                  {
                    "--collapsed-panel-offset-count": String(offsetCount),
                    "--statistic-panel-row-span": String(panel.item.height),
                  } as CSSProperties
                }
              >
                {content}
                {isEditingStatisticLayout ? (
                  <div className="statistic-layout-overlay">
                    <div className="statistic-layout-overlay-sheen" />
                    {renderStatisticPanelResizeControls(panel)}
                  </div>
                ) : null}
              </div>
            );
          });
        })()}
      </div>
    </>
  );
}
