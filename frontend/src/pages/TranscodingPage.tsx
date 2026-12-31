import { SettingsInlineLabelInput } from "../components/SettingsInlineLabelInput";
import { SettingsInlineLabelSelect } from "../components/SettingsInlineLabelSelect";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from "react";
import {
  Activity,
  CircleAlert,
  CircleCheck,
  CircleX,
  Clock3,
  Cpu,
  ExternalLink,
  HardDrive,
  History,
  LoaderCircle,
  Play,
  RotateCcw,
  Search,
  Square,
  Trash2,
  X,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router";
import { useNotifications } from "../lib/notifications";
import { trackExplicitJobStart } from "../lib/notification-job-tracking";

import { getIdlePollInterval, usePageVisibility } from "../lib/page-visibility";
import { TooltipTrigger } from "../components/TooltipTrigger";
import {
  phaseForTranscodeJob,
  transcodeProgressValue,
  transferForTranscodeJob,
  TranscodeProgressSummary,
  TranscodeSpeedHistory,
} from "../components/TranscodeProgressSummary";
import { SlidingTogglePill } from "../components/SlidingTogglePill";
import { useAppData } from "../lib/app-data";
import {
  api,
  type TranscodeCapabilities,
  type TranscodeHardwareDevice,
  type TranscodeJob,
} from "../lib/api";
import { formatBytes, formatCodecLabel, formatContainerLabel, formatDate, formatDuration } from "../lib/format";
import { formatHdrType } from "../lib/hdr";
import {
  getTranscodingColumnWidths,
  saveTranscodingColumnWidths,
  type TranscodingColumnKey,
  type TranscodingColumnWidths,
  type TranscodingColumnWidthKey,
} from "../lib/transcoding-column-widths";

const PRESET_KEYS = ["compatibility", "storage", "modern"] as const;
type PresetKey = typeof PRESET_KEYS[number];
type JobStatus = TranscodeJob["status"];
type JobAction = "cancel" | "retry" | "delete" | "resetAutomation";

const JOB_ACTION_ICONS = {
  cancel: Square,
  retry: RotateCcw,
  delete: Trash2,
  resetAutomation: History,
};

const JOB_ACTIONS = ["cancel", "retry", "delete", "resetAutomation"] as const;

function canApplyJobAction(job: TranscodeJob, action: JobAction): boolean {
  const active = job.status === "queued" || job.status === "running";
  switch (action) {
    case "cancel": return active;
    case "retry": return (job.status === "failed" || job.status === "canceled") && job.source_file_id != null;
    case "delete": return !active;
    case "resetAutomation": return !active && job.rule_id != null;
  }
}
type CenterTab = "active" | "history";
type StatusFilter = "all" | JobStatus;
type TargetFilter = "all" | PresetKey;
type HardwareFilter = "all" | "hardware" | "cpu";
type SortDirection = "asc" | "desc";
type SortableTranscodingColumnKey = Exclude<TranscodingColumnKey, "actions">;
type TranscodingSortKey = "start_time" | SortableTranscodingColumnKey;

const TRANSCODING_COLUMNS = [
  { key: "file", labelKey: "transcoding.center.fileColumn", defaultWidth: "37%", minPx: 160, maxPx: 1400 },
  { key: "target", labelKey: "transcoding.center.targetColumn", defaultWidth: "17%", minPx: 110, maxPx: 960 },
  { key: "hardware", labelKey: "transcoding.center.hardwareColumn", defaultWidth: "18%", minPx: 120, maxPx: 960 },
  { key: "progress", labelKey: "transcoding.center.progressColumn", defaultWidth: "22%", minPx: 180, maxPx: 1400 },
  { key: "actions", labelKey: "transcoding.center.actionsColumn", defaultWidth: "6%", minPx: 100, maxPx: 400 },
] as const satisfies ReadonlyArray<{
  key: TranscodingColumnKey;
  labelKey: string;
  defaultWidth: string;
  minPx: number;
  maxPx: number;
}>;

function transcodingColumnWidth(
  column: { defaultWidth: string; minPx: number; maxPx: number },
  overrideWidth: number | undefined,
): string {
  if (overrideWidth === undefined) {
    return column.defaultWidth;
  }
  return `${Math.min(Math.max(overrideWidth, column.minPx), column.maxPx)}px`;
}

function basename(path: string): string {
  const parts = path.replaceAll("\\", "/").split("/").filter(Boolean);
  return parts.at(-1) ?? path;
}

function parseTimestamp(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function jobStartTimestamp(job: TranscodeJob): number {
  return parseTimestamp(job.started_at) ?? parseTimestamp(job.created_at) ?? 0;
}

function sortIndicator(direction: SortDirection): string {
  return direction === "asc" ? "↑" : "↓";
}

function ariaSortValue(isActive: boolean, direction: SortDirection): "none" | "ascending" | "descending" {
  if (!isActive) return "none";
  return direction === "asc" ? "ascending" : "descending";
}

function compareSortText(left: string, right: string): number {
  return left.localeCompare(right, undefined, { numeric: true, sensitivity: "base" });
}

function compareTranscodingJobs(
  left: TranscodeJob,
  right: TranscodeJob,
  sortKey: TranscodingSortKey,
  sortDirection: SortDirection,
  capabilities: TranscodeCapabilities | null,
  t: (key: string, options?: Record<string, unknown>) => string,
): number {
  let comparison = 0;
  switch (sortKey) {
    case "start_time":
      comparison = jobStartTimestamp(left) - jobStartTimestamp(right);
      break;
    case "file":
      comparison = compareSortText(basename(left.source_path_snapshot), basename(right.source_path_snapshot));
      break;
    case "target":
      comparison = compareSortText(targetForJob(left, t).label, targetForJob(right, t).label);
      break;
    case "hardware":
      comparison = compareSortText(
        hardwareLabelForJob(left, capabilities, t).label,
        hardwareLabelForJob(right, capabilities, t).label,
      );
      break;
    case "progress":
      comparison = transcodeProgressValue(left) - transcodeProgressValue(right);
      break;
  }

  if (comparison !== 0) {
    return sortDirection === "asc" ? comparison : -comparison;
  }

  const startTimeComparison = jobStartTimestamp(right) - jobStartTimestamp(left);
  if (startTimeComparison !== 0) return startTimeComparison;
  return right.id - left.id;
}

function isSortableTranscodingColumnKey(key: TranscodingColumnKey): key is SortableTranscodingColumnKey {
  return key !== "actions";
}

function previewComparisonPath(job: TranscodeJob): string | null {
  if (job.status !== "completed" || !job.source_file_id || !job.result_file_id || job.source_file_id === job.result_file_id) {
    return null;
  }
  return `/files/${job.source_file_id}/preview?compare=${job.result_file_id}`;
}

function elapsedSeconds(job: TranscodeJob): number | null {
  if (!job.started_at) return null;
  const start = new Date(job.started_at).getTime();
  const end = job.finished_at ? new Date(job.finished_at).getTime() : Date.now();
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

function isHardwareJob(job: TranscodeJob): boolean {
  if (job.device_id || job.hardware_backend) return true;
  const encodedVideo = job.plan.video_streams.find((stream) => stream.action === "encode");
  return Boolean(encodedVideo?.encoder && /_(nvenc|qsv|vaapi|amf|videotoolbox)$/i.test(encodedVideo.encoder));
}

function selectedVideoStream(job: TranscodeJob) {
  return job.plan.video_streams.find((candidate) => candidate.action !== "drop");
}

function codecFromEncoder(value: string | null | undefined): string | null {
  const normalized = value?.trim().toLowerCase();
  if (!normalized) return null;
  if (normalized.startsWith("h264")) return "h264";
  if (normalized.startsWith("hevc") || normalized.startsWith("h265")) return "hevc";
  if (normalized.includes("av1")) return "av1";
  if (normalized.startsWith("mpeg2")) return "mpeg2video";
  if (normalized.startsWith("mpeg4")) return "mpeg4";
  if (normalized.startsWith("mjpeg")) return "mjpeg";
  if (normalized.startsWith("prores")) return "prores";
  return null;
}

function formatVideoCodec(value: string | null | undefined, t: (key: string, options?: Record<string, unknown>) => string): string {
  return value ? formatCodecLabel(value, "video") : t("storageMap.unknown");
}

function formatDynamicRange(value: string | null | undefined, t: (key: string, options?: Record<string, unknown>) => string): string {
  if (!value?.trim()) return t("storageMap.unknown");
  const normalized = value.trim().toLowerCase();
  const translationKey = normalized === "dolby vision" ? "dolby_vision" : normalized;
  if (["preserve", "sdr", "hdr10", "hlg", "dolby_vision"].includes(translationKey)) {
    return t(`transcoding.dynamicRanges.${translationKey}`);
  }
  return formatHdrType(value) ?? t("storageMap.unknown");
}

function videoTransformForJob(
  job: TranscodeJob,
  t: (key: string, options?: Record<string, unknown>) => string,
): { sourceCodec: string; targetCodec: string; sourceDynamicRange: string; targetDynamicRange: string } {
  const stream = selectedVideoStream(job);
  const sourceCodec = job.source_video_codec ?? null;
  const targetCodec = stream?.codec
    ?? codecFromEncoder(stream?.encoder)
    ?? (stream && stream.action !== "encode" ? sourceCodec : null);
  const sourceDynamicRange = job.source_dynamic_range ?? null;
  const targetDynamicRange = job.plan.dynamic_range === "preserve" ? sourceDynamicRange : job.plan.dynamic_range;
  return {
    sourceCodec: formatVideoCodec(sourceCodec, t),
    targetCodec: formatVideoCodec(targetCodec, t),
    sourceDynamicRange: formatDynamicRange(sourceDynamicRange, t),
    targetDynamicRange: formatDynamicRange(targetDynamicRange, t),
  };
}

function targetForJob(job: TranscodeJob, t: (key: string, options?: Record<string, unknown>) => string) {
  const stream = selectedVideoStream(job);
  const codecValue = stream?.codec ?? codecFromEncoder(stream?.encoder);
  const label = codecValue ? formatCodecLabel(codecValue, "video") : t("transcoding.center.copySource");
  const resolution = stream?.width && stream?.height ? `${stream.width}×${stream.height}` : null;
  const detail = [resolution, formatContainerLabel(job.plan.container), t(`transcoding.dynamicRanges.${job.plan.dynamic_range}`)]
    .filter(Boolean)
    .join(" · ");
  return { label, detail };
}

function workerForJob(job: TranscodeJob, t: (key: string, options?: Record<string, unknown>) => string): string {
  if (job.assignment_mode === "local" || !job.assignment_mode) {
    return t("transcoding.federation.targetLocal");
  }
  if (job.target_member_name) return job.target_member_name;
  return job.target_member_id ?? t("transcoding.federation.targetAutomatic");
}

function statusLabel(status: JobStatus, t: (key: string, options?: Record<string, unknown>) => string): string {
  return t(`transcoding.status.${status}`);
}

function JobStatusIcon({ status }: { status: JobStatus }) {
  if (status === "running") return <Play aria-hidden="true" />;
  if (status === "queued") return <Clock3 aria-hidden="true" />;
  if (status === "completed") return <CircleCheck aria-hidden="true" />;
  if (status === "failed") return <CircleX aria-hidden="true" />;
  return <CircleAlert aria-hidden="true" />;
}

function hardwareStatusForJob(
  job: TranscodeJob,
  device: TranscodeHardwareDevice | undefined,
): "available" | "unavailable" | "unknown" | "cpu" {
  if (!isHardwareJob(job)) return "cpu";
  if (!device) return "unknown";
  return device.status === "available" ? "available" : "unavailable";
}

function hardwareLabelForJob(
  job: TranscodeJob,
  capabilities: TranscodeCapabilities | null,
  t: (key: string, options?: Record<string, unknown>) => string,
): { label: string; detail: string; status: "available" | "unavailable" | "unknown" | "cpu" } {
  if (!isHardwareJob(job)) {
    return { label: t("transcoding.cpu"), detail: t("transcoding.center.softwarePath"), status: "cpu" };
  }
  const device = capabilities?.devices?.find((candidate) => candidate.id === job.device_id);
  const label = device?.name ?? job.device_id ?? job.hardware_backend?.toUpperCase() ?? t("transcoding.hardware");
  const detail = [job.hardware_backend?.toUpperCase(), job.plan.video_streams.find((stream) => stream.action === "encode")?.encoder]
    .filter(Boolean)
    .join(" · ") || t("transcoding.center.hardwarePath");
  return { label, detail, status: hardwareStatusForJob(job, device) };
}

function JobRow({
  job,
  libraryName,
  capabilities,
  expanded,
  pending,
  selected,
  onSelect,
  onToggle,
  onAction,
  t,
}: {
  job: TranscodeJob;
  libraryName: string;
  capabilities: TranscodeCapabilities | null;
  expanded: boolean;
  pending: JobAction | undefined;
  selected: boolean;
  onSelect: () => void;
  onToggle: () => void;
  onAction: (action: JobAction) => void;
  t: (key: string, options?: Record<string, unknown>) => string;
}) {
  const target = targetForJob(job, t);
  const worker = workerForJob(job, t);
  const hardware = hardwareLabelForJob(job, capabilities, t);
  const videoTransform = videoTransformForJob(job, t);
  const canCancel = canApplyJobAction(job, "cancel");
  const completedPreviewPath = previewComparisonPath(job);
  const fileLabel = basename(job.source_path_snapshot);
  const statusText = statusLabel(job.status, t);
  const elapsed = elapsedSeconds(job);
  const eta = job.status === "running" && job.eta_seconds !== null ? formatDuration(job.eta_seconds) : "—";
  const handleRowKeyDown = (event: KeyboardEvent<HTMLTableRowElement>) => {
    if (event.target !== event.currentTarget) return;
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    onToggle();
  };

  return (
    <>
      <tr
        className={`transcoding-job-row status-${job.status}${expanded ? " is-expanded" : ""}`}
        data-testid={`transcode-job-${job.id}`}
        tabIndex={0}
        aria-expanded={expanded}
        onClick={onToggle}
        onKeyDown={handleRowKeyDown}
      >
        <td className="transcoding-select-cell" onClick={(event) => event.stopPropagation()}>
          <input
            type="checkbox"
            aria-label={t("transcoding.center.selectJob", { filename: fileLabel })}
            checked={selected}
            onChange={onSelect}
          />
        </td>
        <td className="transcoding-file-cell">
          <span className={`transcoding-status-icon status-${job.status}`} title={statusText} aria-label={statusText}>
            <JobStatusIcon status={job.status} />
          </span>
          <span className="transcoding-file-copy">
            <strong className="transcoding-file-name" title={job.source_path_snapshot}>{fileLabel}</strong>
            <span className="transcoding-file-meta">{libraryName} · {t(`transcoding.presets.${job.profile}`, { defaultValue: job.profile })}</span>
          </span>
        </td>
        <td className="transcoding-target-cell">
          <strong>{target.label}</strong>
          <span>{target.detail}</span>
          <small className="transcoding-target-worker" title={worker}>{worker}</small>
        </td>
        <td className="transcoding-hardware-cell">
          <span className="transcoding-hardware-main">
            <span className={`transcoding-hardware-dot status-${hardware.status}`} aria-hidden="true" />
            <strong title={hardware.label}>{hardware.label}</strong>
          </span>
          <span>{hardware.detail}</span>
        </td>
        <td className="transcoding-progress-cell">
          {canCancel ? (
            <TranscodeProgressSummary job={job} t={t} />
          ) : (
            <div className={`transcoding-progress-static status-${job.status}`}>{statusText}</div>
          )}
        </td>
        <td className="transcoding-actions-cell">
          {canCancel ? (
            <button
              type="button"
              className="secondary icon-only-button transcoding-job-action"
              aria-label={t("transcoding.center.cancelJob", { filename: fileLabel })}
              title={t("transcoding.center.cancelJob", { filename: fileLabel })}
              disabled={Boolean(pending)}
              onClick={(event) => { event.stopPropagation(); onAction("cancel"); }}
            >
              {pending === "cancel" ? <LoaderCircle className="spin" aria-hidden="true" /> : <Square aria-hidden="true" />}
            </button>
          ) : canApplyJobAction(job, "retry") ? (
            <button
              type="button"
              className="secondary icon-only-button transcoding-job-action"
              aria-label={t("transcoding.center.retryJob", { filename: fileLabel })}
              title={t("transcoding.center.retryJob", { filename: fileLabel })}
              disabled={Boolean(pending)}
              onClick={(event) => { event.stopPropagation(); onAction("retry"); }}
            >
              {pending === "retry" ? <LoaderCircle className="spin" aria-hidden="true" /> : <RotateCcw aria-hidden="true" />}
            </button>
          ) : null}
          {job.source_file_id ? (
            <Link
              to={completedPreviewPath ?? `/files/${job.source_file_id}`}
              className="secondary icon-only-button transcoding-job-action"
              aria-label={completedPreviewPath ? t("transcoding.openPreviewComparison") : t("transcoding.openSource")}
              title={completedPreviewPath ? t("transcoding.openPreviewComparison") : t("transcoding.openSource")}
              onClick={(event) => event.stopPropagation()}
            >
              <ExternalLink aria-hidden="true" />
            </Link>
          ) : null}
          {canApplyJobAction(job, "resetAutomation") ? (
            <button type="button" className="secondary icon-only-button transcoding-job-action"
              aria-label={t("transcoding.center.resetAutomationJob", { filename: fileLabel })}
              title={t("transcoding.center.resetAutomationJob", { filename: fileLabel })}
              disabled={Boolean(pending)}
              onClick={(event) => { event.stopPropagation(); onAction("resetAutomation"); }}>
              {pending === "resetAutomation" ? <LoaderCircle className="spin" aria-hidden="true" /> : <History aria-hidden="true" />}
            </button>
          ) : null}
          {!canCancel ? (
            <button type="button" className="secondary icon-only-button transcoding-job-action"
              aria-label={t("transcoding.center.deleteJob", { filename: fileLabel })}
              title={t("transcoding.center.deleteJob", { filename: fileLabel })}
              disabled={Boolean(pending)}
              onClick={(event) => { event.stopPropagation(); onAction("delete"); }}>
              {pending === "delete" ? <LoaderCircle className="spin" aria-hidden="true" /> : <Trash2 aria-hidden="true" />}
            </button>
          ) : null}
        </td>
      </tr>
      {expanded ? (
        <tr className={`transcoding-job-detail-row status-${job.status}`}>
          <td colSpan={TRANSCODING_COLUMNS.length + 1}>
            <div className="transcoding-job-detail-grid">
              <div className="transcoding-job-detail-path">
                <div className="transcoding-job-paths">
                  <span title={job.source_path_snapshot}>{basename(job.source_path_snapshot)}</span>
                  <span aria-hidden="true">↓</span>
                  <span title={job.output_path_snapshot}>{basename(job.output_path_snapshot)}</span>
                </div>
                <dl className="transcoding-job-transform-list">
                  <div>
                    <dt>{t("streamDetails.codec")}</dt>
                    <dd>
                      <span>{videoTransform.sourceCodec}</span>
                      <span className="transcoding-transform-arrow" aria-hidden="true">→</span>
                      <span>{videoTransform.targetCodec}</span>
                    </dd>
                  </div>
                  <div>
                    <dt>{t("streamDetails.dynamicRange")}</dt>
                    <dd>
                      <span>{videoTransform.sourceDynamicRange}</span>
                      <span className="transcoding-transform-arrow" aria-hidden="true">→</span>
                      <span>{videoTransform.targetDynamicRange}</span>
                    </dd>
                  </div>
                </dl>
              </div>
              <div className="transcoding-job-detail-time">
                <dl className="transcoding-job-detail-list">
                  <div><dt>{t("transcoding.center.startTime")}</dt><dd>{job.started_at ? formatDate(job.started_at) : "—"}</dd></div>
                  {canCancel ? (
                    <>
                      <div><dt>{t("transcoding.center.durationSoFar")}</dt><dd>{elapsed === null ? "—" : formatDuration(elapsed)}</dd></div>
                      <div><dt>{t("transcoding.center.eta")}</dt><dd>{eta}</dd></div>
                      <div><dt>{t("transcoding.federation.phase")}</dt><dd>{phaseForTranscodeJob(job, t)}</dd></div>
                    </>
                  ) : (
                    <div>
                      <dt>{t("libraryStatistics.items.size")}</dt>
                      <dd>
                        {job.source_size_snapshot != null ? formatBytes(job.source_size_snapshot) : "—"}
                        {" → "}
                        {job.result_size_bytes != null ? formatBytes(job.result_size_bytes) : "—"}
                      </dd>
                    </div>
                  )}
                  <div><dt>{t("transcoding.federation.target")}</dt><dd>{worker}</dd></div>
                  {canCancel && transferForTranscodeJob(job) ? <div><dt>{job.result_transfer_total_bytes ? t("transcoding.federation.resultTransfer") : t("transcoding.federation.sourceTransfer")}</dt><dd>{transferForTranscodeJob(job)}</dd></div> : null}
                </dl>
              </div>
              <div className="transcoding-job-detail-side">
                <span className={`transcoding-hardware-availability status-${hardware.status}`}>
                  <span className="transcoding-hardware-dot" aria-hidden="true" />
                  {hardware.status === "available" ? t("transcoding.center.available") : hardware.status === "cpu" ? t("transcoding.center.cpuPath") : t("transcoding.center.unavailable")}
                </span>
                <span className="transcoding-detail-muted">{hardware.detail}</span>
                {job.error ? <div className="transcoding-inline-error" role="alert">{job.error}</div> : null}
              </div>
            </div>
            <div className="transcoding-job-detail-footer">
              <div className="transcoding-job-disclosures">
                <details className="transcoding-job-command">
                  <summary>{t("transcoding.center.log")}</summary>
                  <code>{job.ffmpeg_command || t("transcoding.center.noLog")}</code>
                </details>
                <TranscodeSpeedHistory samples={job.speed_history} t={t} />
              </div>
              {job.result_file_id ? (
                <div className="transcoding-detail-links">
                  <Link
                    to={completedPreviewPath ?? `/files/${job.result_file_id}`}
                    onClick={(event) => event.stopPropagation()}
                  >
                    <ExternalLink aria-hidden="true" />{completedPreviewPath ? t("transcoding.openPreviewComparison") : t("transcoding.center.openResult")}
                  </Link>
                </div>
              ) : null}
            </div>
          </td>
        </tr>
      ) : null}
    </>
  );
}

type LoadItem = {
  key: string;
  label: string;
  shortLabel: string;
  detail: string;
  active: number;
  capacity: number | null;
  status: "available" | "unavailable" | "unknown" | "cpu";
  icon: typeof Cpu;
  device: TranscodeHardwareDevice | null;
};

function hardwareLoadTooltipStatus(
  status: LoadItem["status"],
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  if (status === "available") return t("transcoding.matrixTooltipStatusHardware");
  if (status === "cpu") return t("transcoding.matrixTooltipStatusSoftware");
  if (status === "unavailable") return t("transcoding.matrixTooltipStatusUnsupported");
  return t("transcoding.matrixTooltipStatusNotTested");
}

function hardwareLoadTooltipStatusClass(status: LoadItem["status"]): string {
  if (status === "available") return "hardware";
  if (status === "cpu") return "software";
  if (status === "unavailable") return "unsupported";
  return "not_tested";
}

function hardwareCodecList(codecs: string[]): string {
  return codecs.length > 0 ? codecs.map((codec) => formatCodecLabel(codec, "video")).join(", ") : "—";
}

function HardwareSlotDots({ item }: { item: LoadItem }) {
  const visibleSlots = item.capacity === null ? 1 : Math.min(Math.max(item.capacity, 1), 5);
  return (
    <span className="transcoding-hardware-load-slots" aria-hidden="true">
      {Array.from({ length: visibleSlots }, (_, index) => (
        <span
          key={index}
          className={`transcoding-hardware-load-slot${item.capacity === null ? " is-automatic" : index < item.active ? " is-busy" : " is-free"}`}
        />
      ))}
      {item.capacity !== null && item.capacity > visibleSlots ? <span className="transcoding-hardware-load-slot-more">+</span> : null}
    </span>
  );
}

function HardwareLoadTooltip({
  item,
  t,
}: {
  item: LoadItem;
  t: (key: string, options?: Record<string, unknown>) => string;
}) {
  const device = item.device;
  const encoderNames = device?.encoder_names?.join(", ") ?? "";
  const encoderCodecs = device ? hardwareCodecList(device.encoder_codecs) : "—";
  const decoderCodecs = device ? hardwareCodecList(device.decoder_codecs) : "—";
  const slots = item.capacity === null ? `${item.active} · ${t("transcoding.auto")}` : `${item.active}/${item.capacity}`;
  const statusClass = hardwareLoadTooltipStatusClass(item.status);

  return (
    <div className="transcode-matrix-tooltip-content transcoding-hardware-load-tooltip">
      <div className="transcode-matrix-tooltip-heading">
        <strong>{item.label}</strong>
        <span className={`transcode-matrix-tooltip-status is-${statusClass}`}>
          {hardwareLoadTooltipStatus(item.status, t)}
        </span>
      </div>
      <div className="transcode-matrix-tooltip-summary">
        <div>
          <span>{t("transcoding.center.hardwareTooltipStatus")}</span>
          <strong>{hardwareLoadTooltipStatus(item.status, t)}</strong>
        </div>
        <div>
          <span>{t("transcoding.center.hardwareTooltipSlots")}</span>
          <strong>{slots}</strong>
        </div>
      </div>
      <div className="transcode-matrix-tooltip-row">
        <div className="transcode-matrix-tooltip-path">
          <span>{t("transcoding.center.hardwareTooltipBackend")}: {item.detail}</span>
          {device ? <span>{t("transcoding.center.hardwareTooltipDevice")}: {device.id}</span> : null}
          {device?.render_node ? <span>{t("transcoding.center.hardwareTooltipRenderNode")}: {device.render_node}</span> : null}
          {device?.driver_version ? <span>{t("transcoding.center.hardwareTooltipDriver")}: {device.driver_version}</span> : null}
        </div>
      </div>
      {device ? (
        <div className="transcode-matrix-tooltip-row">
          <div className="transcode-matrix-tooltip-path">
            <span>{t("transcoding.center.hardwareTooltipEncoderCodecs")}: {encoderNames ? `${encoderNames} · ${encoderCodecs}` : encoderCodecs}</span>
            <span>{t("transcoding.center.hardwareTooltipDecoderCodecs")}: {decoderCodecs}</span>
          </div>
        </div>
      ) : null}
      {device?.failure_reason ? (
        <div className="transcode-matrix-tooltip-row transcode-matrix-tooltip-detail">
          <span>{t("transcoding.center.hardwareTooltipFailure")}</span>
          <span>{device.failure_reason}</span>
        </div>
      ) : null}
    </div>
  );
}

function HardwareLoadStrip({
  activeJobs,
  capabilities,
  cpuCapacity,
  gpuCapacity,
  t,
}: {
  activeJobs: TranscodeJob[];
  capabilities: TranscodeCapabilities | null;
  cpuCapacity: number | null;
  gpuCapacity: number;
  t: (key: string, options?: Record<string, unknown>) => string;
}) {
  const runningJobs = activeJobs.filter((job) => job.status === "running");
  const hardwareJobs = runningJobs.filter(isHardwareJob);
  const deviceById = new Map((capabilities?.devices ?? []).map((device) => [device.id, device]));
  const deviceIds = new Set<string>();
  const items: LoadItem[] = [];

  for (const device of capabilities?.devices ?? []) {
    if (!device.encoder_codecs.length && !device.encoder_names?.length) continue;
    deviceIds.add(device.id);
    items.push({
      key: `device-${device.id}`,
      label: device.name,
      shortLabel: device.backend.toUpperCase(),
      detail: device.backend.toUpperCase(),
      active: hardwareJobs.filter((job) => job.device_id === device.id).length,
      capacity: gpuCapacity,
      status: device.status === "available" ? "available" : device.status === "not_detected" ? "unknown" : "unavailable",
      icon: HardDrive,
      device,
    });
  }

  for (const job of hardwareJobs) {
    if (job.device_id && deviceIds.has(job.device_id)) continue;
    const key = job.device_id ?? `backend-${job.hardware_backend ?? "hardware"}`;
    if (items.some((item) => item.key === `fallback-${key}`)) continue;
    const active = hardwareJobs.filter((candidate) => (candidate.device_id ?? `backend-${candidate.hardware_backend ?? "hardware"}`) === key).length;
    items.push({
      key: `fallback-${key}`,
      label: job.device_id ?? job.hardware_backend?.toUpperCase() ?? t("transcoding.hardware"),
      shortLabel: job.hardware_backend?.toUpperCase() ?? "HW",
      detail: t("transcoding.center.detectedRuntimePath"),
      active,
      capacity: gpuCapacity,
      status: job.device_id && deviceById.get(job.device_id)?.status === "unavailable" ? "unavailable" : "unknown",
      icon: HardDrive,
      device: job.device_id ? deviceById.get(job.device_id) ?? null : null,
    });
  }

  const cpuActive = runningJobs.filter((job) => !isHardwareJob(job)).length;
  items.push({
    key: "cpu",
    label: t("transcoding.cpu"),
    shortLabel: t("transcoding.cpu"),
    detail: cpuCapacity === null ? t("transcoding.auto") : t("transcoding.center.softwarePath"),
    active: cpuActive,
    capacity: cpuCapacity,
    status: "cpu",
    icon: Cpu,
    device: null,
  });

  return (
    <section className="transcoding-hardware-load is-compact" aria-label={t("transcoding.center.hardwareLoad")}>
      <div className="transcoding-hardware-load-items">
        {items.map((item) => {
          return (
            <TooltipTrigger
              key={item.key}
              className={`transcoding-hardware-load-trigger status-${item.status}`}
              ariaLabel={t("transcoding.center.hardwareTooltipAria", { hardware: item.label })}
              tooltipClassName="transcode-matrix-tooltip-portal"
              content={<HardwareLoadTooltip item={item} t={t} />}
              maxWidth={420}
              placement="auto"
            >
              <span className={`transcoding-hardware-load-icon status-${item.status}`} aria-hidden="true"><item.icon /></span>
              <span className="transcoding-hardware-load-short-label">{item.shortLabel}</span>
              <HardwareSlotDots item={item} />
            </TooltipTrigger>
          );
        })}
      </div>
    </section>
  );
}

export function TranscodingPage() {
  const { t } = useTranslation();
  const notifications = useNotifications();
  const [searchParams] = useSearchParams();
  const requestedJobId = Number(searchParams.get("job"));
  const { appSettings, libraries } = useAppData();
  const [tab, setTab] = useState<CenterTab>("active");
  const [activeJobs, setActiveJobs] = useState<TranscodeJob[]>([]);
  const [historyJobs, setHistoryJobs] = useState<TranscodeJob[]>([]);
  const [capabilities, setCapabilities] = useState<TranscodeCapabilities | null>(null);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [targetFilter, setTargetFilter] = useState<TargetFilter>("all");
  const [hardwareFilter, setHardwareFilter] = useState<HardwareFilter>("all");
  const [expandedJobId, setExpandedJobId] = useState<number | null>(null);
  const [sortKey, setSortKey] = useState<TranscodingSortKey>("start_time");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [selection, setSelection] = useState<Set<number>>(() => new Set());
  const [bulkProgress, setBulkProgress] = useState<{ done: number; total: number } | null>(null);
  const bulkRunning = useRef(false);
  const [pendingActions, setPendingActions] = useState<Map<number, JobAction>>(() => new Map());
  const pendingActionsRef = useRef(new Map<number, JobAction>());
  const [error, setError] = useState<string | null>(null);
  const [capabilitiesError, setCapabilitiesError] = useState<string | null>(null);
  const [columnWidthOverrides, setColumnWidthOverrides] = useState<TranscodingColumnWidths>(() => getTranscodingColumnWidths());
  const refreshInFlightRef = useRef<Promise<boolean> | null>(null);
  const isPageVisible = usePageVisibility();
  const previousActiveIdsRef = useRef<Set<number>>(new Set());
  const historyLoadedRef = useRef(false);
  const historyCheckedAtRef = useRef(0);
  const headerCellRefs = useRef<Partial<Record<TranscodingColumnKey, HTMLTableCellElement | null>>>({});
  const resizeStateRef = useRef<{
    columnKey: TranscodingColumnWidthKey;
    startX: number;
    startWidth: number;
    minPx: number;
    maxPx: number;
  } | null>(null);

  useEffect(() => {
    if (!Number.isSafeInteger(requestedJobId) || requestedJobId < 1) return;
    setTab("history");
    setSearch("");
    setStatusFilter("all");
    setTargetFilter("all");
    setHardwareFilter("all");
    setExpandedJobId(requestedJobId);
  }, [requestedJobId]);

  const refreshJobs = useCallback(async (forceHistory = false): Promise<boolean | undefined> => {
    if (refreshInFlightRef.current) {
      if (!forceHistory) return;
      await refreshInFlightRef.current;
      return refreshJobs(true);
    }

    const refresh = (async () => {
      try {
        const active = await api.activeTranscodeJobs();
        setActiveJobs(active.items);
        const ids = new Set(active.items.map((job) => job.id));
        const finished = [...previousActiveIdsRef.current].some((id) => !ids.has(id));
        previousActiveIdsRef.current = ids;
        // A slow history refresh also catches short jobs started from another tab.
        if (forceHistory || finished || !historyLoadedRef.current || Date.now() - historyCheckedAtRef.current >= 30000) {
          const history = await api.transcodeJobs({ limit: 200 });
          setHistoryJobs(history.items);
          historyLoadedRef.current = true;
          historyCheckedAtRef.current = Date.now();
        }
        setError(null);
        return true;
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : String(reason));
        return false;
      }
    })();
    refreshInFlightRef.current = refresh;
    try {
      return await refresh;
    } finally {
      refreshInFlightRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!isPageVisible) return;
    void refreshJobs(true);
    const timer = window.setInterval(
      () => void refreshJobs(), activeJobs.length > 0 ? 2500 : getIdlePollInterval(),
    );
    const onFocus = () => void refreshJobs(true);
    window.addEventListener("focus", onFocus);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [refreshJobs, isPageVisible, activeJobs.length > 0]);

  useEffect(() => {
    let disposed = false;
    api.transcodeCapabilities()
      .then((payload) => { if (!disposed) setCapabilities(payload); })
      .catch((reason: Error) => { if (!disposed) setCapabilitiesError(reason.message); });
    return () => { disposed = true; };
  }, []);

  const libraryMap = useMemo(() => new Map(libraries.map((library) => [library.id, library.name])), [libraries]);
  const allJobs = useMemo(() => {
    const byId = new Map<number, TranscodeJob>();
    for (const job of historyJobs) byId.set(job.id, job);
    for (const job of activeJobs) byId.set(job.id, job);
    return [...byId.values()];
  }, [activeJobs, historyJobs]);
  const visibleJobs = useMemo(() => {
    const normalizedSearch = search.trim().toLocaleLowerCase();
    const source = tab === "active" ? activeJobs : allJobs.filter((job) => job.status !== "queued" && job.status !== "running");
    return source
      .filter((job) => statusFilter === "all" || job.status === statusFilter)
      .filter((job) => targetFilter === "all" || job.profile === targetFilter)
      .filter((job) => hardwareFilter === "all" || (hardwareFilter === "hardware" ? isHardwareJob(job) : !isHardwareJob(job)))
      .filter((job) => {
        if (!normalizedSearch) return true;
        return [basename(job.source_path_snapshot), job.source_path_snapshot, job.output_relative_path, job.profile, job.hardware_backend, job.device_id]
          .filter(Boolean)
          .join(" ")
          .toLocaleLowerCase()
          .includes(normalizedSearch);
      })
      .sort((left, right) => compareTranscodingJobs(left, right, sortKey, sortDirection, capabilities, t));
  }, [activeJobs, allJobs, capabilities, hardwareFilter, search, sortDirection, sortKey, statusFilter, t, tab, targetFilter]);

  const selectedJobs = visibleJobs.filter((job) => selection.has(job.id));
  const allVisibleSelected = visibleJobs.length > 0 && selectedJobs.length === visibleJobs.length;

  useEffect(() => {
    setSelection(new Set());
  }, [tab, search, statusFilter, targetFilter, hardwareFilter]);

  const cpuParallelJobs = appSettings.transcoding?.cpu_parallel_jobs;
  const cpuCapacity = typeof cpuParallelJobs === "number" ? cpuParallelJobs : null;
  const gpuCapacity = appSettings.transcoding?.gpu_parallel_jobs_per_device ?? 1;
  function resetFilters() {
    setSearch("");
    setStatusFilter("all");
    setTargetFilter("all");
    setHardwareFilter("all");
  }

  function updateSort(nextKey: SortableTranscodingColumnKey) {
    if (sortKey === nextKey) {
      setSortDirection((current) => (current === "asc" ? "desc" : "asc"));
      return;
    }

    setSortKey(nextKey);
    setSortDirection(nextKey === "progress" ? "desc" : "asc");
  }

  const columns = TRANSCODING_COLUMNS.map((column) => {
    const historyProgress = tab === "history" && column.key === "progress";
    const widthKey: TranscodingColumnWidthKey = historyProgress ? "historyProgress" : column.key;
    return {
      ...column,
      widthKey,
      defaultWidth: historyProgress ? "130px" : tab === "history" && column.key === "file" ? "auto" : column.defaultWidth,
      minPx: historyProgress ? 100 : column.minPx,
    };
  });

  function beginColumnResize(columnKey: TranscodingColumnKey, event: ReactPointerEvent<HTMLButtonElement>) {
    event.preventDefault();
    event.stopPropagation();

    const column = columns.find((candidate) => candidate.key === columnKey);
    const headerCell = headerCellRefs.current[columnKey];
    if (!column || !headerCell) {
      return;
    }

    resizeStateRef.current = {
      columnKey: column.widthKey,
      startX: event.clientX,
      startWidth: headerCell.getBoundingClientRect().width,
      minPx: column.minPx,
      maxPx: column.maxPx,
    };
    document.body.classList.add("is-column-resizing");
  }

  function resetColumnWidth(columnKey: TranscodingColumnWidthKey) {
    setColumnWidthOverrides((current) => {
      if (!(columnKey in current)) {
        return current;
      }
      const next = { ...current };
      delete next[columnKey];
      return saveTranscodingColumnWidths(next);
    });
  }

  useEffect(() => {
    function handlePointerMove(event: PointerEvent) {
      const resizeState = resizeStateRef.current;
      if (!resizeState) {
        return;
      }

      const nextWidth = Math.min(
        Math.max(resizeState.startWidth + (event.clientX - resizeState.startX), resizeState.minPx),
        resizeState.maxPx,
      );

      setColumnWidthOverrides((current) => {
        if (current[resizeState.columnKey] === nextWidth) {
          return current;
        }
        return saveTranscodingColumnWidths({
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

  function feedback(type: "success" | "info" | "warning" | "error", key: string, fallback: string, jobId: number) {
    notifications.notify({ type, message: t(`notifications.actions.transcoding.${key}`, { defaultValue: fallback }), topicKey: `transcode:${jobId}`, source: { area: "transcoding", href: "/transcoding", label: t("notifications.actions.transcoding.openCenter", { defaultValue: "Open transcoding" }) } });
  }

  function toggleJobSelection(id: number) {
    setSelection((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function applyJobAction(action: JobAction, candidates: TranscodeJob[], bulk = false) {
    const jobs = candidates.filter((job) => canApplyJobAction(job, action) && !pendingActionsRef.current.has(job.id));
    if (jobs.length === 0 || (bulk && bulkRunning.current)) return;
    if (action === "delete" || action === "resetAutomation") {
      const confirmKey = action === "delete"
        ? (bulk ? "deleteSelectedConfirm" : "deleteJobConfirm")
        : (bulk ? "resetAutomationSelectedConfirm" : "resetAutomationJobConfirm");
      if (!window.confirm(t(`transcoding.center.${confirmKey}`, {
        count: jobs.length, filename: basename(jobs[0].source_path_snapshot),
      }))) return;
    }
    for (const job of jobs) pendingActionsRef.current.set(job.id, action);
    setPendingActions(new Map(pendingActionsRef.current));

    const succeeded = new Set<number>();
    if (bulk) {
      bulkRunning.current = true;
      setBulkProgress({ done: 0, total: jobs.length });
    }
    let nextJob = 0;
    async function runJobs() {
      while (nextJob < jobs.length) {
        const job = jobs[nextJob++];
        try {
          switch (action) {
            case "delete":
              await api.deleteTranscodeJob(job.id);
              break;
            case "cancel":
              await api.cancelTranscodeJob(job.id);
              break;
            case "retry": {
              const started = await api.startFileTranscode(job.source_file_id!, job.plan);
              trackExplicitJobStart({ kind: "transcode", job: started });
              break;
            }
            case "resetAutomation":
              await api.resetTranscodeJobAutomation(job.id);
              break;
          }
          succeeded.add(job.id);
          if (action === "delete") {
            setHistoryJobs((current) => current.filter((item) => item.id !== job.id));
            setExpandedJobId((current) => current === job.id ? null : current);
          }
          setSelection((current) => new Set([...current].filter((id) => id !== job.id)));
        } catch {
          // Other jobs in the selection can still succeed independently.
        } finally {
          pendingActionsRef.current.delete(job.id);
          setPendingActions(new Map(pendingActionsRef.current));
          if (bulk) setBulkProgress((current) => current && { ...current, done: current.done + 1 });
        }
      }
    }

    try {
      // Limit simultaneous writes and keep encoder validation for retries serial.
      await Promise.all(Array.from({ length: Math.min(jobs.length, action === "retry" ? 1 : 3) }, runJobs));

      if (bulk) {
        const failed = jobs.length - succeeded.size;
        notifications.notify({
          type: failed ? (succeeded.size ? "warning" : "error") : "success",
          message: t("transcoding.center.bulkResult", { succeeded: succeeded.size, failed }),
          topicKey: "transcode:bulk",
          source: { area: "transcoding", href: "/transcoding", label: t("transcoding.center.title") },
        });
      } else if (succeeded.size) {
        switch (action) {
          case "delete": feedback("success", "deleted", "The job was removed from history.", jobs[0].id); break;
          case "cancel": feedback("info", "cancelRequested", "Cancellation was requested.", jobs[0].id); break;
          case "retry": feedback("info", "retryAccepted", "The retry was accepted.", jobs[0].id); break;
          case "resetAutomation":
            notifications.notify({
              type: "success",
              message: t("transcoding.center.resetAutomationDone"),
              topicKey: `transcode:${jobs[0].id}`,
              source: { area: "transcoding", href: "/transcoding", label: t("transcoding.center.title") },
            });
            break;
        }
      } else {
        feedback("error", "actionFailed", "The transcoding action failed.", jobs[0].id);
      }
    } finally {
      if (bulk) {
        bulkRunning.current = false;
        setBulkProgress(null);
      }
    }
    if (succeeded.size && action !== "resetAutomation") {
      void refreshJobs(true).then((refreshed) => {
        if (refreshed === false) feedback("warning", "refreshFailed", "The action succeeded, but the job list could not be refreshed.", jobs[0].id);
      });
    }
  }

  return (
    <main className="transcoding-page">
      <section className="panel transcoding-center-panel">
        <header className="transcoding-center-header">
          <div className="transcoding-center-heading">
            <div className="transcoding-center-title-block">
              <div className="transcoding-center-title-row">
                <Activity aria-hidden="true" className="transcoding-center-title-icon" />
                <h2>{t("transcoding.center.title")}</h2>
              </div>
            </div>
            <HardwareLoadStrip activeJobs={activeJobs} capabilities={capabilities} cpuCapacity={cpuCapacity} gpuCapacity={gpuCapacity} t={t} />
          </div>
          <div className="transcoding-center-tabs library-history-range-toggle" role="tablist" aria-label={t("transcoding.center.tabsAria")}>
            <SlidingTogglePill activeKey={tab} className="nav-active-pill library-history-range-pill" />
            <button type="button" role="tab" aria-pressed={tab === "active"} data-toggle-key="active" className={`library-history-range-button${tab === "active" ? " active" : ""}`} onClick={() => setTab("active")}>
              <span className="library-history-range-button-content"><span>{t("transcoding.center.activeTab")}</span><span className="transcoding-center-tab-count">{activeJobs.length}</span></span>
            </button>
            <button type="button" role="tab" aria-pressed={tab === "history"} data-toggle-key="history" className={`library-history-range-button${tab === "history" ? " active" : ""}`} onClick={() => setTab("history")}>
              <span className="library-history-range-button-content"><span>{t("transcoding.center.historyTab")}</span><span className="transcoding-center-tab-count">{historyJobs.filter((job) => job.status !== "queued" && job.status !== "running").length}</span></span>
            </button>
          </div>
        </header>

        <div className="transcoding-center-toolbar">
          <div className={`transcoding-search-field${search ? " has-clear" : ""}`}>
            <Search aria-hidden="true" />
            <SettingsInlineLabelInput
              type="search"
              label={t("transcoding.center.searchFiles")}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            {search ? <button type="button" className="transcoding-search-clear" aria-label={t("transcoding.center.clearSearch")} onClick={() => setSearch("")}><X aria-hidden="true" /></button> : null}
          </div>
          <SettingsInlineLabelSelect label={t("transcoding.center.statusFilter")} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value as StatusFilter)}>
            <option value="all">{t("common.all")}</option>
            {(["running", "queued", "completed", "failed", "canceled"] as JobStatus[]).map((status) => <option key={status} value={status}>{statusLabel(status, t)}</option>)}
          </SettingsInlineLabelSelect>
          <SettingsInlineLabelSelect label={t("transcoding.center.targetFilter")} value={targetFilter} onChange={(event) => setTargetFilter(event.target.value as TargetFilter)}>
            <option value="all">{t("common.all")}</option>
            {PRESET_KEYS.map((profile) => <option key={profile} value={profile}>{t(`transcoding.presets.${profile}`)}</option>)}
          </SettingsInlineLabelSelect>
          <SettingsInlineLabelSelect label={t("transcoding.center.hardwareFilter")} value={hardwareFilter} onChange={(event) => setHardwareFilter(event.target.value as HardwareFilter)}>
            <option value="all">{t("common.all")}</option>
            <option value="hardware">{t("transcoding.hardware")}</option>
            <option value="cpu">{t("transcoding.cpu")}</option>
          </SettingsInlineLabelSelect>
          <TooltipTrigger
            ariaLabel={t("transcoding.center.resetFilters")}
            content={t("transcoding.center.resetFilters")}
            className="icon-button icon-button-borderless icon-button-static transcoding-reset-button"
            pinOnClick={false}
            onClick={resetFilters}
          >
            <History aria-hidden="true" className="nav-icon" size={16} />
          </TooltipTrigger>
        </div>

        {error ? <div className="alert" role="alert">{error}</div> : null}
        {selectedJobs.length > 0 ? (
          <div className="transcoding-bulk-actions" role="group" aria-label={t("transcoding.center.bulkActions")}>
            <span>{t("transcoding.center.selectedJobs", { count: selectedJobs.length })}</span>
            {JOB_ACTIONS.filter((action) => selectedJobs.some((job) => canApplyJobAction(job, action))).map((action) => {
              const Icon = JOB_ACTION_ICONS[action];
              const label = t(`transcoding.center.bulk.${action}`);
              return (
                <button
                  key={action}
                  type="button"
                  className="secondary icon-only-button transcoding-job-action"
                  aria-label={label}
                  title={label}
                  disabled={Boolean(bulkProgress) || !selectedJobs.some((job) => canApplyJobAction(job, action) && !pendingActions.has(job.id))}
                  onClick={() => void applyJobAction(action, selectedJobs, true)}
                >
                  <Icon aria-hidden="true" />
                </button>
              );
            })}
          </div>
        ) : null}
        {bulkProgress ? (
          <div className="transcoding-bulk-actions" role="status">
            <LoaderCircle className="spin" size={16} aria-hidden="true" />
            <span>{t("transcoding.center.bulkProgress", { done: bulkProgress.done, total: bulkProgress.total })}</span>
          </div>
        ) : null}
        <div className="transcoding-table-scroll">
          <table className={`transcoding-job-table is-${tab}`}>
            <colgroup>
              <col className="transcoding-select-column" />
              {columns.map((column) => (
                <col
                  key={column.key}
                  style={{ width: transcodingColumnWidth(column, columnWidthOverrides[column.widthKey]) }}
                />
              ))}
            </colgroup>
            <thead>
              <tr>
                <th scope="col" className="transcoding-select-cell">
                  <input
                    type="checkbox"
                    aria-label={t("transcoding.center.selectVisibleJobs")}
                    checked={allVisibleSelected}
                    disabled={visibleJobs.length === 0}
                    ref={(element) => { if (element) element.indeterminate = selectedJobs.length > 0 && !allVisibleSelected; }}
                    onChange={() => setSelection(allVisibleSelected ? new Set() : new Set(visibleJobs.map((job) => job.id)))}
                  />
                </th>
                {columns.map((column) => (
                  <th
                    key={column.key}
                    aria-sort={isSortableTranscodingColumnKey(column.key) ? ariaSortValue(sortKey === column.key, sortDirection) : undefined}
                    ref={(element) => {
                      headerCellRefs.current[column.key] = element;
                    }}
                    style={{ width: transcodingColumnWidth(column, columnWidthOverrides[column.widthKey]) }}
                  >
                    {isSortableTranscodingColumnKey(column.key) ? (
                      <button type="button" className="column-sort" onClick={() => updateSort(column.key as SortableTranscodingColumnKey)}>
                        <span>{t(column.labelKey)}</span>
                        <span className={`sort-indicator${sortKey === column.key ? " is-active" : ""}`} aria-hidden="true">
                          {sortKey === column.key ? sortIndicator(sortDirection) : ""}
                        </span>
                        {sortKey === column.key ? <span className="sr-only">{t(`sort.${sortDirection}`)}</span> : null}
                      </button>
                    ) : t(column.labelKey)}
                    <button
                      type="button"
                      className="column-resize-handle"
                      aria-label={t("libraryDetail.resizeColumnAria", { column: t(column.labelKey) })}
                      onPointerDown={(event) => beginColumnResize(column.key, event)}
                      onDoubleClick={() => resetColumnWidth(column.widthKey)}
                    />
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {visibleJobs.map((job) => (
                <JobRow
                  key={job.id}
                  job={job}
                  libraryName={libraryMap.get(job.library_id) ?? t("transcoding.center.libraryFallback", { id: job.library_id })}
                  capabilities={capabilities}
                  expanded={expandedJobId === job.id}
                  pending={pendingActions.get(job.id)}
                  selected={selection.has(job.id)}
                  onSelect={() => toggleJobSelection(job.id)}
                  onToggle={() => setExpandedJobId((current) => (current === job.id ? null : job.id))}
                  onAction={(action) => void applyJobAction(action, [job])}
                  t={t}
                />
              ))}
              {visibleJobs.length === 0 ? <tr><td colSpan={TRANSCODING_COLUMNS.length + 1}><div className="transcoding-empty-state"><HardDrive aria-hidden="true" /><strong>{tab === "active" ? t("transcoding.center.noActiveJobs") : t("transcoding.center.noHistory")}</strong><span>{t("transcoding.center.noJobsHint")}</span></div></td></tr> : null}
            </tbody>
          </table>
        </div>
      </section>

      {capabilitiesError ? <p className="field-hint transcoding-capabilities-note"><CircleAlert aria-hidden="true" />{t("transcoding.center.capabilitiesUnavailable")}: {capabilitiesError}</p> : null}
    </main>
  );
}
