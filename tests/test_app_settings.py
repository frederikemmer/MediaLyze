import os
import tempfile
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

os.environ.setdefault("CONFIG_PATH", tempfile.mkdtemp(prefix="medialyze-config-"))
os.environ.setdefault("MEDIA_ROOT", tempfile.mkdtemp(prefix="medialyze-media-"))

from backend.app.core import config as config_module
from backend.app.core.config import APP_VERSION_FALLBACK, Settings
from backend.app.db.base import Base
from backend.app.models.entities import AppSetting
from backend.app.schemas.app_settings import AppSettingsUpdate
from backend.app.services.app_settings import (
    BUILT_IN_DEFAULT_IGNORE_PATTERNS,
    get_app_settings,
    update_app_settings,
)


def build_session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


def build_settings(
    tmp_path,
    *,
    disable_default_ignore_patterns: bool = False,
    telemetry_disabled: bool = False,
    runtime_mode: str = "server",
) -> Settings:
    return Settings(
        runtime_mode=runtime_mode,
        config_path=tmp_path / "config",
        media_root=tmp_path / "media",
        disable_default_ignore_patterns=disable_default_ignore_patterns,
        telemetry_disabled=telemetry_disabled,
    )


def test_default_app_version_matches_pyproject(monkeypatch) -> None:
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("MEDIALYZE_APP_VERSION", raising=False)
    pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text())

    settings = Settings(_env_file=None)

    assert settings.app_version == pyproject["project"]["version"]


def test_baked_build_version_wins_over_stale_runtime_app_version(monkeypatch, tmp_path) -> None:
    version_file = tmp_path / ".medialyze-version"
    version_file.write_text("0.10.4-dev018\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_build_version_file_path", lambda: version_file)
    monkeypatch.setenv("APP_VERSION", "0.3.0-dev016")
    monkeypatch.delenv("MEDIALYZE_APP_VERSION", raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_version == "0.10.4-dev018"


def test_invalid_baked_build_version_falls_back_to_error_version(monkeypatch, tmp_path) -> None:
    version_file = tmp_path / ".medialyze-version"
    version_file.write_text("not-a-version\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_build_version_file_path", lambda: version_file)
    monkeypatch.setenv("APP_VERSION", "0.10.4-dev018")
    monkeypatch.delenv("MEDIALYZE_APP_VERSION", raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_version == APP_VERSION_FALLBACK


def test_dev_baked_build_version_falls_back_to_error_version(monkeypatch, tmp_path) -> None:
    version_file = tmp_path / ".medialyze-version"
    version_file.write_text("dev\n", encoding="utf-8")
    monkeypatch.setattr(config_module, "_build_version_file_path", lambda: version_file)
    monkeypatch.delenv("MEDIALYZE_APP_VERSION", raising=False)

    settings = Settings(_env_file=None)

    assert settings.app_version == APP_VERSION_FALLBACK


def test_explicit_medialyze_app_version_override_is_validated(monkeypatch, tmp_path) -> None:
    missing_version_file = tmp_path / ".missing-version"
    monkeypatch.setattr(config_module, "_build_version_file_path", lambda: missing_version_file)
    monkeypatch.setenv("MEDIALYZE_APP_VERSION", "bad-version")

    settings = Settings(_env_file=None)

    assert settings.app_version == APP_VERSION_FALLBACK


def test_medialyze_app_version_override_is_used_without_build_file(monkeypatch, tmp_path) -> None:
    missing_version_file = tmp_path / ".missing-version"
    monkeypatch.setattr(config_module, "_build_version_file_path", lambda: missing_version_file)
    monkeypatch.setenv("MEDIALYZE_APP_VERSION", "0.10.4-dev018")

    settings = Settings(_env_file=None)

    assert settings.app_version == "0.10.4-dev018"


def test_get_app_settings_seeds_built_in_default_ignore_patterns_for_new_installations(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        loaded = get_app_settings(db, settings)

    assert loaded.user_ignore_patterns == []
    assert loaded.default_ignore_patterns == list(BUILT_IN_DEFAULT_IGNORE_PATTERNS)
    assert loaded.ignore_patterns == list(BUILT_IN_DEFAULT_IGNORE_PATTERNS)
    assert "*_temp.mp4" in loaded.default_ignore_patterns
    assert [item.id for item in loaded.resolution_categories] == ["8k", "4k", "1080p", "720p", "sd"]
    assert [(item.min_width, item.min_height) for item in loaded.resolution_categories] == [
        (7296, 3040),
        (3648, 1520),
        (1824, 760),
        (1216, 506),
        (0, 0),
    ]
    assert loaded.scan_performance.scan_worker_count == 4
    assert loaded.scan_performance.parallel_scan_jobs == 2
    assert loaded.scan_performance.comparison_scatter_point_limit == 5000
    assert loaded.ui_preferences.interface_language == "en"
    assert loaded.ui_preferences.color_theme == "system"
    assert loaded.telemetry.mode == "none"
    assert loaded.telemetry.environment_disabled is False
    assert loaded.feature_flags.hide_automatic_update_reminders is False
    assert loaded.history_retention.file_history.days == 30
    assert loaded.history_retention.file_history.storage_limit_gb == 0
    assert loaded.history_retention.library_history.days == 365
    assert loaded.history_retention.library_history.storage_limit_gb == 0
    assert loaded.history_retention.scan_history.days == 30
    assert loaded.history_retention.scan_history.storage_limit_gb == 0
    assert loaded.feature_flags.show_analyzed_files_csv_export is False
    assert loaded.feature_flags.show_full_width_app_shell is False
    assert loaded.feature_flags.hide_quality_score_meter is False
    assert loaded.feature_flags.unlimited_panel_size is False
    assert loaded.feature_flags.in_depth_dolby_vision_profiles is False
    assert loaded.feature_flags.show_all_playbacks_when_unstacked is False
    assert loaded.pattern_recognition.analyze_bonus_content is True
    assert loaded.pattern_recognition.duplicate_matching.duration_tolerance_seconds == 10
    assert loaded.pattern_recognition.duplicate_matching.user_filename_suffix_regexes == []
    assert len(loaded.pattern_recognition.duplicate_matching.default_filename_suffix_regexes) == 1
    assert loaded.pattern_recognition.show_season_patterns.recognition_mode.value == "folder_depth"
    assert loaded.pattern_recognition.show_season_patterns.series_folder_depth == 1
    assert loaded.pattern_recognition.show_season_patterns.season_folder_depth == 2
    assert "*/Specials/*" in loaded.pattern_recognition.bonus_content.effective_folder_patterns
    assert "*/Season 00/*" in loaded.pattern_recognition.bonus_content.effective_folder_patterns
    assert loaded.pattern_recognition.show_season_patterns.episode_file_regexes == []


def test_transcoding_settings_ignore_legacy_global_device_selection(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        db.add(
            AppSetting(
                key="global",
                value={"transcoding": {"selected_devices": ["cuda0"], "gpu_parallel_jobs_per_device": 2}},
            )
        )
        db.commit()

        loaded = get_app_settings(db, settings)
        assert not hasattr(loaded.transcoding, "selected_devices")

        updated = update_app_settings(
            db,
            AppSettingsUpdate(transcoding={"cpu_budget_percent": 80}),
            settings,
        )
        stored = db.get(AppSetting, "global")

    assert updated.transcoding.cpu_budget_percent == 80
    assert stored is not None
    assert "selected_devices" not in stored.value["transcoding"]


def test_transcoding_restart_recovery_defaults_to_resume_and_can_be_disabled(tmp_path) -> None:
    settings = build_settings(tmp_path)
    with build_session_factory()() as db:
        assert get_app_settings(db, settings).transcoding.resume_interrupted_jobs is True
        update_app_settings(db, AppSettingsUpdate(transcoding={"resume_interrupted_jobs": False}), settings)
        assert get_app_settings(db, settings).transcoding.resume_interrupted_jobs is False


def test_get_app_settings_preserves_season_zero_bonus_patterns(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        db.add(
            AppSetting(
                key="global",
                value={
                    "pattern_recognition": {
                        "bonus_content": {
                            "user_folder_patterns": ["*/Season 00/*"],
                            "default_folder_patterns": ["*/Specials/*", "*/Season 00/*"],
                        },
                    },
                },
            )
        )
        db.commit()

        loaded = get_app_settings(db, settings)

    assert "*/Season 00/*" in loaded.pattern_recognition.bonus_content.default_folder_patterns
    assert loaded.pattern_recognition.bonus_content.user_folder_patterns == ["*/Season 00/*"]
    assert loaded.pattern_recognition.bonus_content.effective_folder_patterns == ["*/Season 00/*", "*/Specials/*"]


def test_update_app_settings_persists_pattern_recognition(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(
                pattern_recognition={
                    "analyze_bonus_content": False,
                    "duplicate_matching": {
                        "duration_tolerance_seconds": 12,
                        "user_filename_suffix_regexes": [r"\s+\(Director's Cut\)$"],
                    },
                    "show_season_patterns": {
                        "recognition_mode": "regex",
                        "series_folder_depth": 1,
                        "season_folder_depth": 2,
                        "series_folder_regexes": [r"^(?P<title>.+)$"],
                        "season_folder_regexes": [r"^Season (?P<season>\d+)$"],
                    },
                    "bonus_content": {
                        "user_folder_patterns": ["*/Extras/*"],
                        "default_folder_patterns": ["*/Specials/*"],
                        "user_file_patterns": ["*-bonus.*"],
                        "default_file_patterns": ["*-trailer.*"],
                    },
                },
            ),
            settings,
        )
        stored = db.get(AppSetting, "global")

    assert updated.pattern_recognition.analyze_bonus_content is True
    assert updated.pattern_recognition.duplicate_matching.duration_tolerance_seconds == 12
    assert updated.pattern_recognition.duplicate_matching.user_filename_suffix_regexes == [
        r"\s+\(Director's Cut\)$"
    ]
    assert updated.pattern_recognition.duplicate_matching.effective_filename_suffix_regexes == [
        r"\s+\(Director's Cut\)$",
        r"(?:\s+\(\d{4}\)|\s+\[[^\]]*\])+\s*$",
    ]
    assert updated.pattern_recognition.show_season_patterns.recognition_mode.value == "regex"
    assert updated.pattern_recognition.bonus_content.effective_folder_patterns == ["*/Extras/*", "*/Specials/*"]
    assert updated.pattern_recognition.bonus_content.effective_file_patterns == []
    assert stored is not None
    assert stored.value["pattern_recognition"]["analyze_bonus_content"] is True
    assert stored.value["pattern_recognition"]["bonus_content"]["user_file_patterns"] == []
    assert stored.value["pattern_recognition"]["bonus_content"]["default_file_patterns"] == []


def test_update_app_settings_rejects_invalid_duplicate_filename_regex(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        with pytest.raises(ValueError, match="Invalid duplicate filename suffix regex"):
            update_app_settings(
                db,
                AppSettingsUpdate(
                    pattern_recognition={
                        "duplicate_matching": {
                            "user_filename_suffix_regexes": ["("],
                        },
                    },
                ),
                settings,
            )


def test_update_app_settings_rejects_invalid_pattern_recognition_regex(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        try:
            update_app_settings(
                db,
                AppSettingsUpdate(
                    pattern_recognition={
                        "show_season_patterns": {
                            "recognition_mode": "regex",
                            "season_folder_regexes": ["("],
                        },
                    },
                ),
                settings,
            )
        except ValueError as exc:
            assert "Invalid season folder regex" in str(exc)
        else:
            raise AssertionError("invalid regex should be rejected")


def test_update_app_settings_rejects_invalid_folder_depth_order(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        try:
            update_app_settings(
                db,
                AppSettingsUpdate(
                    pattern_recognition={
                        "show_season_patterns": {
                            "recognition_mode": "folder_depth",
                            "series_folder_depth": 2,
                            "season_folder_depth": 2,
                        },
                    },
                ),
                settings,
            )
        except ValueError as exc:
            assert "Season folder depth must be greater" in str(exc)
        else:
            raise AssertionError("invalid folder depth order should be rejected")


def test_built_in_default_ignore_patterns_include_tmm_recycle_folder() -> None:
    assert "*/.deletedByTMM/*" in BUILT_IN_DEFAULT_IGNORE_PATTERNS


def test_get_app_settings_defaults_full_width_shell_for_desktop_new_installations(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path, runtime_mode="desktop")

    with session_factory() as db:
        loaded = get_app_settings(db, settings)

    assert loaded.feature_flags.show_analyzed_files_csv_export is False
    assert loaded.feature_flags.show_full_width_app_shell is True
    assert loaded.feature_flags.hide_quality_score_meter is False
    assert loaded.feature_flags.unlimited_panel_size is False
    assert loaded.feature_flags.in_depth_dolby_vision_profiles is False


def test_get_app_settings_migrates_legacy_show_update_reminder_flag(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        db.add(
            AppSetting(
                key="global",
                value={"feature_flags": {"show_automatic_update_reminders": False}},
            )
        )
        db.commit()
        loaded = get_app_settings(db, settings)

    assert loaded.feature_flags.hide_automatic_update_reminders is True


def test_update_app_settings_can_disable_desktop_full_width_default(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path, runtime_mode="desktop")

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(feature_flags={"show_full_width_app_shell": False}),
            settings,
        )
        loaded = get_app_settings(db, settings)

    assert updated.feature_flags.show_full_width_app_shell is False
    assert loaded.feature_flags.show_full_width_app_shell is False


def test_update_app_settings_persists_ui_preferences(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(
                ui_preferences={
                    "interface_language": "uk",
                    "color_theme": "dark",
                }
            ),
            settings,
        )
        loaded = get_app_settings(db, settings)

    assert updated.ui_preferences.interface_language == "uk"
    assert updated.ui_preferences.color_theme == "dark"
    assert loaded.ui_preferences.interface_language == "uk"
    assert loaded.ui_preferences.color_theme == "dark"


def test_partial_notifications_preserve_other_global_notification_settings(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)
    with session_factory() as db:
        update_app_settings(db, AppSettingsUpdate(ui_preferences={"notifications": {"palette": "contrast", "style": "tint"}}), settings)
        updated = update_app_settings(db, AppSettingsUpdate(ui_preferences={"notifications": {"duration_seconds": 7}}), settings)
        assert updated.ui_preferences.notifications.model_dump() == {
            "palette": "contrast", "style": "tint", "duration_seconds": 7, "grouping": "topic",
        }


def test_update_app_settings_rejects_invalid_ui_preferences() -> None:
    with pytest.raises(ValidationError):
        AppSettingsUpdate(ui_preferences={"interface_language": "fr"})

    with pytest.raises(ValidationError):
        AppSettingsUpdate(ui_preferences={"color_theme": "blue"})


def test_update_app_settings_persists_telemetry_mode(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(db, AppSettingsUpdate(telemetry={"mode": "minimal"}), settings)
        loaded = get_app_settings(db, settings)

    assert updated.telemetry.mode == "minimal"
    assert updated.telemetry.environment_disabled is False
    assert updated.telemetry.installation_id_suffix is not None
    assert loaded.telemetry.mode == "minimal"
    assert loaded.telemetry.installation_id_suffix == updated.telemetry.installation_id_suffix


def test_telemetry_installation_id_survives_settings_updates(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        enabled = update_app_settings(db, AppSettingsUpdate(telemetry={"mode": "enabled"}), settings)
        installation_id = enabled.telemetry.installation_id

        disabled = update_app_settings(db, AppSettingsUpdate(telemetry={"mode": "off"}), settings)
        updated = update_app_settings(
            db,
            AppSettingsUpdate(
                telemetry={"mode": "minimal"},
                scan_performance={"scan_worker_count": 5},
                ui_preferences={"interface_language": "de"},
            ),
            settings,
        )
        loaded = get_app_settings(db, settings)

    assert installation_id is not None
    assert disabled.telemetry.installation_id == installation_id
    assert updated.telemetry.installation_id == installation_id
    assert loaded.telemetry.installation_id == installation_id
    assert loaded.telemetry.installation_id_suffix == installation_id[-8:]


def test_telemetry_disabled_env_forces_off_mode(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path, telemetry_disabled=True)

    with session_factory() as db:
        updated = update_app_settings(db, AppSettingsUpdate(telemetry={"mode": "enabled"}), settings)
        loaded = get_app_settings(db, settings)

    assert updated.telemetry.mode == "off"
    assert updated.telemetry.environment_disabled is True
    assert loaded.telemetry.mode == "off"
    assert loaded.telemetry.environment_disabled is True


def test_get_app_settings_skips_built_in_default_ignore_patterns_when_disabled(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path, disable_default_ignore_patterns=True)

    with session_factory() as db:
        loaded = get_app_settings(db, settings)

    assert loaded.user_ignore_patterns == []
    assert loaded.default_ignore_patterns == []
    assert loaded.ignore_patterns == []
    assert loaded.scan_performance.scan_worker_count == 4
    assert loaded.scan_performance.parallel_scan_jobs == 2
    assert loaded.scan_performance.comparison_scatter_point_limit == 5000
    assert loaded.history_retention.file_history.days == 30
    assert loaded.history_retention.library_history.days == 365
    assert loaded.history_retention.scan_history.days == 30
    assert loaded.feature_flags.show_analyzed_files_csv_export is False
    assert loaded.feature_flags.show_full_width_app_shell is False
    assert loaded.feature_flags.hide_quality_score_meter is False
    assert loaded.feature_flags.unlimited_panel_size is False
    assert loaded.feature_flags.in_depth_dolby_vision_profiles is False


def test_get_app_settings_treats_legacy_ignore_patterns_as_user_patterns(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        db.add(AppSetting(key="global", value={"ignore_patterns": ["*.nfo", "*/Extras/*"]}))
        db.commit()

        loaded = get_app_settings(db, settings)

    assert loaded.user_ignore_patterns == ["*.nfo", "*/Extras/*"]
    assert loaded.default_ignore_patterns == []
    assert loaded.ignore_patterns == ["*.nfo", "*/Extras/*"]
    assert loaded.scan_performance.scan_worker_count == 4
    assert loaded.scan_performance.parallel_scan_jobs == 2
    assert loaded.scan_performance.comparison_scatter_point_limit == 5000
    assert loaded.history_retention.file_history.days == 30
    assert loaded.history_retention.library_history.days == 365
    assert loaded.history_retention.scan_history.days == 30
    assert loaded.feature_flags.show_analyzed_files_csv_export is False
    assert loaded.feature_flags.show_full_width_app_shell is False
    assert loaded.feature_flags.hide_quality_score_meter is False
    assert loaded.feature_flags.unlimited_panel_size is False
    assert loaded.feature_flags.in_depth_dolby_vision_profiles is False


def test_update_app_settings_persists_split_ignore_patterns_and_merges_effective_list(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(
                user_ignore_patterns=["  *.tmp  ", "*/cache/*", "*.tmp"],
                default_ignore_patterns=["*/.DS_Store", "*.tmp", "*/@eaDir/*"],
                scan_performance={
                    "scan_worker_count": 6,
                    "parallel_scan_jobs": 3,
                    "comparison_scatter_point_limit": 10000,
                },
                history_retention={
                    "file_history": {"days": 120, "storage_limit_gb": 1.5},
                    "library_history": {"days": 730, "storage_limit_gb": 0},
                    "scan_history": {"days": 45, "storage_limit_gb": 0.25},
                },
                feature_flags={
                    "hide_automatic_update_reminders": True,
                    "show_analyzed_files_csv_export": True,
                    "show_full_width_app_shell": True,
                    "hide_quality_score_meter": True,
                    "unlimited_panel_size": True,
                    "in_depth_dolby_vision_profiles": True,
                    "show_all_playbacks_when_unstacked": True,
                },
            ),
            settings,
        )
        loaded = get_app_settings(db, settings)
        stored = db.get(AppSetting, "global")

    assert updated.user_ignore_patterns == ["*.tmp", "*/cache/*"]
    assert updated.default_ignore_patterns == ["*/.DS_Store", "*.tmp", "*/@eaDir/*"]
    assert updated.ignore_patterns == ["*.tmp", "*/cache/*", "*/.DS_Store", "*/@eaDir/*"]
    assert updated.scan_performance.scan_worker_count == 6
    assert updated.scan_performance.parallel_scan_jobs == 3
    assert updated.scan_performance.comparison_scatter_point_limit == 10000
    assert updated.history_retention.file_history.days == 120
    assert updated.history_retention.file_history.storage_limit_gb == 1.5
    assert updated.history_retention.library_history.days == 730
    assert updated.history_retention.scan_history.days == 45
    assert updated.history_retention.scan_history.storage_limit_gb == 0.25
    assert updated.history_retention.transcode_history.days == 90
    assert updated.history_retention.transcode_history.storage_limit_gb == 0.0
    assert updated.feature_flags.hide_automatic_update_reminders is True
    assert updated.feature_flags.show_analyzed_files_csv_export is True
    assert updated.feature_flags.show_full_width_app_shell is True
    assert updated.feature_flags.hide_quality_score_meter is True
    assert updated.feature_flags.unlimited_panel_size is True
    assert updated.feature_flags.in_depth_dolby_vision_profiles is True
    assert updated.feature_flags.show_all_playbacks_when_unstacked is True
    assert loaded == updated
    assert stored is not None
    assert stored.value == {
        "user_ignore_patterns": ["*.tmp", "*/cache/*"],
        "default_ignore_patterns": ["*/.DS_Store", "*.tmp", "*/@eaDir/*"],
        "resolution_categories": [item.model_dump(mode="json") for item in updated.resolution_categories],
        "scan_performance": {
            "scan_worker_count": 6,
            "parallel_scan_jobs": 3,
            "comparison_scatter_point_limit": 10000,
        },
        "transcoding": {
            "execution_mode": "hardware_required",
            "cpu_budget_percent": 90,
            "cpu_parallel_jobs": "auto",
            "gpu_parallel_jobs_per_device": 1,
            "accelerator_names": {},
            "gpu_parallel_overrides": {},
            "default_output_mode": "transcode_output",
            "on_error": "continue",
            "retry_count": 0,
            "existing_output": "fail",
            "remove_partial_output": True,
            "resume_interrupted_jobs": True,
            "automation_trigger": "scan",
            "replacement_trash_enabled": False,
            "replacement_trash_directory": "Replaced Originals",
            "replacement_trash_max_files": 0,
            "replacement_trash_max_gib": 0.0,
            "automation_interval_minutes": 60,
        },
        "history_retention": {
            "file_history": {"days": 120, "storage_limit_gb": 1.5},
            "library_history": {"days": 730, "storage_limit_gb": 0.0},
            "scan_history": {"days": 45, "storage_limit_gb": 0.25},
            "transcode_history": {"days": 90, "storage_limit_gb": 0.0},
            "notification_history_days": 30,
        },
        "ui_preferences": {
            "interface_language": "en",
            "color_theme": "system",
            "notifications": {"palette": "medialyze", "style": "outline", "duration_seconds": 2.5, "grouping": "topic"},
        },
        "telemetry": {
            "mode": "none",
            "installation_id": None,
            "last_sent_at": None,
            "last_sent_app_version": None,
            "last_user_visible_payload": None,
        },
        "feature_flags": {
            "hide_automatic_update_reminders": True,
            "show_analyzed_files_csv_export": True,
            "show_full_width_app_shell": True,
            "hide_quality_score_meter": True,
            "show_music_quality_score": False,
            "unlimited_panel_size": True,
            "in_depth_dolby_vision_profiles": True,
            "show_all_playbacks_when_unstacked": True,
        },
    }


def test_update_app_settings_accepts_legacy_ignore_pattern_payload_as_user_patterns(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(ignore_patterns=["[sample]", "*thumbs.db"]),
            settings,
        )

    assert updated.user_ignore_patterns == ["[sample]", "*thumbs.db"]
    assert updated.default_ignore_patterns == list(BUILT_IN_DEFAULT_IGNORE_PATTERNS)
    assert updated.ignore_patterns == ["[sample]", "*thumbs.db", *BUILT_IN_DEFAULT_IGNORE_PATTERNS[:-1]]
    assert updated.scan_performance.scan_worker_count == 4
    assert updated.scan_performance.parallel_scan_jobs == 2
    assert updated.scan_performance.comparison_scatter_point_limit == 5000
    assert updated.history_retention.file_history.days == 30
    assert updated.history_retention.library_history.days == 365
    assert updated.history_retention.scan_history.days == 30
    assert updated.feature_flags.show_analyzed_files_csv_export is False
    assert updated.feature_flags.show_full_width_app_shell is False
    assert updated.feature_flags.hide_quality_score_meter is False
    assert updated.feature_flags.unlimited_panel_size is False
    assert updated.feature_flags.in_depth_dolby_vision_profiles is False


def test_update_app_settings_supports_resolution_category_renames_and_remaps_quality_profiles(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        updated = update_app_settings(
            db,
            AppSettingsUpdate(
                resolution_categories=[
                    {"id": "4k", "label": "UHD", "min_width": 3840, "min_height": 2160},
                    {"id": "1080p", "label": "Full HD", "min_width": 1920, "min_height": 1080},
                    {"id": "sd", "label": "SD", "min_width": 0, "min_height": 0},
                ]
            ),
            settings,
        )

    assert [item.id for item in updated.resolution_categories] == ["4k", "1080p", "sd"]
    assert [item.label for item in updated.resolution_categories] == ["UHD", "Full HD", "SD"]


def test_update_app_settings_merges_partial_scan_performance_updates(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        first = update_app_settings(
            db,
            AppSettingsUpdate(
                scan_performance={
                    "scan_worker_count": 7,
                    "parallel_scan_jobs": 2,
                    "comparison_scatter_point_limit": 2500,
                }
            ),
            settings,
        )
        second = update_app_settings(
            db,
            AppSettingsUpdate(scan_performance={"parallel_scan_jobs": 5}),
            settings,
        )

    assert first.scan_performance.scan_worker_count == 7
    assert first.scan_performance.parallel_scan_jobs == 2
    assert first.scan_performance.comparison_scatter_point_limit == 2500
    assert second.scan_performance.scan_worker_count == 7
    assert second.scan_performance.parallel_scan_jobs == 5
    assert second.scan_performance.comparison_scatter_point_limit == 2500


def test_update_app_settings_merges_partial_history_retention_updates(tmp_path) -> None:
    session_factory = build_session_factory()
    settings = build_settings(tmp_path)

    with session_factory() as db:
        first = update_app_settings(
            db,
            AppSettingsUpdate(
                history_retention={
                    "file_history": {"days": 120, "storage_limit_gb": 2},
                    "library_history": {"days": 365, "storage_limit_gb": 0},
                    "scan_history": {"days": 30, "storage_limit_gb": 0.5},
                }
            ),
            settings,
        )
        second = update_app_settings(
            db,
            AppSettingsUpdate(history_retention={"scan_history": {"days": 60}}),
            settings,
        )

    assert first.history_retention.file_history.days == 120
    assert first.history_retention.file_history.storage_limit_gb == 2
    assert first.history_retention.scan_history.days == 30
    assert first.history_retention.scan_history.storage_limit_gb == 0.5
    assert second.history_retention.file_history.days == 120
    assert second.history_retention.file_history.storage_limit_gb == 2
    assert second.history_retention.scan_history.days == 60
    assert second.history_retention.scan_history.storage_limit_gb == 0.5
