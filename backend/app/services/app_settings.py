from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from backend.app.core.config import Settings, get_settings
from backend.app.models.entities import AppSetting, Library, MediaFile, QualityProfileDefinition
from backend.app.schemas.app_settings import (
    AppSettingsRead,
    AppSettingsUpdate,
    DuplicateMatchingSettings,
    FeatureFlagsRead,
    HistoryRetentionBucketRead,
    HistoryRetentionRead,
    PatternRecognitionSettings,
    ResolutionCategory,
    ScanPerformanceRead,
    TranscodingSettingsRead,
    TelemetrySettingsRead,
    UiPreferencesRead,
    NotificationSettings,
)
from backend.app.services.pattern_recognition import (
    default_pattern_recognition_settings,
    merge_pattern_lists,
    normalize_pattern_list,
    validate_pattern_recognition_settings,
)
from backend.app.services.quality import normalize_quality_profile
from backend.app.services.quality_profiles import media_type_for_library_type
from backend.app.services.resolution_categories import (
    ResolutionCategoryUpdateResult,
    default_resolution_categories,
    normalize_resolution_categories,
    resolve_resolution_category_fallback,
)
from backend.app.utils.glob_patterns import normalize_ignore_patterns

APP_SETTINGS_KEY = "global"
BUILT_IN_DEFAULT_IGNORE_PATTERNS: tuple[str, ...] = (
    "*/.DS_Store",
    "*/._*",
    "*/@eaDir/*",
    "*/#recycle/*",
    "*/.deletedByTMM/*",
    "*/.recycle/*",
    "*/Thumbs.db",
    "*/Desktop.ini",
    "*/$RECYCLE.BIN/*",
    "*/.thumbnails/*",
    "*.part",
    "*.tmp",
    "*.temp",
    "*_temp.mp4",
    "*thumbs.db",
)


def _seeded_default_ignore_patterns(settings: Settings) -> list[str]:
    if settings.disable_default_ignore_patterns:
        return []
    return list(BUILT_IN_DEFAULT_IGNORE_PATTERNS)


def _merge_ignore_patterns(*pattern_groups: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()

    for group in pattern_groups:
        for pattern in group:
            if pattern in seen:
                continue
            merged.append(pattern)
            seen.add(pattern)

    return merged


def _default_feature_flags(settings: Settings) -> FeatureFlagsRead:
    return FeatureFlagsRead(show_full_width_app_shell=settings.is_desktop)


def _default_scan_performance(settings: Settings) -> ScanPerformanceRead:
    return ScanPerformanceRead(
        scan_worker_count=settings.ffprobe_worker_count,
        parallel_scan_jobs=settings.scan_runtime_worker_count,
        comparison_scatter_point_limit=ScanPerformanceRead.model_fields["comparison_scatter_point_limit"].default,
    )


def _default_transcoding_settings() -> TranscodingSettingsRead:
    return TranscodingSettingsRead()


def _default_history_retention() -> HistoryRetentionRead:
    return HistoryRetentionRead()


def _default_ui_preferences() -> UiPreferencesRead:
    return UiPreferencesRead()


def _default_telemetry(settings: Settings) -> TelemetrySettingsRead:
    return TelemetrySettingsRead(
        mode="off" if settings.telemetry_disabled else "none",
        environment_disabled=settings.telemetry_disabled,
    )


def _deserialize_pattern_recognition(payload: Any) -> PatternRecognitionSettings:
    candidate = payload if isinstance(payload, dict) else {}
    defaults = default_pattern_recognition_settings()
    show_candidate = candidate.get("show_season_patterns")
    show_payload = show_candidate if isinstance(show_candidate, dict) else {}
    bonus_candidate = candidate.get("bonus_content")
    bonus_payload = bonus_candidate if isinstance(bonus_candidate, dict) else {}
    duplicate_candidate = candidate.get("duplicate_matching")
    duplicate_payload = duplicate_candidate if isinstance(duplicate_candidate, dict) else {}

    user_folder_patterns = normalize_pattern_list(bonus_payload.get("user_folder_patterns"))
    default_folder_patterns = normalize_pattern_list(
        bonus_payload.get("default_folder_patterns")
        if isinstance(bonus_payload.get("default_folder_patterns"), list)
        else defaults.bonus_content.default_folder_patterns
    )
    user_filename_suffix_regexes = normalize_pattern_list(duplicate_payload.get("user_filename_suffix_regexes"))
    default_filename_suffix_regexes = normalize_pattern_list(
        duplicate_payload.get("default_filename_suffix_regexes")
        if isinstance(duplicate_payload.get("default_filename_suffix_regexes"), list)
        else defaults.duplicate_matching.default_filename_suffix_regexes
    )
    try:
        duration_tolerance_seconds = int(
            duplicate_payload.get(
                "duration_tolerance_seconds",
                defaults.duplicate_matching.duration_tolerance_seconds,
            )
        )
    except (TypeError, ValueError):
        duration_tolerance_seconds = defaults.duplicate_matching.duration_tolerance_seconds
    result = PatternRecognitionSettings(
        analyze_bonus_content=True,
        duplicate_matching=DuplicateMatchingSettings(
            duration_tolerance_seconds=duration_tolerance_seconds,
            user_filename_suffix_regexes=user_filename_suffix_regexes,
            default_filename_suffix_regexes=default_filename_suffix_regexes,
            effective_filename_suffix_regexes=merge_pattern_lists(
                user_filename_suffix_regexes,
                default_filename_suffix_regexes,
            ),
        ),
        show_season_patterns={
            "recognition_mode": show_payload.get("recognition_mode")
            if isinstance(show_payload.get("recognition_mode"), str)
            else defaults.show_season_patterns.recognition_mode,
            "series_folder_depth": int(
                show_payload.get("series_folder_depth", defaults.show_season_patterns.series_folder_depth)
            ),
            "season_folder_depth": int(
                show_payload.get("season_folder_depth", defaults.show_season_patterns.season_folder_depth)
            ),
            "series_folder_regexes": normalize_pattern_list(
                show_payload.get("series_folder_regexes")
                if isinstance(show_payload.get("series_folder_regexes"), list)
                else defaults.show_season_patterns.series_folder_regexes
            ),
            "season_folder_regexes": normalize_pattern_list(
                show_payload.get("season_folder_regexes")
                if isinstance(show_payload.get("season_folder_regexes"), list)
                else defaults.show_season_patterns.season_folder_regexes
            ),
            "episode_file_regexes": normalize_pattern_list(
                show_payload.get("episode_file_regexes")
                if isinstance(show_payload.get("episode_file_regexes"), list)
                else defaults.show_season_patterns.episode_file_regexes
            ),
        },
        bonus_content={
            "user_folder_patterns": user_folder_patterns,
            "default_folder_patterns": default_folder_patterns,
            "effective_folder_patterns": merge_pattern_lists(user_folder_patterns, default_folder_patterns),
            "user_file_patterns": [],
            "default_file_patterns": [],
            "effective_file_patterns": [],
        },
    )
    validate_pattern_recognition_settings(result)
    return result


def _deserialize_feature_flags(payload: Any, settings: Settings) -> FeatureFlagsRead:
    candidate = payload if isinstance(payload, dict) else {}
    defaults = _default_feature_flags(settings)
    if "hide_automatic_update_reminders" in candidate:
        hide_automatic_update_reminders = bool(candidate["hide_automatic_update_reminders"])
    elif "show_automatic_update_reminders" in candidate:
        hide_automatic_update_reminders = not bool(candidate["show_automatic_update_reminders"])
    else:
        hide_automatic_update_reminders = defaults.hide_automatic_update_reminders
    return FeatureFlagsRead(
        hide_automatic_update_reminders=hide_automatic_update_reminders,
        show_analyzed_files_csv_export=bool(
            candidate.get("show_analyzed_files_csv_export", defaults.show_analyzed_files_csv_export)
        ),
        show_full_width_app_shell=bool(candidate.get("show_full_width_app_shell", defaults.show_full_width_app_shell)),
        hide_quality_score_meter=bool(candidate.get("hide_quality_score_meter", defaults.hide_quality_score_meter)),
        show_music_quality_score=bool(candidate.get("show_music_quality_score", defaults.show_music_quality_score)),
        unlimited_panel_size=bool(candidate.get("unlimited_panel_size", defaults.unlimited_panel_size)),
        in_depth_dolby_vision_profiles=bool(
            candidate.get(
                "in_depth_dolby_vision_profiles",
                defaults.in_depth_dolby_vision_profiles,
            )
        ),
        show_all_playbacks_when_unstacked=bool(
            candidate.get(
                "show_all_playbacks_when_unstacked",
                defaults.show_all_playbacks_when_unstacked,
            )
        ),
    )


def _deserialize_scan_performance(payload: Any, settings: Settings) -> ScanPerformanceRead:
    candidate = payload if isinstance(payload, dict) else {}
    defaults = _default_scan_performance(settings)
    return ScanPerformanceRead(
        scan_worker_count=int(candidate.get("scan_worker_count", defaults.scan_worker_count)),
        parallel_scan_jobs=int(candidate.get("parallel_scan_jobs", defaults.parallel_scan_jobs)),
        comparison_scatter_point_limit=int(
            candidate.get("comparison_scatter_point_limit", defaults.comparison_scatter_point_limit)
        ),
    )


def _deserialize_transcoding_settings(payload: Any) -> TranscodingSettingsRead:
    candidate = payload if isinstance(payload, dict) else {}
    defaults = _default_transcoding_settings()
    raw_cpu_jobs = candidate.get("cpu_parallel_jobs", defaults.cpu_parallel_jobs)
    if raw_cpu_jobs != "auto":
        try:
            raw_cpu_jobs = int(raw_cpu_jobs)
        except (TypeError, ValueError):
            raw_cpu_jobs = defaults.cpu_parallel_jobs
    return TranscodingSettingsRead(
        execution_mode=candidate.get("execution_mode", defaults.execution_mode),
        cpu_budget_percent=int(candidate.get("cpu_budget_percent", defaults.cpu_budget_percent)),
        cpu_parallel_jobs=raw_cpu_jobs,
        accelerator_names=candidate.get("accelerator_names", {}),
        gpu_parallel_overrides=candidate.get("gpu_parallel_overrides", {}),
        gpu_parallel_jobs_per_device=int(
            candidate.get("gpu_parallel_jobs_per_device", defaults.gpu_parallel_jobs_per_device)
        ),
        default_output_mode=candidate.get("default_output_mode", defaults.default_output_mode),
        on_error=candidate.get("on_error", defaults.on_error),
        retry_count=int(candidate.get("retry_count", defaults.retry_count)),
        existing_output=candidate.get("existing_output", defaults.existing_output),
        resume_interrupted_jobs=bool(candidate.get("resume_interrupted_jobs", defaults.resume_interrupted_jobs)),
        remove_partial_output=bool(candidate.get("remove_partial_output", defaults.remove_partial_output)),
        replacement_trash_enabled=candidate.get("replacement_trash_enabled", defaults.replacement_trash_enabled),
        replacement_trash_directory=candidate.get("replacement_trash_directory", defaults.replacement_trash_directory),
        replacement_trash_max_files=candidate.get("replacement_trash_max_files", defaults.replacement_trash_max_files),
        replacement_trash_max_gib=candidate.get("replacement_trash_max_gib", defaults.replacement_trash_max_gib),
        automation_trigger=candidate.get("automation_trigger", defaults.automation_trigger),
        automation_interval_minutes=candidate.get("automation_interval_minutes", defaults.automation_interval_minutes),
    )


def _deserialize_history_retention_bucket(
    payload: Any,
    defaults: HistoryRetentionBucketRead,
) -> HistoryRetentionBucketRead:
    candidate = payload if isinstance(payload, dict) else {}
    return HistoryRetentionBucketRead(
        days=int(candidate.get("days", defaults.days)),
        storage_limit_gb=float(candidate.get("storage_limit_gb", defaults.storage_limit_gb)),
    )


def _deserialize_history_retention(payload: Any) -> HistoryRetentionRead:
    candidate = payload if isinstance(payload, dict) else {}
    defaults = _default_history_retention()
    return HistoryRetentionRead(
        notification_history_days=candidate.get("notification_history_days", defaults.notification_history_days),
        file_history=_deserialize_history_retention_bucket(candidate.get("file_history"), defaults.file_history),
        library_history=_deserialize_history_retention_bucket(candidate.get("library_history"), defaults.library_history),
        scan_history=_deserialize_history_retention_bucket(candidate.get("scan_history"), defaults.scan_history),
        transcode_history=_deserialize_history_retention_bucket(
            candidate.get("transcode_history"), defaults.transcode_history
        ),
    )


def _deserialize_ui_preferences(payload: Any) -> UiPreferencesRead:
    candidate = payload if isinstance(payload, dict) else {}
    language = candidate.get("interface_language")
    color_theme = candidate.get("color_theme")
    try:
        notifications = NotificationSettings.model_validate(candidate.get("notifications") or {})
    except ValueError:
        notifications = NotificationSettings()
    return UiPreferencesRead(
        notifications=notifications,
        interface_language=language if language in ("en", "de", "es", "uk") else "en",
        color_theme=color_theme if color_theme in ("system", "light", "dark") else "system",
    )


def _deserialize_telemetry(payload: Any, settings: Settings) -> TelemetrySettingsRead:
    candidate = payload if isinstance(payload, dict) else {}
    mode = candidate.get("mode")
    if mode not in ("none", "initialized", "off", "minimal", "enabled"):
        mode = "none"
    installation_id = candidate.get("installation_id")
    installation_id_suffix = installation_id[-8:] if isinstance(installation_id, str) and installation_id else None
    last_sent_at = candidate.get("last_sent_at")
    if isinstance(last_sent_at, str):
        try:
            last_sent_at = datetime.fromisoformat(last_sent_at.replace("Z", "+00:00"))
        except ValueError:
            last_sent_at = None
    elif not isinstance(last_sent_at, datetime):
        last_sent_at = None
    last_sent_app_version = candidate.get("last_sent_app_version")
    if not isinstance(last_sent_app_version, str) or not last_sent_app_version:
        last_sent_app_version = None
    last_payload = candidate.get("last_user_visible_payload")
    if not isinstance(last_payload, dict):
        last_payload = None
    if settings.telemetry_disabled:
        return TelemetrySettingsRead(
            mode="off",
            environment_disabled=True,
            installation_id=installation_id if isinstance(installation_id, str) and installation_id else None,
            installation_id_suffix=installation_id_suffix,
            last_sent_at=last_sent_at,
            last_sent_app_version=last_sent_app_version,
            last_user_visible_payload=last_payload,
        )
    return TelemetrySettingsRead(
        mode=mode,
        environment_disabled=False,
        installation_id=installation_id if isinstance(installation_id, str) and installation_id else None,
        installation_id_suffix=installation_id_suffix,
        last_sent_at=last_sent_at,
        last_sent_app_version=last_sent_app_version,
        last_user_visible_payload=last_payload,
    )


def _deserialize_app_settings(value: Any, settings: Settings) -> AppSettingsRead:
    payload = value if isinstance(value, dict) else {}
    user_ignore_patterns = payload.get("user_ignore_patterns")
    default_ignore_patterns = payload.get("default_ignore_patterns")
    legacy_ignore_patterns = payload.get("ignore_patterns")

    if isinstance(user_ignore_patterns, list) or isinstance(default_ignore_patterns, list):
        normalized_user = normalize_ignore_patterns(user_ignore_patterns if isinstance(user_ignore_patterns, list) else [])
        normalized_default = normalize_ignore_patterns(
            default_ignore_patterns if isinstance(default_ignore_patterns, list) else []
        )
    elif isinstance(legacy_ignore_patterns, list):
        normalized_user = normalize_ignore_patterns(legacy_ignore_patterns)
        normalized_default = []
    else:
        normalized_user = []
        normalized_default = _seeded_default_ignore_patterns(settings)
    feature_flags = _deserialize_feature_flags(payload.get("feature_flags"), settings)
    scan_performance = _deserialize_scan_performance(payload.get("scan_performance"), settings)
    transcoding = _deserialize_transcoding_settings(payload.get("transcoding"))
    ui_preferences = _deserialize_ui_preferences(payload.get("ui_preferences"))
    telemetry = _deserialize_telemetry(payload.get("telemetry"), settings)
    history_retention = _deserialize_history_retention(payload.get("history_retention"))
    pattern_recognition = _deserialize_pattern_recognition(payload.get("pattern_recognition"))
    resolution_categories_payload = payload.get("resolution_categories")
    normalized_resolution_categories = normalize_resolution_categories(
        resolution_categories_payload if isinstance(resolution_categories_payload, list) else None
    ).categories

    return AppSettingsRead(
        ignore_patterns=_merge_ignore_patterns(normalized_user, normalized_default),
        user_ignore_patterns=normalized_user,
        default_ignore_patterns=normalized_default,
        pattern_recognition=pattern_recognition,
        resolution_categories=normalized_resolution_categories,
        feature_flags=feature_flags,
        scan_performance=scan_performance,
        transcoding=transcoding,
        ui_preferences=ui_preferences,
        telemetry=telemetry,
        history_retention=history_retention,
    )


def get_app_settings(db: Session, settings: Settings | None = None) -> AppSettingsRead:
    resolved_settings = settings or get_settings()
    setting = db.get(AppSetting, APP_SETTINGS_KEY)
    if setting is None:
        return AppSettingsRead(
            ignore_patterns=_seeded_default_ignore_patterns(resolved_settings),
            user_ignore_patterns=[],
            default_ignore_patterns=_seeded_default_ignore_patterns(resolved_settings),
            pattern_recognition=default_pattern_recognition_settings(),
            resolution_categories=default_resolution_categories(),
            feature_flags=_default_feature_flags(resolved_settings),
            scan_performance=_default_scan_performance(resolved_settings),
            transcoding=_default_transcoding_settings(),
            ui_preferences=_default_ui_preferences(),
            telemetry=_default_telemetry(resolved_settings),
            history_retention=_default_history_retention(),
        )
    return _deserialize_app_settings(setting.value, resolved_settings)


def _update_libraries_for_resolution_categories(
    db: Session,
    categories: list[ResolutionCategory],
    current_categories: list[ResolutionCategory],
) -> list[int]:
    affected_library_ids: list[int] = []
    current_ids = {item.id for item in current_categories}
    next_ids = {item.id for item in categories}
    removed_ids = current_ids - next_ids

    for library in db.scalars(select(Library).order_by(Library.id.asc())).all():
        current_profile = normalize_quality_profile(library.quality_profile, current_categories)
        next_profile = normalize_quality_profile(current_profile, categories)
        if removed_ids:
            for key in ("minimum", "ideal"):
                next_profile["resolution"][key] = resolve_resolution_category_fallback(
                    str(current_profile["resolution"][key]),
                    categories,
                )
        if current_profile != next_profile or library.quality_profile != next_profile:
            library.quality_profile = next_profile
            affected_library_ids.append(library.id)

    for profile in db.scalars(select(QualityProfileDefinition).order_by(QualityProfileDefinition.id.asc())).all():
        current_profile = normalize_quality_profile(profile.profile, current_categories)
        next_profile = normalize_quality_profile(current_profile, categories)
        if removed_ids and "resolution" in next_profile:
            for key in ("minimum", "ideal"):
                next_profile["resolution"][key] = resolve_resolution_category_fallback(
                    str(current_profile["resolution"][key]),
                    categories,
                )
        if current_profile != next_profile or profile.profile != next_profile:
            profile.profile = next_profile
            affected_library_ids.extend(
                library.id
                for library in db.scalars(select(Library).where(Library.quality_profile_id == profile.id)).all()
            )
            if profile.is_default:
                affected_library_ids.extend(
                    library.id
                    for library in db.scalars(select(Library).order_by(Library.id.asc())).all()
                    if library.quality_profile_id is None and media_type_for_library_type(library.type) == profile.media_type
                )

    return sorted(set(affected_library_ids))


def update_app_settings(
    db: Session,
    payload: AppSettingsUpdate,
    settings: Settings | None = None,
    *,
    include_effects: bool = False,
) -> AppSettingsRead | tuple[AppSettingsRead, list[int]]:
    current = get_app_settings(db, settings)
    setting = db.get(AppSetting, APP_SETTINGS_KEY)
    existing_value = setting.value if setting is not None and isinstance(setting.value, dict) else {}
    existing_telemetry = existing_value.get("telemetry") if isinstance(existing_value.get("telemetry"), dict) else {}

    update_user_patterns = payload.user_ignore_patterns is not None
    update_default_patterns = payload.default_ignore_patterns is not None
    use_legacy_ignore_patterns = (
        not update_user_patterns and not update_default_patterns and payload.ignore_patterns is not None
    )

    next_user_ignore_patterns = (
        normalize_ignore_patterns(payload.user_ignore_patterns)
        if update_user_patterns
        else normalize_ignore_patterns(payload.ignore_patterns)
        if use_legacy_ignore_patterns
        else current.user_ignore_patterns
    )
    next_default_ignore_patterns = (
        normalize_ignore_patterns(payload.default_ignore_patterns)
        if update_default_patterns
        else current.default_ignore_patterns
    )
    resolution_update: ResolutionCategoryUpdateResult
    if payload.resolution_categories is not None:
        resolution_update = normalize_resolution_categories(
            payload.resolution_categories,
            existing_categories=current.resolution_categories,
        )
        next_resolution_categories = resolution_update.categories
    else:
        resolution_update = ResolutionCategoryUpdateResult(
            categories=current.resolution_categories,
            changed=False,
            logic_changed=False,
            removed_ids=set(),
        )
        next_resolution_categories = current.resolution_categories
    next_feature_flags = current.feature_flags.model_copy(
        update=payload.feature_flags.model_dump(exclude_none=True) if payload.feature_flags is not None else {}
    )
    next_scan_performance = current.scan_performance.model_copy(
        update=payload.scan_performance.model_dump(exclude_none=True) if payload.scan_performance is not None else {}
    )
    next_transcoding = current.transcoding.model_copy(
        update=payload.transcoding.model_dump(exclude_none=True) if payload.transcoding is not None else {}
    )
    ui_updates = (
        payload.ui_preferences.model_dump(exclude_unset=True, exclude_none=True)
        if payload.ui_preferences is not None else {}
    )
    if "notifications" in ui_updates:
        ui_updates["notifications"] = {
            **current.ui_preferences.notifications.model_dump(),
            **ui_updates["notifications"],
        }
    next_ui_preferences = UiPreferencesRead.model_validate({
        **current.ui_preferences.model_dump(),
        **ui_updates,
    })
    next_telemetry = current.telemetry.model_copy(
        update=payload.telemetry.model_dump(exclude_none=True) if payload.telemetry is not None else {}
    )
    if (settings or get_settings()).telemetry_disabled:
        next_telemetry = next_telemetry.model_copy(update={"mode": "off", "environment_disabled": True})
    installation_id = existing_telemetry.get("installation_id")
    if next_telemetry.mode in ("minimal", "enabled") and not installation_id:
        installation_id = str(uuid4())
    next_pattern_recognition = current.pattern_recognition.model_copy(deep=True)
    if payload.pattern_recognition is not None:
        pattern_payload = payload.pattern_recognition
        if pattern_payload.duplicate_matching is not None:
            duplicate_updates = pattern_payload.duplicate_matching.model_dump(exclude_none=True)
            next_duplicate_matching = next_pattern_recognition.duplicate_matching.model_copy(update=duplicate_updates)
            next_duplicate_matching.user_filename_suffix_regexes = normalize_pattern_list(
                next_duplicate_matching.user_filename_suffix_regexes
            )
            next_duplicate_matching.default_filename_suffix_regexes = normalize_pattern_list(
                next_duplicate_matching.default_filename_suffix_regexes
            )
            next_duplicate_matching.effective_filename_suffix_regexes = merge_pattern_lists(
                next_duplicate_matching.user_filename_suffix_regexes,
                next_duplicate_matching.default_filename_suffix_regexes,
            )
            next_pattern_recognition.duplicate_matching = next_duplicate_matching
        if pattern_payload.show_season_patterns is not None:
            show_updates = pattern_payload.show_season_patterns.model_dump(exclude_none=True)
            next_pattern_recognition.show_season_patterns = (
                next_pattern_recognition.show_season_patterns.model_copy(update=show_updates)
            )
        if pattern_payload.bonus_content is not None:
            bonus_updates = pattern_payload.bonus_content.model_dump(exclude_none=True)
            next_bonus = next_pattern_recognition.bonus_content.model_copy(update=bonus_updates)
            next_bonus.user_folder_patterns = normalize_pattern_list(next_bonus.user_folder_patterns)
            next_bonus.default_folder_patterns = normalize_pattern_list(next_bonus.default_folder_patterns)
            next_bonus.user_file_patterns = []
            next_bonus.default_file_patterns = []
            next_bonus.effective_folder_patterns = merge_pattern_lists(
                next_bonus.user_folder_patterns,
                next_bonus.default_folder_patterns,
            )
            next_bonus.effective_file_patterns = []
            next_pattern_recognition.bonus_content = next_bonus
    next_pattern_recognition.analyze_bonus_content = True
    next_pattern_recognition.show_season_patterns.series_folder_regexes = normalize_pattern_list(
        next_pattern_recognition.show_season_patterns.series_folder_regexes
    )
    next_pattern_recognition.show_season_patterns.season_folder_regexes = normalize_pattern_list(
        next_pattern_recognition.show_season_patterns.season_folder_regexes
    )
    next_pattern_recognition.show_season_patterns.episode_file_regexes = normalize_pattern_list(
        next_pattern_recognition.show_season_patterns.episode_file_regexes
    )
    validate_pattern_recognition_settings(next_pattern_recognition)
    duplicate_matching_patterns_changed = (
        current.pattern_recognition.duplicate_matching.effective_filename_suffix_regexes
        != next_pattern_recognition.duplicate_matching.effective_filename_suffix_regexes
    )
    history_retention_updates = {}
    if payload.history_retention is not None:
        for key in ("file_history", "library_history", "scan_history", "transcode_history"):
            bucket_update = getattr(payload.history_retention, key)
            if bucket_update is None:
                continue
            history_retention_updates[key] = getattr(current.history_retention, key).model_copy(
                update=bucket_update.model_dump(exclude_none=True)
            )
    if payload.history_retention is not None and payload.history_retention.notification_history_days is not None:
        history_retention_updates["notification_history_days"] = payload.history_retention.notification_history_days
    next_history_retention = current.history_retention.model_copy(
        update=history_retention_updates
    )

    affected_library_ids: list[int] = []
    if resolution_update.changed:
        affected_library_ids = _update_libraries_for_resolution_categories(
            db,
            next_resolution_categories,
            current.resolution_categories,
        )

    if setting is None:
        setting = AppSetting(key=APP_SETTINGS_KEY, value={})
        db.add(setting)

    next_telemetry_value = {
        "mode": next_telemetry.mode,
        "installation_id": installation_id,
        "last_sent_at": existing_telemetry.get("last_sent_at"),
        "last_sent_app_version": existing_telemetry.get("last_sent_app_version"),
        "last_user_visible_payload": next_telemetry.last_user_visible_payload,
    }

    next_value = {
        "user_ignore_patterns": next_user_ignore_patterns,
        "default_ignore_patterns": next_default_ignore_patterns,
        "resolution_categories": [item.model_dump(mode="json") for item in next_resolution_categories],
        "feature_flags": next_feature_flags.model_dump(mode="json"),
        "scan_performance": next_scan_performance.model_dump(mode="json"),
        "transcoding": next_transcoding.model_dump(mode="json"),
        "ui_preferences": next_ui_preferences.model_dump(mode="json"),
        "telemetry": next_telemetry_value,
        "history_retention": next_history_retention.model_dump(mode="json"),
    }
    if payload.pattern_recognition is not None or "pattern_recognition" in existing_value:
        next_value["pattern_recognition"] = next_pattern_recognition.model_dump(mode="json")
    setting.value = next_value
    if duplicate_matching_patterns_changed:
        db.execute(
            update(MediaFile)
            .where(
                or_(
                    MediaFile.filename_signature.is_not(None),
                    MediaFile.filename_pattern_signature.is_not(None),
                )
            )
            .values(filename_signature=None, filename_pattern_signature=None)
        )
    db.commit()
    db.refresh(setting)
    result = _deserialize_app_settings(setting.value, settings or get_settings())
    if include_effects:
        recompute_library_ids = affected_library_ids if resolution_update.logic_changed else []
        return result, recompute_library_ids
    return result


def get_ignore_patterns(db: Session, settings: Settings | None = None) -> tuple[str, ...]:
    app_settings = get_app_settings(db, settings)
    return tuple(app_settings.ignore_patterns)
