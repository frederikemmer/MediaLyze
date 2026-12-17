from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from backend.app.db.base import Base
from backend.app.models.entities import (
    JobStatus,
    MediaFile,
    TranscodeAutomationRecord,
    TranscodeJob,
    TranscodePreset,
    TranscodeRule,
)
from backend.app.schemas.app_settings import ResolutionCategory
from backend.app.schemas.transcoding import (
    TranscodeAutomationScope,
    TranscodeCondition,
    TranscodeConditionGroup,
    TranscodePresetCreate,
    TranscodePresetDefinition,
    TranscodePresetStreamRule,
    TranscodeRuleCreate,
    TranscodeRuleUpdate,
    TranscodeReplacementApproval,
)
from backend.app.services import transcode_automation as automation
from backend.app.services import transcoding
from backend.app.services.app_settings import get_app_settings
from backend.app.services.media_service import get_media_file_history
from backend.app.utils.time import utc_now
from tests.test_transcoding import _capabilities, _media_file, _settings


def _session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _profile_definition(*, external: bool = False) -> TranscodePresetDefinition:
    return TranscodePresetDefinition(
        container="source",
        execution_mode="cpu_only",
        video_rules=[
            TranscodePresetStreamRule(
                match_codecs=["hevc"],
                action="convert",
                codec="h264",
                encoder="libx264",
                crf=20,
            )
        ],
        external_subtitle_rules=(
            [TranscodePresetStreamRule(match_languages=["en"], action="copy")]
            if external
            else []
        ),
    )


def _condition_group(*children, operator: str = "and") -> TranscodeConditionGroup:
    return TranscodeConditionGroup(operator=operator, children=list(children))


@pytest.mark.parametrize(("codec", "preset", "expected"), [
    ("hevc", "slow", "slow"),
    ("av1", "medium", None),
    ("av1", "6", "6"),
])
def test_saved_speed_preset_reaches_worker_arguments(monkeypatch, tmp_path, codec, preset, expected):
    settings = _settings(tmp_path)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *a, **kw: _capabilities())
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        definition = _profile_definition()
        definition.container = "mkv"
        definition.video_rules = [
            TranscodePresetStreamRule(action="convert", codec=codec, crf=23, preset=preset)
        ]
        profile = TranscodePreset(name="Speed", definition=definition.model_dump(mode="json"))
        db.add(profile)
        db.commit()
        plan = automation.materialize_transcode_preset(
            profile, media_file, _capabilities(), get_app_settings(db, settings),
        )
        plan.video_streams[0].encoder = None  # File detail requests automatic resolution.
        result = transcoding.validate_transcode_plan(db, settings, media_file, plan)
        assert result.valid, result.errors
        assert result.normalized_plan.video_streams[0].preset == expected
        assert profile.definition["video_rules"][0]["preset"] == preset
        args = result.ffmpeg_arguments
        if expected is None:
            assert "-preset:v:0" not in args
            assert any("medium" in w and "libsvtav1" in w for w in result.warnings)
        else:
            assert args[args.index("-preset:v:0") + 1] == expected


def test_saved_profile_schema_is_stream_index_free() -> None:
    with pytest.raises(ValidationError):
        TranscodePresetDefinition(video_rules=[{"stream_index": 0}])

    rule = TranscodePresetStreamRule.model_validate(
        {"match": {"codec": "hevc"}, "action": "encode", "target_codec": "h264"}
    )
    assert rule.match_codecs == ["hevc"]
    assert rule.action == "convert"
    assert rule.codec == "h264"
    assert "stream_index" not in rule.model_dump()


def test_language_specific_stream_rule_precedes_remaining_languages() -> None:
    from types import SimpleNamespace

    remaining = TranscodePresetStreamRule(action="copy")
    english_and_german = TranscodePresetStreamRule(match_languages=["en", "de"], action="remove")
    rules = [remaining, english_and_german]

    assert automation._first_matching_stream_rule(rules, SimpleNamespace(language="eng")) is english_and_german
    assert automation._first_matching_stream_rule(rules, SimpleNamespace(language="de")) is english_and_german
    assert automation._first_matching_stream_rule(rules, SimpleNamespace(language="fr")) is remaining
    assert automation._first_matching_stream_rule(rules, SimpleNamespace(language=None)) is remaining


def test_builtin_profiles_are_seeded_and_immutable(tmp_path: Path) -> None:
    factory = _session_factory()
    with factory() as db:
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profiles = automation.list_transcode_presets(db)

        assert {profile.builtin_key for profile in profiles} == {"compatibility", "storage", "modern"}
        builtin = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "storage"))
        assert builtin is not None
        with pytest.raises(automation.TranscodeAutomationError, match="immutable"):
            automation.update_transcode_preset(
                db,
                builtin.id,
                automation.TranscodePresetUpdate(description="changed"),
            )


def test_profile_and_rule_versions_revoke_replace_approval(tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = automation.create_transcode_preset(
            db,
            TranscodePresetCreate(name="  Test profile  ", definition=_profile_definition()),
        )
        assert profile.name == "Test profile"

        created = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Replace source",
                enabled=True,
                priority=0,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
                output_mode="replace_original",
            ),
        )
        assert created.enabled is False
        approved = automation.approve_transcode_rule_replacement(
            db, created.id, TranscodeReplacementApproval(confirm=True)
        )
        assert approved.replacement_approved is True
        enabled = automation.update_transcode_rule(
            db, created.id, TranscodeRuleUpdate(enabled=True)
        )
        assert enabled.enabled is True
        assert enabled.replacement_approved is True

        changed = automation.update_transcode_rule(
            db,
            created.id,
            TranscodeRuleUpdate(conditions=_condition_group(TranscodeCondition(field="size", operator=">", value=1))),
        )
        assert changed.version == created.version + 1
        assert changed.enabled is False
        assert changed.replacement_approved is False

        approved_again = automation.approve_transcode_rule_replacement(
            db, created.id, TranscodeReplacementApproval(confirm=True)
        )
        automation.update_transcode_rule(db, created.id, TranscodeRuleUpdate(enabled=True))
        assert approved_again.replacement_approved is True

        profile_model = db.get(TranscodePreset, profile.id)
        assert profile_model is not None
        next_definition = _profile_definition()
        next_definition.video_rules[0].crf = 24
        impact = automation.serialize_transcode_preset(db, profile_model).rule_impact
        assert [(rule.id, rule.name, rule.enabled) for rule in impact.rules] == [(created.id, created.name, True)]
        payload = automation.TranscodePresetUpdate(definition=next_definition)
        with pytest.raises(automation.TranscodeAutomationError, match="confirmation required"):
            automation.update_transcode_preset(db, profile.id, payload)
        updated_profile = automation.update_transcode_preset(
            db, profile.id, payload.model_copy(update={"confirm_rule_impact": impact.token}),
        )
        assert updated_profile.version == profile.version + 1
        affected_rule = automation.serialize_transcode_rule(db, db.get(TranscodeRule, created.id))
        assert affected_rule.enabled is False
        assert affected_rule.replacement_approved is False


def test_conditions_support_nested_and_or_missing_and_multitrack(tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        app_settings = get_app_settings(db, settings)

        nested = _condition_group(
            TranscodeCondition(field="size", operator=">=", value=1),
            _condition_group(
                TranscodeCondition(field="video_codec", operator="equals", value="h264"),
                TranscodeCondition(field="hdr_type", operator="equals", value="hdr10"),
                operator="or",
            ),
        )
        assert automation.condition_matches(media_file, nested, app_settings) is True
        assert automation.condition_matches(
            media_file,
            _condition_group(
                TranscodeCondition(field="audio_languages", operator="equals", value="en"),
                TranscodeCondition(field="subtitle_sources", operator="contains", value="external"),
            ),
            app_settings,
        ) is True
        assert automation.condition_matches(
            media_file,
            _condition_group(
                TranscodeCondition(field="audio_bitrate", operator="not_equals", value=123),
            ),
            app_settings,
        ) is False
        assert automation.condition_matches(
            media_file,
            _condition_group(TranscodeCondition(field="audio_bitrate", operator="missing")),
            app_settings,
        ) is True


def test_resolution_conditions_use_configured_categories_for_portrait_video(tmp_path: Path) -> None:
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        media_file.video_streams[0].width = 1080
        media_file.video_streams[0].height = 1920
        app_settings = get_app_settings(db, _settings(tmp_path))
        app_settings.resolution_categories = [
            ResolutionCategory(id="archive_hd", label="Archive HD", min_width=1600, min_height=800),
            ResolutionCategory(id="sd", label="SD", min_width=0, min_height=0),
        ]

        for value in ("archive_hd", "1080x1920"):
            condition = TranscodeCondition(field="resolution", operator="equals", value=value)
            assert automation.condition_matches(media_file, _condition_group(condition), app_settings)


def test_reordering_keeps_approved_replace_version(tmp_path: Path) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        assert profile is not None
        replace_rule = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Approved replace",
                priority=0,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
                output_mode="replace_original",
            ),
        )
        other_rule = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Other rule",
                priority=1,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
            ),
        )
        approved = automation.approve_transcode_rule_replacement(
            db, replace_rule.id, TranscodeReplacementApproval(confirm=True)
        )
        assert approved.replacement_approved is True
        reordered = automation.reorder_transcode_rules(
            db, automation.TranscodeRuleReorder(rule_ids=[other_rule.id, replace_rule.id])
        )
        current = next(rule for rule in reordered if rule.id == replace_rule.id)
        assert current.version == replace_rule.version + 1
        assert current.replacement_approved is True


@pytest.mark.parametrize("container,format,expected", [
    ("mp4", "iso_639_2_region", "container_default"),
    ("mkv", "iso_639_2_t", "container_default"),
    ("source", "iso_639_2_t", "container_default"),
    ("mkv", "iso_639_2_region", "iso_639_2_region"),
    ("mp4", "iso_639_2_t", "iso_639_2_t"),
])
def test_preset_stream_language_formats_fall_back_to_container_default(tmp_path: Path, container, format, expected) -> None:
    settings = _settings(tmp_path)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        definition = _profile_definition()
        definition.container = container
        definition.video_language_code_format = format
        definition.audio_language_code_format = format
        definition.subtitle_language_code_format = format
        profile = TranscodePreset(name="Language format", definition=definition.model_dump(mode="json"))
        plan = automation.materialize_transcode_preset(profile, media_file, _capabilities(), get_app_settings(db, settings))
        assert plan.video_language_code_format == expected
        assert plan.audio_language_code_format == expected
        assert plan.subtitle_language_code_format == expected
        # Applying a preset leaves the saved preference available for other containers.
        assert profile.definition["video_language_code_format"] == format


@pytest.mark.parametrize(("codec", "hdr_type", "expected_action"), [
    ("h264", "SDR", "encode"),
    ("hevc", "HDR10", "copy"),
    ("h265", "SDR", "copy"),
    ("h264", "Dolby Vision Profile 9", "copy"),
])
def test_seeded_hevc_preset_materializes_video_and_preserves_other_streams(
    tmp_path: Path, codec: str, hdr_type: str, expected_action: str,
) -> None:
    settings = _settings(tmp_path)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        media_file.video_streams[0].codec = codec
        media_file.video_streams[0].hdr_type = hdr_type
        automation.seed_standard_transcode_preset(db)
        db.commit()
        automation.seed_standard_transcode_preset(db)
        db.commit()

        preset, = automation.list_transcode_presets(db)
        assert preset.name == "X to HEVC"
        plan = automation.materialize_transcode_preset(
            db.get(TranscodePreset, preset.id), media_file, _capabilities(), get_app_settings(db, settings),
        )
        video, = plan.video_streams
        assert plan.container == "mkv"
        assert video.action.value == expected_action
        assert video.codec == ("hevc" if expected_action == "encode" else None)
        assert video.width is None and video.height is None and video.frame_rate is None
        assert [audio.action.value for audio in plan.audio_streams] == ["copy"]
        assert [subtitle.action.value for subtitle in plan.subtitle_streams] == ["copy"]
        assert plan.external_subtitles == []
        assert plan.chapters == plan.metadata == "keep"


def test_profile_materialization_copies_unmatched_internal_and_external_is_opt_in(tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        profile = TranscodePreset(
            name="materialization",
            definition=_profile_definition().model_dump(mode="json"),
        )
        db.add(profile)
        db.commit()
        app_settings = get_app_settings(db, settings)

        plan = automation.materialize_transcode_preset(
            profile,
            media_file,
            _capabilities(),
            app_settings,
        )
        assert plan.profile == "expert"
        assert [(item.stream_index, item.action.value) for item in plan.video_streams] == [(0, "encode")]
        assert [(item.stream_index, item.action.value) for item in plan.audio_streams] == [(1, "copy")]
        assert [(item.stream_index, item.action.value) for item in plan.subtitle_streams] == [(2, "copy")]
        assert plan.external_subtitles == []

        definition = _profile_definition(external=True)
        definition.filename_template = "Hidden legacy template"
        definition.filename_template_override = True
        definition.include_subtitle_languages = True
        definition.filename_cleanup_preset = "all_brackets"
        definition.filename_language_code_format = "iso_639_2"
        profile.definition = definition.model_dump(mode="json")
        db.commit()
        plan_with_sidecar = automation.materialize_transcode_preset(
            profile,
            media_file,
            _capabilities(),
            app_settings,
        )
        assert [(item.subtitle_id, item.action) for item in plan_with_sidecar.external_subtitles] == [
            (media_file.external_subtitles[0].id, "copy")
        ]
        assert plan_with_sidecar.filename_template != "Hidden legacy template"
        assert plan_with_sidecar.filename_template_override is False
        assert plan_with_sidecar.include_subtitle_languages is False
        assert plan_with_sidecar.filename_cleanup_preset == "none"
        assert plan_with_sidecar.filename_language_code_format == "iso_639_2"


def test_output_subfolder_is_relative_and_keeps_library_root_layout(monkeypatch, tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = transcoding.initial_transcode_presets(media_file, _capabilities())["compatibility"]
        validation = transcoding.validate_transcode_plan(
            db,
            settings,
            media_file,
            plan,
            output_subfolder="anime\\optimized",
        )
        assert validation.valid is True
        output = Path(validation.output_path)
        output_root = (settings.config_path / "Transcode_Output").resolve()
        assert output.relative_to(output_root).as_posix().startswith("anime/optimized/library-")
        assert output.name == "Movie [3840x2160, HDR10, HEVC] [en].mkv"

        for invalid in ("../escape", "/absolute", "C:/drive", "//server/share", "a/../b"):
            with pytest.raises(ValueError):
                transcoding.normalize_transcode_output_subfolder(invalid)


def test_first_blocked_winner_does_not_fall_through(tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        assert profile is not None
        first = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="First replacement",
                priority=0,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
                output_mode="replace_original",
            ),
        )
        second = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Fallback output",
                priority=1,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
            ),
        )
        first_model = db.get(TranscodeRule, first.id)
        second_model = db.get(TranscodeRule, second.id)
        assert first_model is not None and second_model is not None
        first_model.enabled = True
        second_model.enabled = True
        db.commit()
        rules = automation._active_rules(db)
        decision = automation._decision_for_file(
            db,
            settings,
            media_file,
            rules,
            get_app_settings(db, settings),
            _capabilities(),
            retry_failed=False,
        )
        assert decision.status == "blocked"
        assert decision.rule_id == first.id
        assert decision.reason and "approval" in decision.reason.lower()


def test_automation_applies_rule_priority_independently_per_library(tmp_path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(automation, "get_transcode_capabilities", lambda _settings: _capabilities())
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda _settings: _capabilities())
    with _session_factory()() as db:
        movie = _media_file(db, tmp_path / "films")
        movie.library.name = "Films"
        episode = _media_file(db, tmp_path / "series")
        episode.library.name = "Series"
        profile = TranscodePreset(name="Convert", definition=_profile_definition().model_dump(mode="json"))
        db.add(profile)
        db.flush()
        rules = [
            TranscodeRule(
                name=media_file.library.name,
                priority=priority,
                enabled=True,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
                output_mode="transcode_output",
            )
            for priority, media_file in enumerate([movie, episode])
        ]
        db.add_all(rules)
        db.commit()

        preview = automation.preview_transcode_automation(db, settings, TranscodeAutomationScope())

        assert [(item.file_id, item.rule_id, item.status) for item in preview.items] == [
            (movie.id, rules[0].id, "matched"),
            (episode.id, rules[1].id, "matched"),
        ], [item.reason for item in preview.items]

        monkeypatch.setattr(automation, "AUTOMATION_PREVIEW_QUERY_BATCH_SIZE", 1)
        dry_run = automation.preview_transcode_automation(
            db, settings, TranscodeAutomationScope(preview_all=True, limit=1)
        )
        assert dry_run.total_files == dry_run.matched == 2
        assert [item.file_id for item in dry_run.items] == [movie.id]
        assert db.scalar(select(TranscodeAutomationRecord.id)) is None

        logged = automation.record_transcode_automation_preview(
            db, TranscodeAutomationScope(preview_all=True, limit=1), dry_run
        )
        run = automation.get_transcode_automation_run(db, logged.run_id)
        assert run.trigger_source == "dry_run"
        assert run.matched == 2
        assert run.summary["preview_items"][0]["file_id"] == movie.id
        assert "plan" not in run.summary["preview_items"][0]
        assert not automation.list_transcode_automation_runs(db)[0].summary
        assert db.scalar(select(TranscodeAutomationRecord.id)) is None


def test_durable_record_skips_same_source_and_rule_version(tmp_path: Path) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        assert profile is not None
        rule = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Durable record rule",
                priority=0,
                library_ids=[media_file.library_id],
                profile_id=profile.id,
            ),
        )
        rule_model = db.get(TranscodeRule, rule.id)
        assert rule_model is not None
        rule_model.enabled = True
        db.add(
            TranscodeAutomationRecord(
                identity_key=automation._identity_key(media_file),
                library_id=media_file.library_id,
                source_file_id=media_file.id,
                library_root_id=media_file.library_root_id,
                relative_path=media_file.relative_path,
                source_path_snapshot=str(Path(media_file.library_root.path) / media_file.relative_path),
                source_size_snapshot=media_file.size_bytes,
                source_mtime_snapshot=media_file.mtime,
                rule_id=rule.id,
                rule_version=rule.version,
                profile_id=profile.id,
                profile_version=profile.version,
                status="completed",
                result_source_size=media_file.size_bytes,
                result_source_mtime=media_file.mtime,
            )
        )
        db.commit()
        decision = automation._decision_for_file(
            db,
            settings,
            media_file,
            automation._active_rules(db),
            get_app_settings(db, settings),
            _capabilities(),
            retry_failed=False,
        )
        assert decision.status == "skipped"
        assert "already processed" in (decision.reason or "")


def test_automation_reset_and_failed_job_allow_reevaluation(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(automation, "get_transcode_capabilities", lambda _settings: _capabilities())
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda _settings: _capabilities())
    settings = _settings(tmp_path)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        preset = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        rule = automation.create_transcode_rule(db, TranscodeRuleCreate(
            name="Reevaluate",
            library_ids=[media_file.library_id],
            profile_id=preset.id,
            skip_previously_evaluated=True,
        ))
        automation.update_transcode_rule(db, rule.id, TranscodeRuleUpdate(enabled=True))
        scope = TranscodeAutomationScope(rule_ids=[rule.id])

        def queue():
            decision = automation.preview_transcode_automation(db, settings, scope).items[0]
            assert decision.status == "matched", decision.reason
            run = automation.create_transcode_automation_run(db, scope)
            assert automation._queue_decision(
                db, settings, decision, run_id=run.id, retry_failed=False, trigger="manual",
            ) == "queued"
            record = db.scalar(select(TranscodeAutomationRecord))
            return db.get(TranscodeJob, record.transcode_job_id), run

        completed, _ = queue()
        with pytest.raises(ValueError, match="active"):
            automation.reset_transcode_job_automation(db, completed.id)
        completed.status = JobStatus.completed
        automation.finalize_transcode_automation_record(db, completed)
        assert automation.preview_transcode_automation(db, settings, scope).skipped == 1
        record = db.scalar(select(TranscodeAutomationRecord))
        record.status = "failed"
        db.commit()
        assert automation.preview_transcode_automation(db, settings, scope).matched == 1
        record.status = "completed"
        db.commit()

        automation.reset_transcode_job_automation(db, completed.id)
        automation.reset_transcode_job_automation(db, completed.id)
        assert db.get(TranscodeJob, completed.id).status == JobStatus.completed

        failed, run = queue()
        failed.status = JobStatus.failed
        failed.error = "FFmpeg failed"
        automation.finalize_transcode_automation_record(db, failed)
        automation.finalize_transcode_automation_record(db, failed)
        assert db.scalar(select(TranscodeAutomationRecord)) is None
        assert automation.get_transcode_automation_run(db, run.id).failed == 1
        assert db.get(TranscodeJob, failed.id).error == "FFmpeg failed"
        assert automation.preview_transcode_automation(db, settings, scope).matched == 1


def test_preview_batches_profiles_and_existing_decisions(tmp_path: Path, monkeypatch) -> None:
    factory = _session_factory()
    settings = _settings(tmp_path)
    monkeypatch.setattr(automation, "get_transcode_capabilities", lambda _settings: _capabilities())
    with factory() as db:
        first_file = _media_file(db, tmp_path / "first")
        first_file.library.name = "First Movies"
        files = [first_file, _media_file(db, tmp_path / "second")]
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        assert profile is not None
        rule = automation.create_transcode_rule(
            db,
            TranscodeRuleCreate(
                name="Preview batch rule",
                priority=0,
                library_ids=[media_file.library_id for media_file in files],
                profile_id=profile.id,
            ),
        )
        rule_model = db.get(TranscodeRule, rule.id)
        assert rule_model is not None
        rule_model.enabled = True
        for media_file in files:
            db.add(
                TranscodeAutomationRecord(
                    identity_key=automation._identity_key(media_file),
                    library_id=media_file.library_id,
                    source_file_id=media_file.id,
                    library_root_id=media_file.library_root_id,
                    relative_path=media_file.relative_path,
                    source_path_snapshot=str(
                        Path(media_file.library_root.path) / media_file.relative_path
                    ),
                    source_size_snapshot=media_file.size_bytes,
                    source_mtime_snapshot=media_file.mtime,
                    rule_id=rule.id,
                    rule_version=rule.version,
                    profile_id=profile.id,
                    profile_version=profile.version,
                    status="completed",
                    result_source_size=media_file.size_bytes,
                    result_source_mtime=media_file.mtime,
                )
            )
        db.commit()

        statements: list[str] = []
        event.listen(
            db.get_bind(),
            "before_cursor_execute",
            lambda _conn, _cursor, statement, *_args: statements.append(statement),
        )
        preview = automation.preview_transcode_automation(
            db,
            settings,
            TranscodeAutomationScope(library_ids=[media_file.library_id for media_file in files]),
        )

        assert preview.total_files == 2
        assert [item.status for item in preview.items] == ["skipped", "skipped"]
        assert sum("FROM transcode_profiles" in statement for statement in statements) == 1
        assert (
            sum("FROM transcode_automation_records" in statement for statement in statements)
            == 1
        )


def test_draft_rule_preview_uses_execution_logic_without_creating_work(tmp_path, monkeypatch):
    from backend.app.models.entities import TranscodeFormattingPreset, TranscodeJob
    from backend.app.schemas.transcoding import TranscodeRuleTestRequest

    settings = _settings(tmp_path)
    monkeypatch.setattr(automation, "get_transcode_capabilities", lambda _: _capabilities())
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda _: _capabilities())
    with _session_factory()() as db:
        media = _media_file(db, tmp_path)
        source = tmp_path / "media" / "Movies" / media.relative_path
        directory = source.parent / "Original folder"
        directory.mkdir()
        source.rename(directory / source.name)
        media.relative_path = f"{directory.name}/{source.name}"
        filename = TranscodeFormattingPreset(
            kind="filename", name="Archive filename", definition={"template": "Encode {sourceName}"}
        )
        folder = TranscodeFormattingPreset(
            kind="folder", name="Archive folder", definition={"template": "{folderName} Archive"}
        )
        db.add_all([filename, folder])
        db.flush()
        preset = automation.create_transcode_preset(db, TranscodePresetCreate(name="Draft", definition=_profile_definition()))
        codec = TranscodeCondition(field="video_codec", operator="equals", value="hevc")
        size = TranscodeCondition(field="size", operator=">", value=10**20)
        tree = _condition_group(codec, size, operator="xor")
        request = TranscodeRuleTestRequest(
            file_id=media.id, library_ids=[media.library_id], profile_id=preset.id,
            conditions=tree, output_mode="transcode_output", output_subfolder="preview",
            filename_preset_id=filename.id, folder_preset_id=folder.id,
        )
        decision = automation.test_transcode_rule_draft(db, settings, request)
        assert [child.matched for child in decision.trace.children] == [True, False]
        assert decision.trace.matched == automation.condition_matches(media, tree, get_app_settings(db, settings))
        assert decision.status == "matched", decision.reason
        assert "preview/" in decision.output_relative_path
        assert decision.output_relative_path.endswith("/Original folder Archive/Encode Movie.mkv")
        conflicting = request.model_copy(update={"conditions": _condition_group(codec, codec, operator="xor")})
        decision = automation.test_transcode_rule_draft(db, settings, conflicting)
        assert decision.status == "unmatched"
        assert [child.matched for child in decision.trace.children] == [True, True]
        replacing = request.model_copy(update={"output_mode": "replace_original", "output_subfolder": ""})
        assert automation.test_transcode_rule_draft(db, settings, replacing).status == "blocked"
        assert db.scalars(select(TranscodeRule)).all() == []
        assert db.scalars(select(TranscodeJob)).all() == []
        assert db.scalars(select(TranscodeAutomationRecord)).all() == []

        with pytest.raises(automation.TranscodeAutomationError, match="Invalid filename formatting preset"):
            automation.create_transcode_rule(db, TranscodeRuleCreate(
                name="Wrong kind", profile_id=preset.id, library_ids=[media.library_id],
                filename_preset_id=folder.id,
            ))
        saved = automation.create_transcode_rule(db, TranscodeRuleCreate(
            name="Archive", profile_id=preset.id, library_ids=[media.library_id],
            filename_preset_id=filename.id, folder_preset_id=folder.id,
        ))
        saved = automation.update_transcode_rule(db, saved.id, TranscodeRuleUpdate(enabled=True))
        options = TranscodeAutomationScope(rule_ids=[saved.id])
        assert automation.preview_transcode_automation(db, settings, options).items[0].output_path.endswith(
            "/Original folder Archive/Encode Movie.mkv"
        )
        from backend.app.schemas.transcoding import TranscodeFormattingPresetUpdate
        from backend.app.services.transcode_formatting_presets import (
            FormattingPresetError,
            list_formatting_presets,
            update_formatting_preset,
        )

        def folder_impact():
            return next(item.rule_impact for item in list_formatting_presets(db) if item.id == folder.id)

        original_impact = folder_impact()
        duplicate = automation.duplicate_transcode_rule(db, saved.id)
        assert (duplicate.filename_preset_id, duplicate.folder_preset_id) == (filename.id, folder.id)
        payload = TranscodeFormattingPresetUpdate(name="Updated archive folder", confirm_rule_impact=original_impact.token)
        with pytest.raises(FormattingPresetError, match="confirmation required"):
            update_formatting_preset(db, folder.id, payload)
        latest_impact = folder_impact()
        assert [rule.id for rule in latest_impact.rules] == [saved.id, duplicate.id]
        updated = update_formatting_preset(db, folder.id, payload.model_copy(update={
            "confirm_rule_impact": latest_impact.token,
        }))
        assert updated.name == payload.name
        cleared = automation.update_transcode_rule(db, saved.id, TranscodeRuleUpdate(filename_preset_id=None))
        assert cleared.filename_preset_id is None and cleared.folder_preset_id == folder.id
        kept = automation.update_transcode_rule(db, saved.id, TranscodeRuleUpdate(filename_keep_original=True))
        assert kept.filename_keep_original and kept.version > cleared.version
        assert automation.preview_transcode_automation(db, settings, options).items[0].output_path.endswith(
            "/Original folder Archive/Movie.mkv"
        )
        kept = automation.update_transcode_rule(
            db, saved.id, TranscodeRuleUpdate(folder_preset_id=None, folder_keep_original=True),
        )
        duplicate = automation.duplicate_transcode_rule(db, saved.id)
        assert duplicate.filename_keep_original and duplicate.folder_keep_original
        assert automation.preview_transcode_automation(db, settings, options).items[0].output_path.endswith(
            "/Original folder/Movie.mkv"
        )
        kept_draft = request.model_copy(update={
            "filename_preset_id": None, "filename_keep_original": True,
            "folder_preset_id": None, "folder_keep_original": True,
        })
        assert automation.test_transcode_rule_draft(db, settings, kept_draft).output_path.endswith(
            "/Original folder/Movie.mkv"
        )
        with pytest.raises(automation.TranscodeAutomationError, match="Cannot keep the original filename"):
            automation.update_transcode_rule(db, saved.id, TranscodeRuleUpdate(filename_preset_id=filename.id))


@pytest.mark.parametrize(("guard", "size", "discarded"), [
    (True, 9, False), (True, 10, False), (True, 11, True), (False, 11, False),
])
def test_automation_output_size_guard(tmp_path, guard, size, discarded):
    from backend.app.models.entities import TranscodeJob

    result = tmp_path / "result.mkv"
    result.write_bytes(b"x" * size)
    job = TranscodeJob(source_size_snapshot=10, rule_snapshot={"rule": {"prevent_output_growth": guard}})
    if discarded:
        with pytest.raises(ValueError, match="11 > 10 bytes"):
            transcoding.enforce_automation_output_size(job, result)
        assert not result.exists()
    else:
        transcoding.enforce_automation_output_size(job, result)
        assert result.stat().st_size == size


def test_automation_remembers_non_matches_only_after_execution(tmp_path, monkeypatch):
    from backend.app.db import session

    factory = _session_factory()
    monkeypatch.setattr(session, "SessionLocal", factory)
    monkeypatch.setattr(automation, "get_transcode_capabilities", lambda _: _capabilities())
    settings = _settings(tmp_path)

    def run(scope):
        with factory() as db:
            queued = automation.create_transcode_automation_run(db, scope)
        automation.process_transcode_automation_run(
            settings, queued.id,
            submit_job=lambda _: pytest.fail("A non-matching file queued a job"),
            is_cancel_requested=lambda _: False,
        )
        with factory() as db:
            return automation.get_transcode_automation_run(db, queued.id)

    with factory() as db:
        media = _media_file(db, tmp_path)
        media.content_hash = "a" * 64
        media.content_hash_algorithm = "sha256"
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        rule = automation.create_transcode_rule(db, TranscodeRuleCreate(
            name="Skip non-matches",
            library_ids=[media.library_id],
            profile_id=profile.id,
            conditions=_condition_group(TranscodeCondition(field="video_codec", operator="equals", value="av1")),
            skip_previously_evaluated=True,
        ))
        automation.update_transcode_rule(db, rule.id, TranscodeRuleUpdate(enabled=True))
        scope = TranscodeAutomationScope(rule_ids=[rule.id])
        assert automation.preview_transcode_automation(db, settings, scope).unmatched == 1
        assert db.scalar(select(TranscodeAutomationRecord)) is None
        media_id = media.id

    first = run(scope)
    assert (first.status, first.unmatched, first.skipped) == ("completed", 1, 0)
    second = run(scope)
    assert (second.status, second.unmatched, second.skipped) == ("completed", 0, 1)

    with factory() as db:
        history = get_media_file_history(db, media_id)
        assert history.items == []
        assert [(entry.rule_name, entry.status) for entry in history.automation_outcomes] == [
            ("Skip non-matches", "unmatched")
        ]
        updated = automation.update_transcode_rule(db, rule.id, TranscodeRuleUpdate(skip_previously_evaluated=False))
        assert updated.version == rule.version
        assert automation.preview_transcode_automation(db, settings, scope).unmatched == 1
        automation.update_transcode_rule(db, rule.id, TranscodeRuleUpdate(skip_previously_evaluated=True))
        assert automation.preview_transcode_automation(db, settings, scope).skipped == 1
        updated = automation.update_transcode_rule(db, rule.id, TranscodeRuleUpdate(
            name="Updated rule",
            conditions=_condition_group(TranscodeCondition(field="video_codec", operator="equals", value="vp9")),
        ))
        assert updated.version > rule.version
        assert automation.preview_transcode_automation(db, settings, scope).skipped == 1
        assert get_media_file_history(db, media_id).automation_outcomes[0].rule_name == rule.name
        media = db.get(MediaFile, media_id)
        media.mtime += 1
        db.commit()
        assert automation.preview_transcode_automation(db, settings, scope).unmatched == 1

        # The scanner retained the file ID and verified the content at its new location.
        media.relative_path = "Other folder/Renamed.mkv"
        media.filename = "Renamed.mkv"
        db.commit()
        assert automation.preview_transcode_automation(db, settings, scope).skipped == 1

        media.content_hash = "b" * 64
        db.commit()
        assert automation.preview_transcode_automation(db, settings, scope).unmatched == 1


def test_duplicate_rule_inserts_disabled_copy_after_source_with_tied_priorities(tmp_path: Path) -> None:
    with _session_factory()() as db:
        media = _media_file(db, tmp_path)
        automation.ensure_builtin_transcode_presets(db)
        db.commit()
        profile = db.scalar(select(TranscodePreset).where(TranscodePreset.builtin_key == "compatibility"))
        source = automation.create_transcode_rule(db, TranscodeRuleCreate(
            name="Replace originals",
            library_ids=[media.library_id],
            profile_id=profile.id,
            output_mode="replace_original",
            conditions=_condition_group(TranscodeCondition(field="video_codec", operator="equals", value="hevc")),
            skip_previously_evaluated=True,
        ))
        source = automation.approve_transcode_rule_replacement(db, source.id, TranscodeReplacementApproval(confirm=True))
        source = automation.update_transcode_rule(db, source.id, TranscodeRuleUpdate(enabled=True))
        next_rule = automation.create_transcode_rule(db, TranscodeRuleCreate(
            name="Next rule", library_ids=source.library_ids, profile_id=source.profile_id,
        ))

        first = automation.duplicate_transcode_rule(db, source.id)
        second = automation.duplicate_transcode_rule(db, source.id)

        assert [rule.id for rule in automation.list_transcode_rules(db)] == [
            source.id, second.id, first.id, next_rule.id,
        ]
        assert (first.name, second.name) == ("Replace originals copy", "Replace originals copy 2")
        assert first.enabled is False
        assert first.replacement_approved is False
        for field in ("library_ids", "profile_id", "conditions", "output_mode", "output_subfolder",
                      "prevent_output_growth", "skip_previously_evaluated"):
            assert getattr(first, field) == getattr(source, field)
        assert automation.serialize_transcode_rule(db, db.get(TranscodeRule, source.id)) == source
