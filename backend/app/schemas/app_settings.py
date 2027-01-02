from enum import Enum
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, StringConstraints


SCAN_WORKER_COUNT_MIN = 1
SCAN_WORKER_COUNT_MAX = 16
PARALLEL_SCAN_JOB_COUNT_MIN = 1
PARALLEL_SCAN_JOB_COUNT_MAX = 8
COMPARISON_SCATTER_POINT_LIMIT_MIN = 1
COMPARISON_SCATTER_POINT_LIMIT_MAX = 500000
DEFAULT_COMPARISON_SCATTER_POINT_LIMIT = 5000
DUPLICATE_DURATION_TOLERANCE_MIN = 0
DUPLICATE_DURATION_TOLERANCE_MAX = 300
DEFAULT_DUPLICATE_DURATION_TOLERANCE_SECONDS = 10


class ResolutionCategory(BaseModel):
    id: str
    label: str
    min_width: int = Field(ge=0)
    min_height: int = Field(ge=0)


class FeatureFlagsRead(BaseModel):
    hide_automatic_update_reminders: bool = False
    show_analyzed_files_csv_export: bool = False
    show_full_width_app_shell: bool = False
    hide_quality_score_meter: bool = False
    show_music_quality_score: bool = False
    unlimited_panel_size: bool = False
    in_depth_dolby_vision_profiles: bool = False
    show_all_playbacks_when_unstacked: bool = False


class FeatureFlagsUpdate(BaseModel):
    hide_automatic_update_reminders: bool | None = None
    show_analyzed_files_csv_export: bool | None = None
    show_full_width_app_shell: bool | None = None
    hide_quality_score_meter: bool | None = None
    show_music_quality_score: bool | None = None
    unlimited_panel_size: bool | None = None
    in_depth_dolby_vision_profiles: bool | None = None
    show_all_playbacks_when_unstacked: bool | None = None


class ScanPerformanceRead(BaseModel):
    scan_worker_count: int = Field(default=4, ge=SCAN_WORKER_COUNT_MIN, le=SCAN_WORKER_COUNT_MAX)
    parallel_scan_jobs: int = Field(default=2, ge=PARALLEL_SCAN_JOB_COUNT_MIN, le=PARALLEL_SCAN_JOB_COUNT_MAX)
    comparison_scatter_point_limit: int = Field(
        default=DEFAULT_COMPARISON_SCATTER_POINT_LIMIT,
        ge=COMPARISON_SCATTER_POINT_LIMIT_MIN,
        le=COMPARISON_SCATTER_POINT_LIMIT_MAX,
    )


class ScanPerformanceUpdate(BaseModel):
    scan_worker_count: int | None = Field(default=None, ge=SCAN_WORKER_COUNT_MIN, le=SCAN_WORKER_COUNT_MAX)
    parallel_scan_jobs: int | None = Field(default=None, ge=PARALLEL_SCAN_JOB_COUNT_MIN, le=PARALLEL_SCAN_JOB_COUNT_MAX)
    comparison_scatter_point_limit: int | None = Field(
        default=None,
        ge=COMPARISON_SCATTER_POINT_LIMIT_MIN,
        le=COMPARISON_SCATTER_POINT_LIMIT_MAX,
    )


def _replacement_trash_directory(value: str) -> str:
    value = value.strip()
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (
        not value or value.startswith(".") or value.endswith(".")
        or any(char in '/\\:<>|"?*' or ord(char) < 32 for char in value)
        or value.split(".", 1)[0].upper() in reserved
    ):
        raise ValueError("Enter a single directory name for the replacement trash")
    return value


ReplacementTrashDirectory = Annotated[str, Field(min_length=1, max_length=120), AfterValidator(_replacement_trash_directory)]


GpuParallelOverrides = dict[str, dict[str, Annotated[int, Field(ge=1, le=20)]]]


AcceleratorNames = dict[str, Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]]


class TranscodingSettingsRead(BaseModel):
    execution_mode: Literal["hardware_required", "hardware_preferred", "cpu_only"] = "hardware_required"
    cpu_budget_percent: int = Field(default=90, ge=1, le=100)
    cpu_parallel_jobs: Literal["auto"] | int = Field(default="auto")
    accelerator_names: AcceleratorNames = Field(default_factory=dict)
    gpu_parallel_overrides: GpuParallelOverrides = Field(default_factory=dict)
    gpu_parallel_jobs_per_device: int = Field(default=1, ge=1, le=8)
    default_output_mode: Literal["transcode_output", "same_directory", "replace_original"] = "transcode_output"
    on_error: Literal["continue", "stop_queue"] = "continue"
    retry_count: int = Field(default=0, ge=0, le=5)
    existing_output: Literal["fail", "skip"] = "fail"
    resume_interrupted_jobs: bool = True
    remove_partial_output: bool = True
    replacement_trash_enabled: bool = False
    replacement_trash_directory: ReplacementTrashDirectory = "Replaced Originals"
    replacement_trash_max_files: int = Field(default=0, ge=0)
    replacement_trash_max_gib: float = Field(default=0, ge=0, le=1_000_000)
    automation_trigger: Literal["scan", "manual", "interval"] = "scan"
    automation_interval_minutes: int = Field(default=60, ge=5, le=10080)


class TranscodingSettingsUpdate(BaseModel):
    execution_mode: Literal["hardware_required", "hardware_preferred", "cpu_only"] | None = None
    cpu_budget_percent: int | None = Field(default=None, ge=1, le=100)
    cpu_parallel_jobs: Literal["auto"] | Annotated[int, Field(ge=1, le=64)] | None = None
    accelerator_names: AcceleratorNames | None = None
    gpu_parallel_overrides: GpuParallelOverrides | None = None
    gpu_parallel_jobs_per_device: int | None = Field(default=None, ge=1, le=8)
    default_output_mode: Literal["transcode_output", "same_directory", "replace_original"] | None = None
    on_error: Literal["continue", "stop_queue"] | None = None
    retry_count: int | None = Field(default=None, ge=0, le=5)
    existing_output: Literal["fail", "skip"] | None = None
    resume_interrupted_jobs: bool | None = None
    remove_partial_output: bool | None = None
    replacement_trash_enabled: bool | None = None
    replacement_trash_directory: ReplacementTrashDirectory | None = None
    replacement_trash_max_files: int | None = Field(default=None, ge=0)
    replacement_trash_max_gib: float | None = Field(default=None, ge=0, le=1_000_000)
    automation_trigger: Literal["scan", "manual", "interval"] | None = None
    automation_interval_minutes: int | None = Field(default=None, ge=5, le=10080)


InterfaceLanguage = Literal["en", "de", "es", "uk"]


class NotificationSettings(BaseModel):
    palette: Literal["medialyze", "soft", "contrast"] = "medialyze"
    style: Literal["outline", "rail", "tint"] = "outline"
    duration_seconds: float = Field(default=2.5, ge=1, le=10, multiple_of=0.5)
    grouping: Literal["off", "topic", "type", "both"] = "topic"


class NotificationSettingsUpdate(BaseModel):
    palette: Literal["medialyze", "soft", "contrast"] | None = None
    style: Literal["outline", "rail", "tint"] | None = None
    duration_seconds: float | None = Field(default=None, ge=1, le=10, multiple_of=0.5)
    grouping: Literal["off", "topic", "type", "both"] | None = None


class UiPreferencesRead(BaseModel):
    interface_language: InterfaceLanguage = "en"
    color_theme: Literal["system", "light", "dark"] = "system"
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)


class UiPreferencesUpdate(BaseModel):
    interface_language: InterfaceLanguage | None = None
    color_theme: Literal["system", "light", "dark"] | None = None
    notifications: NotificationSettingsUpdate | None = None


class TelemetrySettingsRead(BaseModel):
    mode: Literal["none", "initialized", "off", "minimal", "enabled"] = "none"
    environment_disabled: bool = False
    installation_id: str | None = None
    installation_id_suffix: str | None = None
    last_sent_at: datetime | None = None
    last_sent_app_version: str | None = None
    last_user_visible_payload: dict | None = None


class TelemetrySettingsUpdate(BaseModel):
    mode: Literal["off", "minimal", "enabled"] | None = None


class HistoryRetentionBucketRead(BaseModel):
    days: int = Field(default=0, ge=0)
    storage_limit_gb: float = Field(default=0.0, ge=0.0)


class HistoryRetentionBucketUpdate(BaseModel):
    days: int | None = Field(default=None, ge=0)
    storage_limit_gb: float | None = Field(default=None, ge=0.0)


class HistoryRetentionRead(BaseModel):
    notification_history_days: int = Field(default=30, ge=0, le=36500)
    file_history: HistoryRetentionBucketRead = Field(default_factory=lambda: HistoryRetentionBucketRead(days=30))
    library_history: HistoryRetentionBucketRead = Field(default_factory=lambda: HistoryRetentionBucketRead(days=365))
    scan_history: HistoryRetentionBucketRead = Field(default_factory=lambda: HistoryRetentionBucketRead(days=30))
    transcode_history: HistoryRetentionBucketRead = Field(default_factory=lambda: HistoryRetentionBucketRead(days=90))


class HistoryRetentionUpdate(BaseModel):
    notification_history_days: int | None = Field(default=None, ge=0, le=36500)
    file_history: HistoryRetentionBucketUpdate | None = None
    library_history: HistoryRetentionBucketUpdate | None = None
    scan_history: HistoryRetentionBucketUpdate | None = None
    transcode_history: HistoryRetentionBucketUpdate | None = None


class ShowSeasonRecognitionMode(str, Enum):
    folder_depth = "folder_depth"
    regex = "regex"


class ShowSeasonPatternSettings(BaseModel):
    recognition_mode: ShowSeasonRecognitionMode = ShowSeasonRecognitionMode.folder_depth
    series_folder_depth: int = Field(default=1, ge=1, le=16)
    season_folder_depth: int = Field(default=2, ge=1, le=16)
    series_folder_regexes: list[str] = Field(default_factory=list)
    season_folder_regexes: list[str] = Field(default_factory=list)
    episode_file_regexes: list[str] = Field(default_factory=list)


class ShowSeasonPatternSettingsUpdate(BaseModel):
    recognition_mode: ShowSeasonRecognitionMode | None = None
    series_folder_depth: int | None = Field(default=None, ge=1, le=16)
    season_folder_depth: int | None = Field(default=None, ge=1, le=16)
    series_folder_regexes: list[str] | None = None
    season_folder_regexes: list[str] | None = None
    episode_file_regexes: list[str] | None = None


class DuplicateMatchingSettings(BaseModel):
    duration_tolerance_seconds: int = Field(
        default=DEFAULT_DUPLICATE_DURATION_TOLERANCE_SECONDS,
        ge=DUPLICATE_DURATION_TOLERANCE_MIN,
        le=DUPLICATE_DURATION_TOLERANCE_MAX,
    )
    user_filename_suffix_regexes: list[str] = Field(default_factory=list)
    default_filename_suffix_regexes: list[str] = Field(default_factory=list)
    effective_filename_suffix_regexes: list[str] = Field(default_factory=list)


class DuplicateMatchingSettingsUpdate(BaseModel):
    duration_tolerance_seconds: int | None = Field(
        default=None,
        ge=DUPLICATE_DURATION_TOLERANCE_MIN,
        le=DUPLICATE_DURATION_TOLERANCE_MAX,
    )
    user_filename_suffix_regexes: list[str] | None = None
    default_filename_suffix_regexes: list[str] | None = None


class BonusContentPatternSettings(BaseModel):
    user_folder_patterns: list[str] = Field(default_factory=list)
    default_folder_patterns: list[str] = Field(default_factory=list)
    effective_folder_patterns: list[str] = Field(default_factory=list)
    user_file_patterns: list[str] = Field(default_factory=list)
    default_file_patterns: list[str] = Field(default_factory=list)
    effective_file_patterns: list[str] = Field(default_factory=list)


class BonusContentPatternSettingsUpdate(BaseModel):
    user_folder_patterns: list[str] | None = None
    default_folder_patterns: list[str] | None = None
    user_file_patterns: list[str] | None = None
    default_file_patterns: list[str] | None = None


class PatternRecognitionSettings(BaseModel):
    analyze_bonus_content: bool = True
    duplicate_matching: DuplicateMatchingSettings = Field(default_factory=DuplicateMatchingSettings)
    show_season_patterns: ShowSeasonPatternSettings = Field(default_factory=ShowSeasonPatternSettings)
    bonus_content: BonusContentPatternSettings = Field(default_factory=BonusContentPatternSettings)


class PatternRecognitionSettingsUpdate(BaseModel):
    analyze_bonus_content: bool | None = None
    duplicate_matching: DuplicateMatchingSettingsUpdate | None = None
    show_season_patterns: ShowSeasonPatternSettingsUpdate | None = None
    bonus_content: BonusContentPatternSettingsUpdate | None = None


class AppSettingsRead(BaseModel):
    ignore_patterns: list[str] = Field(default_factory=list)
    user_ignore_patterns: list[str] = Field(default_factory=list)
    default_ignore_patterns: list[str] = Field(default_factory=list)
    pattern_recognition: PatternRecognitionSettings = Field(default_factory=PatternRecognitionSettings)
    resolution_categories: list[ResolutionCategory] = Field(default_factory=list)
    feature_flags: FeatureFlagsRead = Field(default_factory=FeatureFlagsRead)
    scan_performance: ScanPerformanceRead = Field(default_factory=ScanPerformanceRead)
    transcoding: TranscodingSettingsRead = Field(default_factory=TranscodingSettingsRead)
    ui_preferences: UiPreferencesRead = Field(default_factory=UiPreferencesRead)
    telemetry: TelemetrySettingsRead = Field(default_factory=TelemetrySettingsRead)
    history_retention: HistoryRetentionRead = Field(default_factory=HistoryRetentionRead)


class AppSettingsUpdate(BaseModel):
    ignore_patterns: list[str] | None = None
    user_ignore_patterns: list[str] | None = None
    default_ignore_patterns: list[str] | None = None
    pattern_recognition: PatternRecognitionSettingsUpdate | None = None
    resolution_categories: list[ResolutionCategory] | None = None
    feature_flags: FeatureFlagsUpdate | None = None
    scan_performance: ScanPerformanceUpdate | None = None
    transcoding: TranscodingSettingsUpdate | None = None
    ui_preferences: UiPreferencesUpdate | None = None
    telemetry: TelemetrySettingsUpdate | None = None
    history_retention: HistoryRetentionUpdate | None = None
