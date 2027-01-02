from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from backend.app.core.config import Settings
from backend.app.db.base import Base
from backend.app.models import access as _access_models  # Registers job authority tables.
from backend.app.models.entities import (
    AudioStream,
    ConnectorItem,
    ConnectorMediaMatch,
    ConnectorConnection,
    ExternalSubtitle,
    JellyfinItem,
    JellyfinMediaMatch,
    JobStatus,
    Library,
    LibraryRoot,
    LibraryType,
    MediaContentCategory,
    MediaFile,
    MediaFileHistory,
    MediaFileHistoryCaptureReason,
    ScanJob,
    ScanTriggerSource,
    ScanMode,
    ScanStatus,
    SubtitleStream,
    TranscodeJob,
    TranscodeRemoteAttempt,
    TranscodeVariant,
    VideoStream,
)
from backend.app.schemas.transcoding import (
    ExternalSubtitlePlan,
    TranscodeCapabilitiesRead,
    TranscodeEncoderCapability,
    TranscodeHardwareDevice,
    TranscodePlan,
    TranscodeStreamAction,
    TranscodeStreamPlan,
)
from backend.app.schemas.app_settings import AppSettingsUpdate
from backend.app.services.app_settings import update_app_settings
from backend.app.services import transcoding
from backend.app.services.history_retention import _prune_transcode_history
from backend.app.services.scanner import queue_scan_job
from backend.app.utils.time import utc_now


def _session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        runtime_mode="desktop",
        config_path=tmp_path / "config",
        media_root=tmp_path / "media",
        ffmpeg_path="ffmpeg-test",
    )


def _capabilities() -> TranscodeCapabilitiesRead:
    return TranscodeCapabilitiesRead(
        ffmpeg_available=True,
        ffmpeg_path="ffmpeg-test",
        version="ffmpeg version test",
        devices=[
            TranscodeHardwareDevice(
                id="cuda0",
                name="Test NVIDIA GPU",
                vendor="nvidia",
                backend="cuda",
                status="available",
            )
        ],
        encoders=[
            TranscodeEncoderCapability(name="libx264", codec="h264"),
            TranscodeEncoderCapability(name="libx265", codec="hevc"),
            TranscodeEncoderCapability(name="libsvtav1", codec="av1"),
            TranscodeEncoderCapability(name="aac", codec="aac"),
            TranscodeEncoderCapability(name="mov_text", codec="mov_text"),
            TranscodeEncoderCapability(name="srt", codec="subrip"),
            TranscodeEncoderCapability(
                name="h264_nvenc",
                codec="h264",
                hardware=True,
                tested=True,
                available=False,
                test_error="no device",
            ),
        ],
    )


def _media_file(db, tmp_path: Path) -> MediaFile:
    root_path = tmp_path / "media" / "Movies"
    root_path.mkdir(parents=True)
    source_path = root_path / "Movie.mkv"
    source_path.write_bytes(b"source-video")
    source_stat = source_path.stat()
    library = Library(
        name="Movies",
        path=str(root_path),
        type=LibraryType.movies,
        scan_mode=ScanMode.manual,
        scan_config={},
        quality_profile={},
    )
    db.add(library)
    db.flush()
    root = LibraryRoot(
        library_id=library.id,
        path=str(root_path),
        display_name="Movies",
        path_key=str(root_path).lower(),
    )
    db.add(root)
    db.flush()
    media_file = MediaFile(
        library_id=library.id,
        library_root_id=root.id,
        relative_path="Movie.mkv",
        filename="Movie.mkv",
        extension="mkv",
        size_bytes=source_stat.st_size,
        mtime=source_stat.st_mtime,
        duration_seconds=120,
        primary_video_codec="hevc",
        primary_video_width=3840,
        primary_video_height=2160,
        primary_video_hdr_type="HDR10",
        scan_status=ScanStatus.ready,
    )
    db.add(media_file)
    db.flush()
    db.add_all(
        [
            VideoStream(
                media_file_id=media_file.id,
                stream_index=0,
                codec="hevc",
                width=3840,
                height=2160,
                hdr_type="HDR10",
            ),
            AudioStream(
                media_file_id=media_file.id,
                stream_index=1,
                codec="aac",
                channels=2,
                language="en",
                default_flag=True,
            ),
            SubtitleStream(
                media_file_id=media_file.id,
                stream_index=2,
                codec="subrip",
                language="de",
                default_flag=True,
            ),
            ExternalSubtitle(
                media_file_id=media_file.id,
                path="Movie.en.srt",
                language="en",
                format="srt",
            ),
        ]
    )
    (root_path / "Movie.en.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
    db.commit()
    return db.get(MediaFile, media_file.id)


def _compatibility_plan() -> TranscodePlan:
    return TranscodePlan(
        profile="compatibility",
        container="mp4",
        execution_mode="cpu_only",
        output_mode="same_directory",
        video_streams=[
            TranscodeStreamPlan(
                stream_index=0,
                action="encode",
                codec="h264",
                encoder="libx264",
                crf=20,
                width=1920,
                height=1080,
            )
        ],
        audio_streams=[
            TranscodeStreamPlan(
                stream_index=1,
                action="encode",
                codec="aac",
                encoder="aac",
                bitrate=192_000,
            )
        ],
        subtitle_streams=[
            TranscodeStreamPlan(
                stream_index=2,
                action="encode",
                codec="mov_text",
                encoder="mov_text",
            )
        ],
    )


def test_stream_plan_defaults_to_copy() -> None:
    plan = TranscodeStreamPlan(stream_index=0)
    assert plan.action.value == "copy"
    assert plan.default_flag is None


def test_plan_rejects_raw_or_unknown_ffmpeg_arguments() -> None:
    payload = _compatibility_plan().model_dump(mode="json")
    payload["raw_arguments"] = ["-y", "-f", "null"]

    try:
        TranscodePlan.model_validate(payload)
    except ValidationError as exc:
        assert "raw_arguments" in str(exc)
    else:
        raise AssertionError("Unknown raw FFmpeg arguments were accepted")


@pytest.mark.parametrize(
    ("action", "codec", "encoder", "expected_encoder"),
    [
        ("copy", None, None, "srt"),
        ("keep", None, None, "srt"),
        ("encode", "mov_text", None, "srt"),
        ("encode", None, "mov_text", "srt"),
        ("drop", None, None, None),
    ],
)
def test_mkv_automatically_converts_mov_text_subtitles(
    monkeypatch, tmp_path, action, codec, encoder, expected_encoder
) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.subtitle_streams[0].codec = "mov_text"
        plan = _compatibility_plan()
        plan.container = "mkv"
        plan.subtitle_streams = [
            TranscodeStreamPlan(stream_index=2, action=action, codec=codec, encoder=encoder, language="de")
        ]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid, validation.errors
    subtitle = validation.normalized_plan.subtitle_streams[0]
    assert subtitle.language == "de"
    assert plan.subtitle_streams[0].action == action
    if expected_encoder is None:
        assert subtitle.action == "drop"
        assert "-c:s:0" not in validation.ffmpeg_arguments
    else:
        assert subtitle.action == "encode"
        assert subtitle.codec == "subrip"
        codec_index = validation.ffmpeg_arguments.index("-c:s:0")
        assert validation.ffmpeg_arguments[codec_index + 1] == expected_encoder


def test_validation_builds_explicit_maps_and_clean_filename(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, _compatibility_plan())

    assert validation.valid is True
    assert validation.output_filename == "Movie [1920x1080, HDR10, H264] [en].mp4"
    assert validation.ffmpeg_arguments.count("-map") == 3
    assert "0:0" in validation.ffmpeg_arguments
    assert "0:1" in validation.ffmpeg_arguments
    assert "0:2" in validation.ffmpeg_arguments
    assert "-c:v:0" in validation.ffmpeg_arguments
    assert "libx264" in validation.ffmpeg_arguments
    assert validation.ffmpeg_arguments[0] == "ffmpeg-test"
    assert "shell" not in validation.ffmpeg_command.lower()


def test_validation_normalizes_default_streams_and_moves_dropped_streams_last(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        db.add_all([
            AudioStream(
                media_file_id=media_file.id,
                stream_index=3,
                codec="aac",
                channels=2,
                language="de",
                default_flag=False,
            ),
            AudioStream(
                media_file_id=media_file.id,
                stream_index=5,
                codec="aac",
                channels=2,
                language="fr",
                default_flag=False,
            ),
        ])
        db.commit()
        db.expire(media_file, ["audio_streams"])

        plan = _compatibility_plan()
        plan.audio_streams = [
            TranscodeStreamPlan(stream_index=1, action="drop"),
            TranscodeStreamPlan(stream_index=3, action="copy", default_flag=True),
            TranscodeStreamPlan(stream_index=5, action="copy"),
        ]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert [stream.stream_index for stream in validation.normalized_plan.audio_streams] == [3, 5, 1]
    assert [stream.default_flag for stream in validation.normalized_plan.audio_streams] == [True, False, False]
    assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-disposition:a:0") + 1] == "default"
    assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-disposition:a:1") + 1] == "0"


def test_validation_inherits_global_hardware_and_output_defaults(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = None
        plan.output_mode = None
        plan.video_streams[0].action = TranscodeStreamAction.copy
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.execution_mode == "hardware_required"
    assert validation.output_mode == "transcode_output"
    assert validation.normalized_plan.execution_mode == "hardware_required"
    assert validation.normalized_plan.output_mode == "transcode_output"
    assert str(tmp_path / "config" / "Transcode_Output") in validation.output_path


def test_cpu_budget_is_shared_across_parallel_jobs(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(transcoding, "effective_cpu_count", lambda: 8.0)
    app_settings = SimpleNamespace(
        transcoding=SimpleNamespace(
            cpu_budget_percent=90,
            cpu_parallel_jobs=2,
            gpu_parallel_jobs_per_device=1,
        )
    )

    capacity = transcoding.transcode_capacity(_settings(tmp_path), app_settings)

    assert capacity["cpu_threads"] == 7
    assert capacity["cpu_parallel_jobs"] == 2
    assert capacity["cpu_threads_per_job"] == 3


@pytest.mark.parametrize("encoder, profile, expected", [
    ("hevc_videotoolbox", "Main", "main"),
    ("hevc_videotoolbox", "Main 10", "main10"),
    ("hevc_nvenc", "Main 10", "main10"),
    ("hevc_vaapi", "Main", "main"),
    ("hevc_vaapi", "Main 10", "main10"),
    ("libx265", "Main", "main"),
    ("h264_videotoolbox", "High", "high"),
    ("libx264", "Baseline", "baseline"),
    ("h264_qsv", "Main", "main"),
    ("hevc_videotoolbox", "1", "1"),
    ("libx265", "main444-10", "main444-10"),
])
def test_command_translates_source_profile_for_encoder(encoder, profile, expected) -> None:
    arguments = []
    decision = TranscodeStreamPlan(stream_index=0, action="encode", encoder=encoder, profile=profile)
    transcoding._append_stream_options(arguments, "v", 0, decision, VideoStream(), "preserve")
    assert arguments[arguments.index("-profile:v:0") + 1] == expected
    assert decision.profile == profile


@pytest.mark.parametrize("kind,source_type", [("v", VideoStream), ("a", AudioStream), ("s", SubtitleStream)])
@pytest.mark.parametrize("container", ["mp4", "mkv"])
def test_copy_stream_can_override_unknown_language(kind, source_type, container) -> None:
    arguments = []
    source = source_type(language="und")
    decision = TranscodeStreamPlan(stream_index=0, action="copy", language="en")
    transcoding._append_stream_options(arguments, kind, 0, decision, source, "preserve", container=container)
    assert arguments[arguments.index(f"-c:{kind}:0") + 1] == "copy"
    assert arguments[arguments.index(f"-metadata:s:{kind}:0") + 1] == "language=eng"
    assert source.language == "und"


def test_copy_stream_does_not_emit_encoder_profile() -> None:
    arguments = []
    decision = TranscodeStreamPlan(stream_index=0, action="copy", profile="Main")
    transcoding._append_stream_options(arguments, "v", 0, decision, VideoStream(), "preserve")
    assert "-profile:v:0" not in arguments


@pytest.mark.parametrize("target_mode", ["local", "automatic"])
def test_validation_keeps_video_speed_preset_for_auto_resolved_encoder(monkeypatch, tmp_path, target_mode) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.container = "mkv"
        plan.target_mode = target_mode
        # The file-detail UI validates plans without a concrete encoder so the
        # target worker resolves it; the user-facing speed preset must survive.
        plan.video_streams[0].codec = "hevc"
        plan.video_streams[0].encoder = None
        plan.video_streams[0].crf = 23
        plan.video_streams[0].preset = "slow"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.normalized_plan.video_streams[0].encoder == "libx265"
    assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-crf:v:0") + 1] == "23"
    preset_index = validation.ffmpeg_arguments.index("-preset:v:0")
    assert validation.ffmpeg_arguments[preset_index + 1] == "slow"


def test_resolution_drops_preset_chosen_for_a_different_explicit_encoder() -> None:
    capabilities = _selection_capabilities()
    capabilities.encoders.append(TranscodeEncoderCapability(name="libx264", codec="h264"))
    plan = TranscodePlan(container="mkv", target_mode="automatic", video_streams=[
        TranscodeStreamPlan(stream_index=0, action="encode", codec="h264", encoder="libx264", preset="slow"),
    ])
    resolved, errors = transcoding.resolve_transcode_plan_encoders(plan, capabilities, force_auto=True)

    assert not errors
    assert resolved.video_streams[0].encoder == "h264_nvenc"
    assert resolved.video_streams[0].preset is None


@pytest.mark.parametrize(("encoder", "preset", "expected"), [
    (None, "ultrafast", None),
    (None, "p5", "p5"),
    ("h264_nvenc", "p4", "p4"),
])
def test_automatic_hardware_speed_preset(monkeypatch, tmp_path, encoder, preset, expected):
    capabilities = _selection_capabilities()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *a, **kw: capabilities)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.container = "mkv"
        plan.target_mode = "automatic"
        plan.execution_mode = "hardware_required"
        plan.target_device_id = "nvidia"
        plan.audio_streams = []
        plan.subtitle_streams = []
        video = plan.video_streams[0]
        video.encoder = encoder
        video.preset = preset
        result = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert result.valid, result.errors
        assert result.normalized_plan.video_streams[0].encoder == "h264_nvenc"
        assert result.normalized_plan.video_streams[0].preset == expected
        assert ("-preset:v:0" in result.ffmpeg_arguments) == (expected is not None)
        assert any("speed preset" in w for w in result.warnings) == (expected is None)


def test_validation_forwards_video_speed_preset(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.video_streams[0].preset = "slow"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    preset_index = validation.ffmpeg_arguments.index("-preset:v:0")
    assert validation.ffmpeg_arguments[preset_index + 1] == "slow"


@pytest.mark.parametrize(
    "transfer, pixel_format, bit_depth, primaries, hdr_type, target, expected",
    [
        ("bt709", "yuv420p10le", 10, "bt709", None, "preserve", "SDR"),
        (None, "yuv420p", 8, None, None, "preserve", "SDR"),
        ("unknown", "yuvj420p", None, None, None, "preserve", "SDR"),
        (None, "yuv420p10le", 10, None, None, "preserve", "Unknown"),
        (None, "yuv420p", 8, "bt2020", None, "preserve", "Unknown"),
        ("smpte2084", "yuv420p10le", 10, "bt2020", None, "preserve", "HDR10"),
        ("arib-std-b67", "yuv420p10le", 10, "bt2020", None, "preserve", "HLG"),
        ("smpte2084", "yuv420p10le", 10, "bt2020", "HDR10+", "preserve", "HDR10+"),
        ("bt709", "yuv420p", 8, "bt709", "Dolby Vision", "preserve", "Dolby Vision"),
        ("smpte2084", "yuv420p10le", 10, "bt2020", "HDR10", "sdr", "SDR"),
    ],
)
def test_dynamic_range_templates_use_selected_video_stream(
    tmp_path, transfer, pixel_format, bit_depth, primaries, hdr_type, target, expected,
) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.relative_path = "Source/Movie.mkv"
        media_file.video_streams.append(
            VideoStream(
                stream_index=10,
                codec="hevc",
                color_transfer=transfer,
                color_primaries=primaries,
                pix_fmt=pixel_format,
                bit_depth=bit_depth,
                hdr_type=hdr_type,
            )
        )
        plan = _compatibility_plan()
        plan.video_streams = [
            TranscodeStreamPlan(stream_index=0, action="drop"),
            plan.video_streams[0].model_copy(update={"stream_index": 10}),
        ]
        plan.dynamic_range = target
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{dynRange}]"
        plan.folder_format_enabled = True
        plan.folder_template_override = True
        plan.folder_template = "{folderName} [{dynRange}]"

        assert transcoding.render_output_filename(media_file, plan) == f"Movie [{expected}].mp4"
        assert transcoding.render_output_folder_name(media_file, plan) == f"Source [{expected}]"


def test_filename_template_can_include_selected_subtitle_languages(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.filename_template_override = False
        plan.include_subtitle_languages = True
        plan.external_subtitles = [ExternalSubtitlePlan(subtitle_id=1, action="encode", language="en")]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie [1920x1080, HDR10, H264] [en] [de, en].mp4"

    plan.filename_metadata_separator = ","
    assert transcoding.render_output_filename(media_file, plan) == "Movie [1920x1080, HDR10, H264] [en] [de,en].mp4"


def test_filename_language_tokens_support_iso_639_2_b_codes(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{audioLanguages}] [{subtitleLanguages}]"
        plan.filename_language_code_format = "iso_639_2"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie [eng] [ger].mp4"


def test_filename_template_uses_preferred_connector_release_year(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        library = db.get(Library, media_file.library_id)
        connection = ConnectorConnection(provider="jellyfin", name="Jellyfin", enabled=True)
        db.add(connection)
        db.flush()
        library.preferred_connector_connection_id = connection.id
        item = ConnectorItem(
            connection_id=connection.id,
            remote_id="movie-12",
            item_type="Movie",
            title="Movie",
            production_year=2014,
        )
        db.add(item)
        db.flush()
        db.add(ConnectorMediaMatch(
            connector_item_id=item.id,
            media_file_id=media_file.id,
            match_method="path",
            status="matched",
        ))
        db.commit()

        plan = _compatibility_plan()
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{releaseYear}, {resolution}]"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie [2014, 1920x1080].mp4"
    assert validation.normalized_plan.filename_release_year == 2014
    assert validation.normalized_plan.filename_movie_title == "Movie"
    plan.filename_template = "{movieTitle} ({releaseYear}) - {sourceName}"
    assert transcoding.render_output_filename(media_file, validation.normalized_plan.model_copy(update={"filename_template": plan.filename_template})) == "Movie (2014) - Movie.mp4"


@pytest.mark.parametrize("matched", [False, True])
def test_filename_template_falls_back_to_matched_legacy_jellyfin_year(monkeypatch, tmp_path, matched):
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        item = JellyfinItem(jellyfin_item_id="movie", item_type="Movie", title="Movie", production_year=2012)
        db.add(item)
        db.flush()
        db.add(JellyfinMediaMatch(
            media_file_id=media_file.id, jellyfin_item_id=item.id, match_method="path",
            status="matched" if matched else "unmatched",
        ))
        db.commit()

        plan = _compatibility_plan()
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} ({releaseYear})"
        settings = _settings(tmp_path)
        validation = transcoding.validate_transcode_plan(db, settings, media_file, plan)
        details = transcoding.get_file_transcode(db, settings, media_file)

    assert details.release_year == (2012 if matched else None)
    assert validation.output_filename == ("Movie (2012).mp4" if matched else "Movie.mp4")


def test_filename_template_uses_configured_resolution_category_label(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        settings = _settings(tmp_path)
        update_app_settings(
            db,
            AppSettingsUpdate(
                resolution_categories=[
                    {"id": "4k", "label": "UHD", "min_width": 3648, "min_height": 1600},
                    {"id": "1080p", "label": "Full HD", "min_width": 1824, "min_height": 760},
                    {"id": "sd", "label": "SD", "min_width": 0, "min_height": 0},
                ]
            ),
            settings,
        )
        plan = _compatibility_plan()
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{resolutionCategory}]"
        plan.folder_format_enabled = True
        plan.folder_template_override = True
        plan.folder_template = "{resolutionCategory}"
        source_folder = Path(media_file.library.path) / "Season 1"
        source_folder.mkdir(parents=True)
        (source_folder / "Movie.mkv").write_bytes(b"source-video")
        media_file.relative_path = "Season 1/Movie.mkv"
        media_file.filename = "Movie.mkv"
        db.commit()

        validation = transcoding.validate_transcode_plan(db, settings, media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie [Full HD].mp4"
    assert Path(validation.output_path).parts[-2:] == ("Full HD", "Movie [Full HD].mp4")


def test_filename_template_supports_stream_and_episode_metadata(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.content_category = MediaContentCategory.bonus
        media_file.video_streams[0].frame_rate = 23.976
        media_file.video_streams[0].bit_depth = 10
        media_file.audio_streams[0].codec = "eac3"
        media_file.audio_streams[0].profile = "Dolby Digital Plus"
        media_file.audio_streams[0].spatial_audio_profile = "dolby_atmos"
        media_file.audio_streams[0].channels = 6
        media_file.audio_streams[0].channel_layout = "5.1"

        connection = ConnectorConnection(provider="jellyfin", name="Jellyfin", enabled=True)
        db.add(connection)
        db.flush()
        library = db.get(Library, media_file.library_id)
        library.preferred_connector_connection_id = connection.id
        item = ConnectorItem(
            connection_id=connection.id,
            remote_id="episode-23",
            item_type="Episode",
            title="Pilot",
            series_name="Example Show",
            parent_index_number=2,
            index_number=3,
        )
        db.add(item)
        db.flush()
        db.add(ConnectorMediaMatch(
            connector_item_id=item.id,
            media_file_id=media_file.id,
            match_method="path",
            status="matched",
        ))
        db.commit()

        plan = _compatibility_plan()
        plan.container = "mkv"
        plan.audio_streams[0].action = TranscodeStreamAction.copy
        plan.subtitle_streams[0].action = TranscodeStreamAction.copy
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{audioCodecs}, {audioProfiles}, {audioChannels}, {frameRate}, {bitDepth}, {subtitleFormats}, {seriesName}, S{seasonNumber}E{episodeNumber}, {episodeTitle}, {contentCategory}]"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie [EAC3, Dolby Atmos, 5.1, 23.976 fps, 10-bit, SRT, Example Show, S2E3, Pilot, bonus].mkv"
    assert validation.normalized_plan.filename_series_name == "Example Show"
    assert validation.normalized_plan.filename_season_number == 2
    assert validation.normalized_plan.filename_episode_number == 3
    assert validation.normalized_plan.filename_episode_title == "Pilot"


def test_custom_filename_template_requires_supported_tokens_only(tmp_path) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.filename_template_override = True
        plan.filename_template = "{sourceName} [{codec}] [{subtitleLanguages}]"
        assert transcoding.render_output_filename(media_file, plan) == "Movie [H264] [de].mp4"

        plan.filename_template = "[{codec}] {sourceName}"
        assert transcoding.render_output_filename(media_file, plan) == "[H264] Movie.mp4"
        plan.filename_template_explicit_source = True
        plan.filename_template = "[{codec}]"
        assert transcoding.render_output_filename(media_file, plan) == "[H264].mp4"
        plan.filename_template_explicit_source = False
        assert transcoding.render_output_filename(media_file, plan) == "Movie [H264].mp4"

        plan.filename_template = "[{unknown}]"
        try:
            transcoding.render_output_filename(media_file, plan)
        except ValueError as exc:
            assert "unknown" in str(exc)
        else:
            raise AssertionError("Unknown filename token was accepted")


def test_filename_cleanup_removes_bracketed_source_sections_and_supports_custom_regex(tmp_path) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.filename = "Movie [1080p] (WEB-DL).mkv"
        plan = _compatibility_plan()
        plan.filename_cleanup_preset = "square_and_round_brackets"
        assert transcoding.render_output_filename(media_file, plan) == "Movie [1920x1080, HDR10, H264] [en].mp4"

        plan.filename_cleanup_preset = "custom"
        plan.filename_cleanup_regex = r"\s*\[[^\]]*\]"
        assert transcoding.render_output_filename(media_file, plan) == "Movie (WEB-DL) [1920x1080, HDR10, H264] [en].mp4"

        plan.filename_cleanup_regex = "["
        try:
            transcoding.render_output_filename(media_file, plan)
        except ValueError as exc:
            assert "Invalid filename cleanup regex" in str(exc)
        else:
            raise AssertionError("Invalid filename cleanup regex was accepted")


def test_filename_and_direct_folder_formatting_can_be_enabled_independently(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        source_folder = Path(media_file.library.path) / "Shows" / "Season 1 [source]"
        source_folder.mkdir(parents=True)
        source_path = source_folder / "Movie.mkv"
        source_path.write_bytes(b"source-video")
        media_file.relative_path = "Shows/Season 1 [source]/Movie.mkv"
        media_file.filename = "Movie.mkv"
        db.commit()
        db.refresh(media_file)

        plan = _compatibility_plan()
        plan.filename_format_enabled = False
        plan.folder_format_enabled = True
        plan.folder_template_override = True
        plan.folder_template = "{folderName} [encoded]"
        plan.folder_cleanup_preset = "square_brackets"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.output_filename == "Movie.mp4"
    assert Path(validation.output_path).parts[-3:] == ("Shows", "Season 1 [encoded]", "Movie.mp4")
    assert "Season 1 [source]" not in Path(validation.output_path).parts

    plan.folder_template = "{folderName} [{audioLanguages}]"
    plan.filename_language_code_format = "iso_639_2"
    plan.folder_language_code_format = "iso_639_1"
    assert transcoding.render_output_folder_name(media_file, plan) == "Season 1 [en]"
    plan.folder_language_code_format = "iso_639_2"
    assert transcoding.render_output_folder_name(media_file, plan) == "Season 1 [eng]"


def test_formatting_defaults_follow_library_type(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        capabilities = _capabilities()
        movie_plan = transcoding._profile_plan(media_file, "compatibility", capabilities)
        media_file.library.type = LibraryType.series
        series_plan = transcoding._profile_plan(media_file, "compatibility", capabilities)

    assert movie_plan.filename_format_enabled is True
    assert movie_plan.folder_format_enabled is False
    assert series_plan.filename_format_enabled is False
    assert series_plan.folder_format_enabled is True


def test_validation_keeps_crf_and_hardware_cq_distinct(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    capabilities = _capabilities()
    hardware = next(item for item in capabilities.encoders if item.name == "h264_nvenc")
    hardware.available = True
    hardware.test_error = None
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = "h264_nvenc"
        plan.video_streams[0].crf = None
        plan.video_streams[0].cq = 21
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert "-cq:v:0" in validation.ffmpeg_arguments
    assert "-crf:v:0" not in validation.ffmpeg_arguments


def test_validation_resolves_codec_only_plan_to_available_hardware_encoder(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    capabilities = _capabilities()
    hardware = next(item for item in capabilities.encoders if item.name == "h264_nvenc")
    hardware.available = True
    hardware.test_error = None
    hardware.device_ids = ["cuda0"]
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.target_mode = "automatic"
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = None
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.normalized_plan.video_streams[0].codec == "h264"
    assert validation.normalized_plan.video_streams[0].encoder == "h264_nvenc"
    assert "-c:v:0" in validation.ffmpeg_arguments
    assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-c:v:0") + 1] == "h264_nvenc"


def test_validation_normalizes_bcp47_language_tags(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.audio_streams[0].language = "eng_US"
        plan.subtitle_streams[0].language = "de-DE"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert validation.valid is True
        assert validation.normalized_plan.audio_streams[0].language == "en-US"
        assert validation.normalized_plan.subtitle_streams[0].language == "de-DE"

        plan = _compatibility_plan()
        plan.audio_streams[0].language = "en--US"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
    assert validation.valid is False
    assert any("Invalid BCP 47" in error for error in validation.errors)


def test_validation_rejects_video_upscale_and_aspect_ratio_change(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.video_streams[0].width = 4000
        plan.video_streams[0].height = 2250
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert validation.valid is False
        assert any("only be downscaled" in error for error in validation.errors)

        plan.video_streams[0].width = 1280
        plan.video_streams[0].height = 720
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert validation.valid is True

        plan.video_streams[0].width = 1280
        plan.video_streams[0].height = 800
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is False
    assert any("aspect ratio" in error for error in validation.errors)


def test_copy_profile_preserves_hdr_and_storage_profile_keeps_static_signaling(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    capabilities = _capabilities()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        video = media_file.video_streams[0]
        video.bit_depth = 10
        video.pix_fmt = "yuv420p10le"
        video.color_primaries = "bt2020"
        video.color_transfer = "smpte2084"
        video.color_space = "bt2020nc"
        compatibility = transcoding.initial_transcode_presets(media_file, capabilities)["compatibility"]
        storage = transcoding.initial_transcode_presets(media_file, capabilities)["storage"]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, storage)

    assert compatibility.dynamic_range == "preserve"
    assert [stream.action for stream in compatibility.video_streams] == ["copy"]
    assert [stream.action for stream in compatibility.audio_streams] == ["copy"]
    assert [stream.action for stream in compatibility.subtitle_streams] == ["copy"]
    assert "-color_primaries:v:0" in validation.ffmpeg_arguments
    assert "bt2020" in validation.ffmpeg_arguments
    assert "-color_trc:v:0" in validation.ffmpeg_arguments
    assert "smpte2084" in validation.ffmpeg_arguments
    assert "-pix_fmt:v:0" in validation.ffmpeg_arguments
    assert "yuv420p10le" in validation.ffmpeg_arguments


def test_file_transcode_exposes_ffprobe_attachment_breakdown(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.raw_ffprobe_json = {
            "streams": [
                {
                    "index": 4,
                    "codec_type": "attachment",
                    "codec_name": "ttf",
                    "tags": {
                        "FILENAME": "Poster Font.ttf",
                        "MIMETYPE": "application/x-truetype-font",
                        "title": "Poster Font",
                    },
                }
            ]
        }
        db.commit()
        payload = transcoding.get_file_transcode(db, _settings(tmp_path), media_file)

    assert len(payload.attachments) == 1
    assert payload.attachments[0].stream_index == 4
    assert payload.attachments[0].filename == "Poster Font.ttf"
    assert payload.attachments[0].mimetype == "application/x-truetype-font"


def test_validation_maps_sidecars_cover_attachments_metadata_and_dispositions(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.has_embedded_cover = True
        media_file.embedded_cover_stream_index = 3
        db.commit()
        sidecar = media_file.external_subtitles[0]
        plan = _compatibility_plan()
        plan.container = "mkv"
        plan.subtitle_streams = [TranscodeStreamPlan(stream_index=2, action="copy")]
        plan.external_subtitles = [
            ExternalSubtitlePlan(subtitle_id=sidecar.id, action="encode", codec="srt", language="en")
        ]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.ffmpeg_arguments.count("-i") == 2
    assert "1:0" in validation.ffmpeg_arguments
    assert "0:t?" in validation.ffmpeg_arguments
    assert "0:3" in validation.ffmpeg_arguments
    assert "attached_pic" in validation.ffmpeg_arguments
    assert "-map_metadata" in validation.ffmpeg_arguments
    assert "-map_chapters" in validation.ffmpeg_arguments
    assert "-disposition:a:0" in validation.ffmpeg_arguments


def test_validation_blocks_container_codec_and_escaping_source(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.container = "webm"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert validation.valid is False
        assert any("not supported" in error for error in validation.errors)

        media_file.relative_path = "../outside.mkv"
        try:
            transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        except ValueError as exc:
            assert "escapes" in str(exc)
        else:
            raise AssertionError("Escaping source path was accepted")


def test_validation_refuses_existing_target_and_unavailable_hardware(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = "h264_nvenc"
        output = Path(transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan).output_path)
        output.write_bytes(b"do-not-overwrite")
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is False
    assert any("already exists" in error for error in validation.errors)
    assert any("failed its capability test" in error for error in validation.errors)
    assert output.read_bytes() == b"do-not-overwrite"


def test_capabilities_detect_and_smoke_test_dynamic_hardware_encoders(monkeypatch, tmp_path) -> None:
    def fake_run(arguments, **_kwargs):
        if "-version" in arguments:
            return SimpleNamespace(returncode=0, stdout="ffmpeg version test\n", stderr="")
        if "-encoders" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout=(
                    " V..... libx264 H.264\n"
                    " V..... mpeg2video MPEG-2 video\n"
                    " V..... mjpeg MJPEG\n"
                    " V..... h264_v4l2m2m V4L2 mem2mem H.264 encoder\n"
                ),
                stderr="",
            )
        if "-muxers" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout=" E  matroska Matroska\n E  mp4 MP4\n",
                stderr="",
            )
        if "-h" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout="  -preset <string> encoder preset\n  -cq <float> constant quality\n",
                stderr="",
            )
        if "h264_v4l2m2m" in arguments:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(arguments)

    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)
    capabilities = transcoding.get_transcode_capabilities(_settings(tmp_path), refresh=True)
    by_name = {encoder.name: encoder for encoder in capabilities.encoders}
    assert by_name["libx264"].hardware is False
    assert by_name["h264_v4l2m2m"].hardware is True
    assert by_name["h264_v4l2m2m"].tested is True
    assert by_name["h264_v4l2m2m"].available is True
    assert by_name["h264_v4l2m2m"].options == ["cq", "preset"]
    assert by_name["mpeg2video"].hardware is False
    assert by_name["mpeg2video"].available is True
    assert by_name["mjpeg"].hardware is False
    assert by_name["mjpeg"].available is True
    assert capabilities.dolby_vision_passthrough is True


def test_nvidia_device_detection_falls_back_to_cuda_driver_api(monkeypatch) -> None:
    class FakeFunction:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *arguments):
            return self.callback(*arguments)

    class FakeCuda:
        cuInit = FakeFunction(lambda _flags: 0)
        cuDeviceGetCount = FakeFunction(lambda count: count._obj.__setattr__("value", 1) or 0)
        cuDeviceGet = FakeFunction(lambda device, ordinal: device._obj.__setattr__("value", ordinal) or 0)
        cuDeviceGetName = FakeFunction(
            lambda buffer, _length, _device: buffer.__setattr__("value", b"NVIDIA GeForce RTX 3080") or 0
        )
        cuDeviceComputeCapability = FakeFunction(
            lambda major, minor, _device: (
                major._obj.__setattr__("value", 8)
                or minor._obj.__setattr__("value", 6)
                or 0
            )
        )
        cuDeviceTotalMem_v2 = FakeFunction(
            lambda total_memory, _device: total_memory._obj.__setattr__("value", 10240 * 1024 * 1024) or 0
        )

    loaded_libraries = []
    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)
    monkeypatch.setattr(transcoding, "_nvidia_smi_path", lambda: None)
    monkeypatch.setattr(
        transcoding.ctypes,
        "CDLL",
        lambda path: loaded_libraries.append(path) or FakeCuda(),
    )

    devices, error = transcoding._detect_nvidia_devices()

    assert error is None
    assert loaded_libraries == ["nvcuda.dll"]
    assert len(devices) == 1
    assert devices[0].id == "cuda0"
    assert devices[0].name == "NVIDIA GeForce RTX 3080"
    assert devices[0].compute_capability == "8.6"
    assert devices[0].memory_total_bytes == 10240 * 1024 * 1024


def test_cuda_smoke_test_does_not_require_a_linux_drm_render_node(monkeypatch) -> None:
    captured: list[list[str]] = []

    def fake_run(arguments, **_kwargs):
        captured.append(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    available, error = transcoding._test_hardware_encoder("ffmpeg-test", "h264_nvenc", device_id="cuda0")

    assert available is True
    assert error is None
    assert "cuda=cu:0" in captured[0]
    assert "-filter_hw_device" in captured[0]


def test_videotoolbox_smoke_test_uses_macos_system_memory(monkeypatch) -> None:
    captured: list[list[str]] = []

    def fake_run(arguments, **_kwargs):
        captured.append(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    available, error = transcoding._test_hardware_encoder("ffmpeg-test", "h264_videotoolbox")

    assert available is True
    assert error is None
    assert "h264_videotoolbox" in captured[0]
    assert "-init_hw_device" not in captured[0]
    assert "-vf" not in captured[0]


def test_storage_profile_prefers_videotoolbox_on_macos() -> None:
    capabilities = TranscodeCapabilitiesRead(
        ffmpeg_available=True,
        ffmpeg_path="ffmpeg-test",
        encoders=[
            TranscodeEncoderCapability(
                name="hevc_videotoolbox",
                codec="hevc",
                hardware=True,
                tested=True,
                available=True,
            ),
            TranscodeEncoderCapability(name="libx265", codec="hevc"),
        ],
    )

    plan = transcoding._profile_plan(_media_file_for_profile(), "storage", capabilities, execution_mode="hardware_required")

    assert plan.video_streams[0].encoder == "hevc_videotoolbox"


def _media_file_for_profile() -> SimpleNamespace:
    return SimpleNamespace(
        video_streams=[SimpleNamespace(stream_index=0)],
        audio_streams=[],
        subtitle_streams=[],
        primary_video_hdr_type=None,
    )


def test_macos_capabilities_expose_verified_videotoolbox_device(monkeypatch, tmp_path) -> None:
    def fake_run(arguments, **_kwargs):
        if "-version" in arguments:
            return SimpleNamespace(returncode=0, stdout="ffmpeg version test\n", stderr="")
        if "-encoders" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout=" V..... libx264 H.264\n V..... h264_videotoolbox VideoToolbox H.264\n"
                " V..... hevc_videotoolbox VideoToolbox HEVC\n",
                stderr="",
            )
        if "-muxers" in arguments:
            return SimpleNamespace(returncode=0, stdout=" E  matroska Matroska\n E  mp4 MP4\n", stderr="")
        if "-h" in arguments:
            return SimpleNamespace(returncode=0, stdout="  -cq <float> constant quality\n", stderr="")
        if "-c:v" in arguments:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(arguments)

    monkeypatch.setattr(transcoding, "_is_macos", lambda: True)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)
    capabilities = transcoding.get_transcode_capabilities(_settings(tmp_path), refresh=True)

    assert [device.id for device in capabilities.devices] == ["videotoolbox0"]
    assert capabilities.devices[0].status == "available"
    assert capabilities.devices[0].vendor == "apple"
    assert capabilities.devices[0].encoder_codecs == ["h264", "hevc"]


def test_windows_capabilities_expose_automatic_amf_device(monkeypatch, tmp_path) -> None:
    def fake_run(arguments, **_kwargs):
        if "-version" in arguments:
            return SimpleNamespace(returncode=0, stdout="ffmpeg version test\n", stderr="")
        if "-encoders" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout=" V..... libx264 H.264\n"
                " V..... h264_amf AMD AMF H.264\n"
                " V..... hevc_amf AMD AMF HEVC\n"
                " V..... h264_qsv Intel Quick Sync H.264\n",
                stderr="",
            )
        if "-muxers" in arguments:
            return SimpleNamespace(returncode=0, stdout=" E  matroska Matroska\n E  mp4 MP4\n", stderr="")
        if "-h" in arguments:
            return SimpleNamespace(returncode=0, stdout="  -preset <string> encoder preset\n", stderr="")
        if "-c:v" in arguments:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(arguments)

    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    capabilities = transcoding.get_transcode_capabilities(_settings(tmp_path), refresh=True)
    by_name = {encoder.name: encoder for encoder in capabilities.encoders}
    devices = {device.id: device for device in capabilities.devices}

    assert set(devices) == {"amf0", "qsv0"}
    assert devices["amf0"].vendor == "amd"
    assert devices["amf0"].status == "available"
    assert devices["amf0"].encoder_names == ["h264_amf", "hevc_amf"]
    assert devices["amf0"].device_class == "unknown"
    assert by_name["h264_amf"].device_ids == ["amf0"]
    assert by_name["hevc_amf"].device_ids == ["amf0"]
    assert devices["qsv0"].vendor == "intel"
    assert devices["qsv0"].status == "available"
    assert devices["qsv0"].encoder_names == ["h264_qsv"]
    assert by_name["h264_qsv"].device_ids == ["qsv0"]


def test_windows_d3d11_adapters_are_enumerated_with_physical_identity(monkeypatch) -> None:
    def fake_run(arguments, **_kwargs):
        init_argument = arguments[arguments.index("-init_hw_device") + 1]
        index = int(init_argument.rsplit(":", 1)[1])
        output = {
            0: "[AVHWDeviceContext] Using device 10de:2206 (NVIDIA GeForce RTX 3080).",
            1: "[AVHWDeviceContext] Using device 1002:164e (AMD Radeon(TM) Graphics).",
            # FFmpeg repeats the default adapter for an out-of-range ordinal.
            2: "[AVHWDeviceContext] Using device 10de:2206 (NVIDIA GeForce RTX 3080).",
        }.get(index, "")
        return SimpleNamespace(returncode=0, stdout="", stderr=output)

    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    adapters = transcoding._windows_d3d11_adapters("ffmpeg-test")

    assert adapters == (
        {
            "index": 0,
            "pci_id": "10de:2206",
            "name": "NVIDIA GeForce RTX 3080",
            "vendor": "nvidia",
            "device_class": "dedicated",
        },
        {
            "index": 1,
            "pci_id": "1002:164e",
            "name": "AMD Radeon(TM) Graphics",
            "vendor": "amd",
            "device_class": "integrated",
        },
    )


def test_windows_native_adapters_create_separate_amf_and_qsv_targets(monkeypatch) -> None:
    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)

    devices = transcoding._build_hardware_device_inventory(
        {"h264_amf", "h264_qsv"},
        (),
        [],
        native_adapters=(
            {
                "index": 0,
                "pci_id": "10de:2206",
                "name": "NVIDIA GeForce RTX 3080",
                "vendor": "nvidia",
                "device_class": "dedicated",
            },
            {
                "index": 1,
                "pci_id": "1002:164e",
                "name": "AMD Radeon(TM) Graphics",
                "vendor": "amd",
                "device_class": "integrated",
            },
            {
                "index": 2,
                "pci_id": "8086:56a6",
                "name": "Intel(R) Arc(TM) A310 Graphics",
                "vendor": "intel",
                "device_class": "dedicated",
            },
        ),
    )

    by_id = {device.id: device for device in devices}
    assert by_id["amf0"].native_device_index == 1
    assert by_id["amf0"].name == "AMD Radeon(TM) Graphics · AMF"
    assert by_id["amf0"].device_class == "integrated"
    assert "qsv0" in by_id
    assert by_id["qsv0"].native_device_index == 2
    assert by_id["qsv0"].vendor == "intel"


def test_windows_amf_probe_binds_native_adapter(monkeypatch) -> None:
    captured: list[str] = []

    def fake_run(arguments, **_kwargs):
        captured.extend(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    available, error = transcoding._test_hardware_encoder(
        "ffmpeg-test",
        "h264_amf",
        native_device_index=1,
    )

    assert available is True
    assert error is None
    init_index = captured.index("-init_hw_device")
    filter_index = captured.index("-filter_hw_device")
    assert ["-init_hw_device", "d3d11va=amf:1"] == captured[init_index : init_index + 2]
    assert ["-filter_hw_device", "amf"] == captured[filter_index : filter_index + 2]


def test_linux_capabilities_probe_each_render_node_and_bind_success(monkeypatch, tmp_path) -> None:
    first = tmp_path / "renderD128"
    second = tmp_path / "renderD129"
    first.touch()
    second.touch()

    def fake_run(arguments, **_kwargs):
        if "-version" in arguments:
            return SimpleNamespace(returncode=0, stdout="ffmpeg version test\n", stderr="")
        if "-encoders" in arguments:
            return SimpleNamespace(returncode=0, stdout=" V..... h264_vaapi VAAPI H.264\n", stderr="")
        if "-muxers" in arguments:
            return SimpleNamespace(returncode=0, stdout=" E  matroska Matroska\n E  mp4 MP4\n", stderr="")
        if "-h" in arguments:
            return SimpleNamespace(returncode=0, stdout="  -qp <int> quantizer\n", stderr="")
        if "-c:v" in arguments:
            if str(second) in " ".join(arguments):
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return SimpleNamespace(returncode=1, stdout="", stderr="first render node failed")
        raise AssertionError(arguments)

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "_is_windows", lambda: False)
    monkeypatch.setattr(
        transcoding,
        "_resolve_hardware_render_nodes",
        lambda _configured: (str(first), str(second)),
    )
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    capabilities = transcoding.get_transcode_capabilities(_settings(tmp_path), refresh=True)
    encoder = next(item for item in capabilities.encoders if item.name == "h264_vaapi")
    devices = {device.id: device for device in capabilities.devices}

    assert encoder.available is True
    assert encoder.device_ids == ["vaapi-renderD129"]
    assert devices["vaapi-renderD128"].status == "unavailable"
    assert devices["vaapi-renderD129"].status == "available"
    assert devices["vaapi-renderD129"].render_node == str(second)
    assert devices["vaapi-renderD129"].encoder_names == ["h264_vaapi"]


def test_linux_amd_apu_media_engine_uses_vaapi_render_node(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD128"
    render_node.touch()

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "_is_windows", lambda: False)
    monkeypatch.setattr(
        transcoding,
        "_linux_render_device_metadata",
        lambda _node: {
            "vendor": "amd",
            "name": "AMD integrated adapter",
            "driver": "amdgpu",
            "device_class": "integrated",
            "render_node": str(render_node),
        },
    )

    devices = transcoding._build_hardware_device_inventory(
        {"h264_qsv", "h264_vaapi"},
        (str(render_node),),
        [],
    )

    assert [(device.backend, device.vendor, device.device_class) for device in devices] == [
        ("vaapi", "amd", "integrated"),
    ]
    assert devices[0].render_node == str(render_node)


def test_linux_intel_cpu_igpu_media_engine_exposes_qsv_and_vaapi(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD129"
    render_node.touch()

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "_is_windows", lambda: False)
    monkeypatch.setattr(
        transcoding,
        "_linux_render_device_metadata",
        lambda _node: {
            "vendor": "intel",
            "name": "Intel integrated adapter",
            "driver": "i915",
            "device_class": "integrated",
            "render_node": str(render_node),
        },
    )

    devices = transcoding._build_hardware_device_inventory(
        {"h264_qsv", "h264_vaapi"},
        (str(render_node),),
        [],
    )

    assert {(device.backend, device.vendor, device.device_class) for device in devices} == {
        ("qsv", "intel", "integrated"),
        ("vaapi", "intel", "integrated"),
    }
    assert {device.render_node for device in devices} == {str(render_node)}


def test_linux_vendor_render_node_keeps_cpu_media_engine_visible_without_encoder_listing(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD128"
    render_node.touch()

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "_is_windows", lambda: False)
    monkeypatch.setattr(
        transcoding,
        "_linux_render_device_metadata",
        lambda _node: {
            "vendor": "intel",
            "name": "Intel integrated adapter",
            "driver": "i915",
            "device_class": "integrated",
            "render_node": str(render_node),
        },
    )

    devices = transcoding._build_hardware_device_inventory(
        {"libx264"},
        (str(render_node),),
        [],
    )

    assert [(device.backend, device.vendor, device.status) for device in devices] == [
        ("qsv", "intel", "not_detected"),
        ("vaapi", "intel", "not_detected"),
    ]


def test_linux_render_metadata_uses_uevent_when_sysfs_vendor_is_hidden(monkeypatch, tmp_path) -> None:
    def fake_read(path):
        if path.name == "uevent":
            return "PCI_ID=8086:46A6\nDRIVER=i915\n"
        return None

    monkeypatch.setattr(transcoding, "_read_optional_text", fake_read)

    # Keep symlink/exists lookups isolated too, regardless of the host's real GPU.
    real_path = transcoding.Path

    def isolated_path(value):
        return tmp_path / "drm" if str(value) == "/sys/class/drm" else real_path(value)

    monkeypatch.setattr(transcoding, "Path", isolated_path)
    metadata = transcoding._linux_render_device_metadata("/dev/dri/renderD128")

    assert metadata["vendor"] == "intel"
    assert metadata["driver"] == "i915"
    assert metadata["name"] == "Intel GPU (renderD128) · 8086:46A6"


def test_storage_profile_prefers_amf_on_windows(monkeypatch) -> None:
    capabilities = TranscodeCapabilitiesRead(
        ffmpeg_available=True,
        ffmpeg_path="ffmpeg-test",
        devices=[
            TranscodeHardwareDevice(
                id="amf0",
                name="AMD AMF (automatic)",
                vendor="amd",
                backend="amf",
                status="available",
                encoder_names=["hevc_amf"],
            )
        ],
        encoders=[
            TranscodeEncoderCapability(
                name="hevc_amf",
                codec="hevc",
                hardware=True,
                tested=True,
                available=True,
                device_ids=["amf0"],
            ),
            TranscodeEncoderCapability(name="libx265", codec="hevc"),
        ],
    )

    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_macos", lambda: False)
    plan = transcoding._profile_plan(
        _media_file_for_profile(),
        "storage",
        capabilities,
        execution_mode="hardware_required",
    )

    assert plan.video_streams[0].encoder == "hevc_amf"


def test_windows_validation_persists_automatic_amf_device(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    capabilities = TranscodeCapabilitiesRead(
        ffmpeg_available=True,
        ffmpeg_path="ffmpeg-test",
        devices=[
            TranscodeHardwareDevice(
                id="amf0",
                name="AMD AMF (automatic)",
                vendor="amd",
                backend="amf",
                status="available",
                encoder_names=["h264_amf"],
            )
        ],
        encoders=[
            TranscodeEncoderCapability(
                name="h264_amf",
                codec="h264",
                hardware=True,
                tested=True,
                available=True,
                device_ids=["amf0"],
            ),
            TranscodeEncoderCapability(name="aac", codec="aac"),
            TranscodeEncoderCapability(name="mov_text", codec="mov_text"),
        ],
    )
    monkeypatch.setattr(transcoding, "_is_windows", lambda: True)
    monkeypatch.setattr(transcoding, "_is_linux", lambda: False)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)

    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = "h264_amf"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.device_id == "amf0"
    assert validation.hardware_backend == "amf"
    assert "-filter_hw_device" not in validation.ffmpeg_arguments


def test_capabilities_expose_intel_hevc_and_av1_encoders(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD128"
    render_node.touch()
    encoder_names = [
        "h264_qsv",
        "hevc_qsv",
        "av1_qsv",
        "h264_vaapi",
        "hevc_vaapi",
        "av1_vaapi",
        "vp9_vaapi",
        "mjpeg_qsv",
        "mpeg2_qsv",
    ]

    def fake_run(arguments, **_kwargs):
        if "-version" in arguments:
            return SimpleNamespace(returncode=0, stdout="ffmpeg version test\n", stderr="")
        if "-encoders" in arguments:
            return SimpleNamespace(
                returncode=0,
                stdout=" V..... libx264 H.264\n"
                + "\n".join(f" V..... {name} Intel hardware encoder" for name in encoder_names),
                stderr="",
            )
        if "-muxers" in arguments:
            return SimpleNamespace(returncode=0, stdout=" E  matroska Matroska\n E  mp4 MP4\n", stderr="")
        if "-h" in arguments:
            return SimpleNamespace(returncode=0, stdout="  -preset <string> encoder preset\n", stderr="")
        if "-c:v" in arguments:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(arguments)

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)
    settings = _settings(tmp_path)
    settings.hardware_render_node = str(render_node)
    capabilities = transcoding.get_transcode_capabilities(settings, refresh=True)
    by_name = {encoder.name: encoder for encoder in capabilities.encoders}

    for name in encoder_names:
        assert by_name[name].hardware is True
        assert by_name[name].tested is True
        assert by_name[name].available is True
    assert by_name["hevc_qsv"].codec == "hevc"
    assert by_name["hevc_qsv"].quality_mode == "global_quality"
    assert by_name["av1_qsv"].codec == "av1"
    assert by_name["av1_vaapi"].quality_mode == "global_quality"
    assert by_name["av1_vaapi"].quality_max == 255
    assert by_name["mjpeg_qsv"].quality_default == 80


def test_intel_vaapi_probe_uses_drm_render_node_and_upload(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD128"
    render_node.touch()
    calls = []

    def fake_run(arguments, **_kwargs):
        calls.append(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    available, error = transcoding._test_hardware_encoder("ffmpeg-test", "h264_vaapi", str(render_node))

    assert available is True
    assert error is None
    assert calls == [
        [
            "ffmpeg-test",
            "-hide_banner",
            "-loglevel",
            "error",
            "-init_hw_device",
            f"vaapi=va:{render_node}",
            "-filter_hw_device",
            "va",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=256x256:d=0.1",
            "-vf",
            "format=nv12,hwupload",
            "-frames:v",
            "1",
            "-c:v",
            "h264_vaapi",
            "-qp",
            "23",
            "-f",
            "null",
            "-",
        ]
    ]


def test_intel_qsv_probe_uses_explicit_drm_render_node(monkeypatch, tmp_path) -> None:
    render_node = tmp_path / "renderD128"
    render_node.touch()
    calls = []

    def fake_run(arguments, **_kwargs):
        calls.append(arguments)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding.subprocess, "run", fake_run)

    available, error = transcoding._test_hardware_encoder("ffmpeg-test", "av1_qsv", str(render_node))

    assert available is True
    assert error is None
    assert "qsv=qs:hw,child_device=" + str(render_node) in calls[0]
    assert "-filter_hw_device" in calls[0]
    assert calls[0][calls[0].index("-filter_hw_device") + 1] == "qs"
    assert "format=nv12,hwupload=extra_hw_frames=16" in calls[0]
    assert "-global_quality" in calls[0]


def test_intel_hardware_plan_initializes_device_and_uploads_frames(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    render_node = tmp_path / "renderD128"
    render_node.touch()
    capabilities = _capabilities()
    capabilities.encoders.append(
        TranscodeEncoderCapability(
            name="h264_vaapi",
            codec="h264",
            hardware=True,
            tested=True,
            available=True,
        )
    )
    capabilities.encoders.append(
        TranscodeEncoderCapability(
            name="h264_qsv",
            codec="h264",
            hardware=True,
            tested=True,
            available=True,
        )
    )
    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = "h264_vaapi"
        settings = _settings(tmp_path)
        settings.hardware_render_node = str(render_node)
        validation = transcoding.validate_transcode_plan(db, settings, media_file, plan)
        plan.video_streams[0].encoder = "h264_qsv"
        validation_qsv = transcoding.validate_transcode_plan(db, settings, media_file, plan)

    assert validation.valid is True
    assert "-init_hw_device" in validation.ffmpeg_arguments
    assert f"vaapi=va:{render_node}" in validation.ffmpeg_arguments
    assert "-filter_hw_device" in validation.ffmpeg_arguments
    filter_index = validation.ffmpeg_arguments.index("-filter:v:0")
    assert validation.ffmpeg_arguments[filter_index + 1].endswith("format=nv12,hwupload")
    assert "-pix_fmt:v:0" not in validation.ffmpeg_arguments
    assert "-qp:v:0" in validation.ffmpeg_arguments
    assert "-crf:v:0" not in validation.ffmpeg_arguments
    assert "-preset:v:0" not in validation.ffmpeg_arguments
    assert f"qsv=qs:hw,child_device={render_node}" in validation_qsv.ffmpeg_arguments
    assert "-global_quality:v:0" in validation_qsv.ffmpeg_arguments
    assert "-crf:v:0" not in validation_qsv.ffmpeg_arguments
    qsv_filter_index = validation_qsv.ffmpeg_arguments.index("-filter:v:0")
    assert validation_qsv.ffmpeg_arguments[qsv_filter_index + 1].endswith("format=nv12,hwupload=extra_hw_frames=16")


def test_validation_uses_the_probed_render_node_for_automatic_selection(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    render_node = tmp_path / "renderD129"
    render_node.touch()
    capabilities = _capabilities()
    capabilities.devices = [
        TranscodeHardwareDevice(
            id="vaapi-renderD129",
            name="AMD GPU (renderD129)",
            vendor="amd",
            backend="vaapi",
            render_node=str(render_node),
            status="available",
            encoder_names=["h264_vaapi"],
        )
    ]
    capabilities.encoders.append(
        TranscodeEncoderCapability(
            name="h264_vaapi",
            codec="h264",
            hardware=True,
            tested=True,
            available=True,
            device_ids=["vaapi-renderD129"],
        )
    )
    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)

    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].encoder = "h264_vaapi"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is True
    assert validation.device_id == "vaapi-renderD129"
    assert f"vaapi=va:{render_node}" in validation.ffmpeg_arguments
    assert any("format=nv12,hwupload" in argument for argument in validation.ffmpeg_arguments)


def test_vaapi_codec_native_quality_option_is_used(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    render_node = tmp_path / "renderD128"
    render_node.touch()
    capabilities = _capabilities()
    capabilities.encoders.append(
        TranscodeEncoderCapability(
            name="av1_vaapi",
            codec="av1",
            hardware=True,
            tested=True,
            available=True,
            quality_mode="global_quality",
            quality_min=1,
            quality_max=255,
            quality_default=80,
            quality_step=1,
        )
    )
    monkeypatch.setattr(transcoding, "_is_linux", lambda: True)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_required"
        plan.video_streams[0].codec = "av1"
        plan.video_streams[0].encoder = "av1_vaapi"
        plan.video_streams[0].crf = None
        plan.video_streams[0].cq = 80
        settings = _settings(tmp_path)
        settings.hardware_render_node = str(render_node)
        validation = transcoding.validate_transcode_plan(db, settings, media_file, plan)

    assert validation.valid is True
    assert "-global_quality:v:0" in validation.ffmpeg_arguments
    assert "-qp:v:0" not in validation.ffmpeg_arguments


def test_dolby_vision_generation_is_not_pretended(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.dynamic_range = "dolby_vision"
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)

    assert validation.valid is False
    assert any("detected Dolby Vision source" in error for error in validation.errors)
    assert any("does not synthesize Dolby Vision" in error for error in validation.errors)


def test_progress_falls_back_to_video_frames_when_ffmpeg_time_is_unavailable() -> None:
    job = TranscodeJob(processed_seconds=0, progress_percent=0)
    transcoding._update_progress(job, {"frame": "240", "out_time_us": "N/A", "out_time_ms": "N/A", "speed": "N/A"}, 100, frame_rate=24, elapsed=5)
    assert job.processed_seconds == 10
    assert job.progress_percent == 10
    assert job.speed == "2.00x"
    assert job.eta_seconds == 45


def test_progress_prefers_reported_time_and_speed_over_frame_estimate() -> None:
    job = TranscodeJob(processed_seconds=0, progress_percent=0)
    transcoding._update_progress(job, {"frame": "240", "out_time_us": "20000000", "speed": "4.0x"}, 100, frame_rate=24, elapsed=10)
    assert job.processed_seconds == 20
    assert job.progress_percent == 20
    assert job.speed == "4.00x"
    assert job.eta_seconds == 20


def test_progress_handles_invalid_values_and_never_regresses() -> None:
    job = TranscodeJob(processed_seconds=10, progress_percent=10)
    transcoding._update_progress(job, {"out_time_us": "nan", "out_time_ms": "-1", "frame": "120", "speed": "inf"}, 100, frame_rate=24, elapsed=5)
    assert job.processed_seconds == 10
    assert job.progress_percent == 10
    assert job.eta_seconds == 45
    transcoding._update_progress(job, {"frame": "999999", "speed": "N/A"}, 100, frame_rate=24, elapsed=5)
    assert job.progress_percent == 99.9


def test_progress_without_time_or_frame_rate_remains_unknown() -> None:
    job = TranscodeJob(processed_seconds=0, progress_percent=0)
    transcoding._update_progress(job, {"frame": "240", "speed": "N/A"}, 100, elapsed=5)
    assert job.progress_percent == 0
    assert job.speed is None
    assert job.eta_seconds is None


def test_transcode_speed_history_retains_whole_run_with_bounded_samples(monkeypatch) -> None:
    start = transcoding.utc_now()
    current = start
    monkeypatch.setattr(transcoding, "utc_now", lambda: current)
    job = TranscodeJob(speed="3.2x")
    for seconds in range(1200):
        current = start + timedelta(seconds=seconds)
        transcoding.record_transcode_speed(job, final=seconds == 1199)

    history = job.speed_history
    assert len(history) <= 96
    assert history[0] == [int(start.timestamp()), 3.2]
    assert history[-1] == [int(current.timestamp()), 3.2]
    assert all(later[0] - earlier[0] >= 10 for earlier, later in zip(history[:-2], history[1:-1]))


@pytest.mark.parametrize("failure", [None, "output_growth", "progress_flush", "progress_locked"])
def test_execution_preserves_source(monkeypatch, tmp_path, failure) -> None:
    import backend.app.models.access  # Register the job authority table for isolated test runs.

    factory = _session_factory()
    if failure in {"progress_flush", "progress_locked"}:
        @event.listens_for(factory, "after_flush")
        def fail_progress_flush(session, _flush_context):
            if any(isinstance(job, TranscodeJob) and job.progress_percent == 50 for job in session.dirty):
                if failure == "progress_locked":
                    import sqlite3

                    raise transcoding.OperationalError(None, None, sqlite3.OperationalError("database is locked"))
                raise RuntimeError("Unable to save progress")

    monkeypatch.setattr(transcoding, "SessionLocal", factory)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())

    class FakePipe:
        def __init__(self, lines=None, text="") -> None:
            self.lines = lines or []
            self.text = text

        def __iter__(self):
            for line in self.lines:
                yield line
                if line == "progress=continue\n":
                    with factory() as progress_db:
                        running = progress_db.get(TranscodeJob, job_id)
                        if failure == "progress_locked":
                            assert running.progress_percent == 0
                        else:
                            assert running.progress_percent == 50
                            assert running.processed_seconds == 60
                            assert running.speed is not None
                            assert running.eta_seconds is not None

        def read(self, _size=-1):
            text, self.text = self.text, ""
            return text

    class FakeProcess:
        def __init__(self, arguments, **kwargs) -> None:
            assert kwargs["shell"] is False
            Path(arguments[-1]).write_bytes(b"transcoded-result")
            self.stdout = FakePipe(["frame=720\n", "out_time_us=N/A\n", "speed=N/A\n", "progress=continue\n", "progress=end\n"])
            self.stderr = FakePipe(text="")
            self.returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr(transcoding.subprocess, "Popen", FakeProcess)

    with factory() as db:
        media_file = _media_file(db, tmp_path)
        source_path = Path(media_file.library_root.path) / media_file.relative_path
        source_before = source_path.read_bytes()
        plan = _compatibility_plan()
        plan.video_streams[0].frame_rate = 12
        job, _validation = transcoding.queue_transcode_job(
            db, _settings(tmp_path), media_file, plan,
            rule_snapshot={"rule": {"prevent_output_growth": True}} if failure == "output_growth" else None,
        )
        job_id = job.id
        output_path = Path(job.output_path_snapshot)

    library_id = transcoding.execute_transcode_job(job_id, is_cancel_requested=lambda _job_id: False)

    with factory() as db:
        completed = db.get(TranscodeJob, job_id)
        variant = db.scalar(select(TranscodeVariant).where(TranscodeVariant.job_id == job_id))
        assert completed is not None
        if failure in {"output_growth", "progress_flush"}:
            assert completed.status == JobStatus.failed
            expected_error = "Unable to save progress" if failure == "progress_flush" else "exceeded the source size"
            assert expected_error in completed.error
            assert variant is None
            assert not output_path.exists()
            assert not Path(completed.temporary_path).exists()
            assert source_path.read_bytes() == source_before
            return
        assert completed.status == JobStatus.completed
        assert completed.progress_percent == 100
        assert completed.result_size_bytes == len(b"transcoded-result")
        history_job = transcoding.list_transcode_jobs(db).items[0]
        assert history_job.source_size_snapshot == len(source_before)
        if failure != "progress_locked":
            assert history_job.speed_history and history_job.speed_history[0][1] > 0
        assert history_job.result_size_bytes == completed.result_size_bytes
        assert variant is not None
        assert variant.analysis_status == "awaiting_analysis"
        analyzed_output = MediaFile(
            library_id=completed.library_id,
            library_root_id=variant.library_root_id,
            relative_path=completed.output_relative_path,
            filename=Path(completed.output_relative_path).name,
            extension="mp4",
            size_bytes=output_path.stat().st_size,
            mtime=output_path.stat().st_mtime,
            scan_status=ScanStatus.ready,
        )
        db.add(analyzed_output)
        db.commit()
        assert transcoding.reconcile_transcode_variants(db, completed.library_id) == 1
        db.refresh(variant)
        db.refresh(completed)
        assert variant.output_file_id == analyzed_output.id
        assert variant.analysis_status == "ready"
        assert completed.result_file_id == analyzed_output.id
    assert library_id > 0
    assert source_path.read_bytes() == source_before
    assert output_path.read_bytes() == b"transcoded-result"


def test_startup_recovery_cancels_job_and_removes_temporary_output(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _validation = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        temporary_path = Path(job.temporary_path)
        temporary_path.write_bytes(b"partial")
        recovered = transcoding.recover_orphaned_transcode_jobs(db, resume=False)
        db.refresh(job)
        assert recovered == []
        assert job.status == JobStatus.canceled
    assert not temporary_path.exists()


@pytest.mark.parametrize("cancel_requested", [False, True])
def test_startup_recovery_requeues_interrupted_job_only_without_user_cancellation(
    monkeypatch, tmp_path, cancel_requested,
) -> None:
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = JobStatus.running
        job.cancellation_requested = cancel_requested
        job.progress_percent = 42
        job.processed_seconds = 30
        db.commit()

        recovered = transcoding.recover_orphaned_transcode_jobs(db, resume=True)
        if cancel_requested:
            assert recovered == []
            assert job.status == JobStatus.canceled
        else:
            assert recovered == [job.id]
            assert job.status == JobStatus.queued
            assert job.progress_percent == 0
            assert job.processed_seconds == 0


def test_transcode_process_drains_large_stderr_and_cancels_without_stdout() -> None:
    import subprocess
    import sys
    from time import monotonic

    from backend.app.utils.processes import drain_transcode_process

    process = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; sys.stderr.write('a' * 100000 + 'tail'); sys.stderr.flush(); time.sleep(20)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    started = monotonic()
    with drain_transcode_process(process, lambda: monotonic() - started >= 1) as read_diagnostics:
        assert process.wait(timeout=8) != 0
        stderr = read_diagnostics()
    assert len(stderr) == 32000
    assert stderr.endswith("tail")


def test_canceling_running_job_removes_partial_output(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "SessionLocal", factory)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())

    class FakePipe:
        def __iter__(self):
            return iter(["out_time_us=1000000\n"])

        def read(self, _size=-1):
            return ""

    class FakeProcess:
        def __init__(self, arguments, **_kwargs) -> None:
            Path(arguments[-1]).write_bytes(b"partial")
            self.stdout = FakePipe()
            self.stderr = FakePipe()
            self.returncode = None

        def terminate(self):
            self.returncode = -15

        def kill(self):
            self.returncode = -9

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            return self.returncode or 0

    monkeypatch.setattr(transcoding.subprocess, "Popen", FakeProcess)
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job_id = job.id
        output_path = Path(job.output_path_snapshot)
        temporary_path = Path(job.temporary_path)

    transcoding.execute_transcode_job(job_id, is_cancel_requested=lambda _job_id: True)
    with factory() as db:
        canceled = db.get(TranscodeJob, job_id)
        assert canceled is not None
        assert canceled.status == JobStatus.canceled
    assert not temporary_path.exists()
    assert not output_path.exists()


def test_transcode_trigger_queues_follow_up_when_scan_is_already_running(tmp_path) -> None:
    factory = _session_factory()
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        running = ScanJob(
            library_id=media_file.library_id,
            status=JobStatus.running,
            job_type="incremental",
            trigger_source=ScanTriggerSource.manual,
            scan_summary={},
        )
        db.add(running)
        db.commit()
        follow_up, created = queue_scan_job(
            db,
            media_file.library_id,
            "incremental",
            trigger_source=ScanTriggerSource.transcode,
            trigger_details={"transcode_job_id": 44},
        )

        assert created is True
        assert follow_up.id != running.id
        assert follow_up.status == JobStatus.queued
        assert follow_up.trigger_source == ScanTriggerSource.transcode


@pytest.mark.parametrize("retention_mode", ["age", "storage"])
def test_retention_removes_only_terminal_job_and_preserves_variant_and_media(monkeypatch, tmp_path, retention_mode) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = JobStatus.completed
        job.finished_at = utc_now() - timedelta(days=100)
        variant = TranscodeVariant(
            group_id=job.group_id,
            job_id=job.id,
            original_file_id=media_file.id,
            library_root_id=media_file.library_root_id,
            output_relative_path="Movie variant.mp4",
            output_filename="Movie variant.mp4",
            source_path_snapshot=job.source_path_snapshot,
            output_path_snapshot=str(Path(media_file.library_root.path) / "Movie variant.mp4"),
            analysis_status="ready",
            output_file_id=media_file.id,
        )
        db.add(variant)
        db.commit()
        variant_id = variant.id
        media_file_id = media_file.id

        assert _prune_transcode_history(
            db, days=90 if retention_mode == "age" else 0,
            storage_limit_bytes=0 if retention_mode == "age" else 1,
        ) == 1
        assert db.get(TranscodeJob, job.id) is None
        retained_variant = db.get(TranscodeVariant, variant_id)
        assert retained_variant is not None
        assert retained_variant.job_id is None
        assert retained_variant.source_path_snapshot == job.source_path_snapshot
        assert retained_variant.output_path_snapshot.endswith("Movie variant.mp4")
        assert db.get(MediaFile, media_file_id) is not None


def test_desktop_transcode_activity_counts_local_jobs_and_incoming_attempts(monkeypatch, tmp_path):
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        now = transcoding.utc_now()
        for number, (status, job_id) in enumerate(
            [("running", None), ("running", job.id), ("completed", None)], start=1,
        ):
            db.add(TranscodeRemoteAttempt(
                id=f"attempt-{number}", global_job_id=f"job-{number}", attempt_number=1,
                job_id=job_id, origin_installation_id="origin", target_installation_id="target",
                status=status, processing_phase="transcoding", progress_percent=42,
                source_filename="Remote Movie.mkv", source_sha256="0" * 64,
                workspace_path=str(tmp_path), lease_token="lease",
                lease_expires_at=now + timedelta(minutes=1), last_origin_contact_at=now,
            ))
        db.commit()

        activity = transcoding.desktop_transcode_activity(db)

    assert (activity.running, activity.waiting) == (1, 1)
    remote, local = activity.items
    assert remote.remote_worker and remote.filename == "Remote Movie.mkv"
    assert (remote.phase, remote.progress_percent) == ("transcoding", 42)
    assert not local.remote_worker and local.filename == Path(job.source_path_snapshot).name


def test_transcode_job_listing_includes_source_video_metadata(monkeypatch, tmp_path) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())

        page = transcoding.list_transcode_jobs(db, active_only=True)

    assert len(page.items) == 1
    assert page.items[0].source_video_codec == "hevc"
    assert page.items[0].source_dynamic_range == "HDR10"


@pytest.mark.parametrize("legacy_job", [False, True])
def test_transcode_history_preserves_original_codec_and_sdr_after_replacement(monkeypatch, tmp_path, legacy_job):
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        media_file.primary_video_codec = "h264"
        media_file.primary_video_hdr_type = None
        primary = min(media_file.video_streams, key=lambda stream: stream.stream_index)
        primary.codec = "h264"
        primary.color_transfer = "bt709"
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        if legacy_job:
            job.source_video_snapshot = None
            db.add(MediaFileHistory(
                library_id=media_file.library_id,
                media_file_id=media_file.id,
                relative_path=media_file.relative_path,
                filename=media_file.filename,
                captured_at=job.created_at - timedelta(seconds=1),
                capture_reason=MediaFileHistoryCaptureReason.scan_analysis,
                snapshot_hash="original",
                snapshot={
                    "size_bytes": media_file.size_bytes,
                    "mtime": media_file.mtime,
                    "video_codec": "h264",
                    "hdr_type": None,
                    "video_streams": [{"stream_index": 0, "codec": "h264", "color_transfer": "bt709"}],
                },
            ))
        job.status = JobStatus.completed
        job.output_mode = "replace_original"
        job.result_file_id = media_file.id
        media_file.primary_video_codec = "hevc"
        media_file.size_bytes -= 1
        db.commit()

        page = transcoding.list_transcode_jobs(db, status=JobStatus.completed)
        assert page.items[0].source_video_codec == "h264"
        assert page.items[0].source_dynamic_range == "SDR"


def test_transcode_listing_does_not_decode_unrelated_source_probe_json(monkeypatch, tmp_path) -> None:
    from sqlalchemy import text

    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        # A list needs codec/HDR only. Even unrelated malformed stored probe data
        # must not be decoded, retained, or prevent a status response.
        db.execute(text("UPDATE media_files SET raw_ffprobe_json = 'invalid-json'"))
        db.commit()
        db.expunge_all()
        page = transcoding.list_transcode_jobs(db, active_only=True)
        assert page.total == 1
        assert page.items[0].source_video_codec == "hevc"
        assert page.items[0].source_dynamic_range == "HDR10"
        assert not any(isinstance(item, MediaFile) for item in db.identity_map.values())


def _selection_capabilities():
    return TranscodeCapabilitiesRead(
        ffmpeg_available=True, ffmpeg_path="ffmpeg", platform="linux",
        devices=[
            TranscodeHardwareDevice(id="intel", name="Intel", vendor="intel", backend="qsv", status="available", encoder_names=["h264_qsv"]),
            TranscodeHardwareDevice(id="nvidia", name="NVIDIA", vendor="nvidia", backend="cuda", status="available", encoder_names=["h264_nvenc", "hevc_nvenc"]),
        ],
        encoders=[
            TranscodeEncoderCapability(name=name, codec=codec, hardware=True, tested=True, available=True, device_ids=[device])
            for name, codec, device in [("h264_qsv", "h264", "intel"), ("h264_nvenc", "h264", "nvidia"), ("hevc_nvenc", "hevc", "nvidia")]
        ],
    )


def test_automatic_device_supports_all_output_codecs():
    capabilities = _selection_capabilities()
    plan = TranscodePlan(container="mkv", video_streams=[
        TranscodeStreamPlan(stream_index=0, action="encode", codec="h264"),
        TranscodeStreamPlan(stream_index=1, action="encode", codec="hevc"),
    ])
    device = transcoding._automatic_plan_device(plan, capabilities, source_codecs={0: "h264", 1: "hevc"})
    assert device == "nvidia"
    resolved, errors = transcoding.resolve_transcode_plan_encoders(plan, capabilities, target_device_id=device)
    assert not errors
    assert [item.encoder for item in resolved.video_streams] == ["h264_nvenc", "hevc_nvenc"]
    assert resolved.target_device_id is None
    capabilities.encoders[-1].available = False
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={}) is None


@pytest.mark.parametrize("hardware_available", [True, False])
def test_hardware_preferred_validates_with_hardware_or_cpu(monkeypatch, tmp_path, hardware_available):
    capabilities = _capabilities()
    capabilities.encoders[-1].available = hardware_available
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: capabilities)
    with _session_factory()() as db:
        source = _media_file(db, tmp_path)
        plan = _compatibility_plan()
        plan.execution_mode = "hardware_preferred"
        plan.video_streams = [TranscodeStreamPlan(stream_index=0, action="encode", codec="h264")]
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), source, plan)

    assert validation.valid, validation.errors
    assert validation.normalized_plan.video_streams[0].encoder == ("h264_nvenc" if hardware_available else "libx264")
    assert validation.hardware_backend == ("cuda" if hardware_available else None)
    assert validation.device_id == ("cuda0" if hardware_available else "cpu")


def test_automatic_selection_prefers_nvenc_and_respects_explicit_encoder():
    capabilities = _selection_capabilities()
    plan = TranscodePlan(container="mkv", video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="h264")])
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={}) == "nvidia"
    assert transcoding._automatic_plan_device(
        plan, capabilities, source_codecs={}, device_load={"device:nvidia": 1},
    ) == "intel"
    plan.video_streams[0].encoder = "h264_qsv"
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={}) == "intel"


def test_automatic_selection_uses_matching_benchmark_not_other_codec():
    from backend.app.schemas.transcoding import TranscodeCapabilityMatrixRead
    capabilities = _selection_capabilities()
    plan = TranscodePlan(container="mkv", video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="h264")])
    from backend.app.services.transcode_matrix import transcode_capability_fingerprint
    matrix = TranscodeCapabilityMatrixRead(status="completed", capability_fingerprint=transcode_capability_fingerprint(capabilities), matrices=[
        dict(device_id=f"device:{device}", device_name=device, backend=backend, tested_at=utc_now(), cells=[
            dict(decode_codec="hevc", encode_codec="h264", status="hardware", encoder=encoder,
                 parallel_benchmark=dict(baseline_median_seconds=seconds)),
        ]) for device, backend, encoder, seconds in [("intel", "qsv", "h264_qsv", 1), ("nvidia", "cuda", "h264_nvenc", 3)]
    ])
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={0: "hevc"}, matrix=matrix) == "intel"
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={0: "av1"}, matrix=matrix) == "nvidia"

    matrix.capability_fingerprint = "outdated-environment"
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={0: "hevc"}, matrix=matrix) == "nvidia"


def test_gpu_capacity_shares_render_node_and_uses_codec_override(monkeypatch, tmp_path):
    from backend.app.schemas.app_settings import TranscodingSettingsRead
    from backend.app.schemas.transcoding import TranscodeCapabilityMatrixRead
    from backend.app.services import transcode_matrix

    capabilities = _selection_capabilities()
    intel = next(device for device in capabilities.devices if device.id == "intel")
    intel.render_node = "/dev/dri/renderD128"
    capabilities.devices.append(intel.model_copy(update={"id": "vaapi", "backend": "vaapi"}))
    group_id = "render:/dev/dri/renderD128"
    matrix = TranscodeCapabilityMatrixRead(
        status="completed", capability_fingerprint=transcode_matrix.transcode_capability_fingerprint(capabilities),
        matrices=[dict(device_id=group_id, device_name="Intel", backend="qsv + vaapi", tested_at=utc_now(), cells=[
            dict(decode_codec="hevc", encode_codec="h264", status="hardware", encoder="h264_qsv", max_parallel_jobs=3),
        ])],
    )
    monkeypatch.setattr(transcode_matrix, "load_transcode_matrix", lambda _: matrix)
    plan = TranscodePlan(container="mkv", video_streams=[
        TranscodeStreamPlan(stream_index=0, action="encode", codec="h264", encoder="h264_qsv"),
    ])
    preferences = TranscodingSettingsRead()
    args = (_settings(tmp_path), capabilities)
    group, directions = transcode_matrix.gpu_job_directions(*args, "intel", plan, {0: "hevc"})
    assert group == group_id
    assert transcode_matrix.gpu_job_limit(preferences, group, directions) == 3
    plan.video_streams[0].encoder = "h264_vaapi"
    group, directions = transcode_matrix.gpu_job_directions(*args, "vaapi", plan, {0: "hevc"})
    assert group == group_id
    preferences.gpu_parallel_overrides = {group_id: {"hevc:h264": 4}}
    assert transcode_matrix.gpu_job_limit(preferences, group, directions) == 4
    preferences.gpu_parallel_overrides[group_id]["hevc:h264"] = 3
    assert transcode_matrix.gpu_job_limit(preferences, group, directions) == 3
    group, directions = transcode_matrix.gpu_job_directions(*args, "vaapi", plan, {0: "vp9"})
    assert transcode_matrix.gpu_job_limit(preferences, group, directions) == 1


@pytest.mark.parametrize("locked", [False, True])
def test_waiting_gpu_job_uses_changed_limit_on_next_reservation(monkeypatch, tmp_path, locked):
    from backend.app.schemas.app_settings import AppSettingsUpdate
    from backend.app.services import runtime as runtime_module
    from backend.app.services.app_settings import update_app_settings

    factory = _session_factory()
    settings = _settings(tmp_path)
    capabilities = _selection_capabilities()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_: capabilities)
    monkeypatch.setattr(runtime_module, "get_transcode_capabilities", lambda *_: capabilities)
    monkeypatch.setattr(runtime_module, "SessionLocal", factory)
    monkeypatch.setattr(runtime_module, "get_federation_state", lambda *_: {"installation_id": "local"})
    runtime = runtime_module.ScanRuntimeManager(settings)
    monkeypatch.setattr(runtime, "request_history_storage_refresh", lambda: None)

    with factory() as db:
        source = _media_file(db, tmp_path)
        plan = TranscodePlan(container="mkv", video_streams=[
            TranscodeStreamPlan(stream_index=0, action="encode", codec="h264"),
        ])
        job, _ = transcoding.queue_transcode_job(db, settings, source, plan)
        job_id = job.id
        group_id = f"device:{job.device_id}"
        direction = f"{source.video_streams[0].codec}:h264"
        update_app_settings(db, AppSettingsUpdate(transcoding={
            "gpu_parallel_overrides": {group_id: {direction: 4}},
        }), settings)

    requested = []

    def reserve(_db, *, slots, **_kwargs):
        requested.append(slots)
        if len(requested) == 1:
            if locked:
                import sqlite3

                raise runtime_module.OperationalError(None, None, sqlite3.OperationalError("database is locked"))
            raise runtime_module.FederationError("Busy", status_code=409)
        runtime.transcode_shutting_down = True
        raise runtime_module.FederationError("Busy", status_code=409)

    def update_while_waiting(_seconds):
        with factory() as db:
            update_app_settings(db, AppSettingsUpdate(transcoding={
                "gpu_parallel_overrides": {group_id: {direction: 3}},
            }), settings)

    monkeypatch.setattr(runtime_module, "reserve_resource", reserve)
    monkeypatch.setattr(runtime_module.time, "sleep", update_while_waiting)
    runtime._run_transcode_job(job_id)
    assert requested == [runtime_module.GPU_SLOT_BUDGET // 4, runtime_module.GPU_SLOT_BUDGET // 3]


@pytest.mark.parametrize("explicit_device, expected_valid", [(None, True), ("intel", False)])
def test_validation_uses_common_device_and_rejects_unprobed_explicit_choice(tmp_path, monkeypatch, explicit_device, expected_valid):
    capabilities = _selection_capabilities()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args: capabilities)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        plan = TranscodePlan(container="mkv", execution_mode="hardware_required", target_device_id=explicit_device,
            video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="hevc", profile="Main")])
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        assert validation.valid is expected_valid
        if expected_valid:
            assert validation.device_id == "nvidia"
            assert "hevc_nvenc" in validation.ffmpeg_arguments
            assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-profile:v:0") + 1] == "main"
        else:
            assert any("No available hardware encoder" in error for error in validation.errors)


def test_automatic_selection_rejects_unprobed_encoder():
    capabilities = _selection_capabilities()
    for encoder in capabilities.encoders:
        encoder.tested = False
    plan = TranscodePlan(container="mkv", video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="h264")])
    assert transcoding._automatic_plan_device(plan, capabilities, source_codecs={}) is None


@pytest.mark.parametrize("status", [JobStatus.completed, JobStatus.failed, JobStatus.canceled])
def test_delete_terminal_transcode_job_preserves_variant_and_files(monkeypatch, tmp_path, status) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = status
        output_path = tmp_path / "Movie variant.mp4"
        output_path.write_bytes(b"output-video")
        variant = TranscodeVariant(
            group_id=job.group_id, job_id=job.id, original_file_id=media_file.id,
            library_root_id=media_file.library_root_id,
            output_relative_path="Movie variant.mp4", output_filename="Movie variant.mp4",
            source_path_snapshot=job.source_path_snapshot, output_path_snapshot=str(output_path),
            analysis_status="ready", output_file_id=media_file.id,
        )
        db.add(variant)
        db.commit()
        job_id, variant_id, file_id = job.id, variant.id, media_file.id
        source_path = Path(job.source_path_snapshot)
        source_bytes = source_path.read_bytes()

        transcoding.delete_transcode_job(db, job_id)

        assert db.get(TranscodeJob, job_id) is None
        retained = db.get(TranscodeVariant, variant_id)
        assert retained is not None
        assert retained.job_id is None
        assert db.get(MediaFile, file_id) is not None
        assert source_path.read_bytes() == source_bytes
        assert output_path.read_bytes() == b"output-video"


@pytest.mark.parametrize("status", [JobStatus.queued, JobStatus.running])
def test_delete_transcode_job_rejects_active_runs(monkeypatch, tmp_path, status) -> None:
    factory = _session_factory()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = status
        db.commit()
        with pytest.raises(ValueError, match="Active transcoding jobs cannot be deleted"):
            transcoding.delete_transcode_job(db, job.id)
        assert db.get(TranscodeJob, job.id) is not None


def test_delete_transcode_job_rejects_unknown_run() -> None:
    with _session_factory()() as db:
        with pytest.raises(LookupError, match="Transcoding job not found"):
            transcoding.delete_transcode_job(db, 999)


@pytest.mark.parametrize("mode", ["hardware_required", "cpu_only"])
def test_av1_software_support_does_not_claim_hardware_or_use_codec_as_encoder(tmp_path, monkeypatch, mode):
    capabilities = _capabilities()
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args: capabilities)
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        plan = TranscodePlan(container="mkv", execution_mode=mode,
            video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="av1")])
        validation = transcoding.validate_transcode_plan(db, _settings(tmp_path), media_file, plan)
        if mode == "cpu_only":
            assert validation.valid
            assert validation.normalized_plan.video_streams[0].encoder == "libsvtav1"
            assert validation.ffmpeg_arguments[validation.ffmpeg_arguments.index("-c:v:0") + 1] == "libsvtav1"
        else:
            assert not validation.valid
            assert any("software encoder libsvtav1; choose CPU-only" in error for error in validation.errors)
            assert not any("Requested encoder is not provided" in error for error in validation.errors)
            assert not validation.ffmpeg_arguments
            assert not validation.ffmpeg_command


def test_av1_hardware_selected_when_device_probe_passed():
    capabilities = _selection_capabilities()
    capabilities.devices[1].encoder_names.append("av1_nvenc")
    capabilities.encoders.append(TranscodeEncoderCapability(
        name="av1_nvenc", codec="av1", hardware=True, available=True, tested=True, device_ids=["nvidia"]))
    plan = TranscodePlan(container="mkv", video_streams=[TranscodeStreamPlan(stream_index=0, action="encode", codec="av1")])
    resolved, errors = transcoding.resolve_transcode_plan_encoders(plan, capabilities)
    assert not errors
    assert resolved.video_streams[0].encoder == "av1_nvenc"


@pytest.mark.parametrize("status", [JobStatus.running, JobStatus.canceled, JobStatus.failed, JobStatus.completed])
def test_recovery_frees_unexpired_reservations_of_terminal_jobs(tmp_path, monkeypatch, status):
    from backend.app.services.transcode_federation import reserve_resource
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = status
        db.commit()
        reservation = reserve_resource(db, owner_installation_id="local", resource_type="gpu",
            device_id="videotoolbox0", capacity=1, job_id=job.id, lease_seconds=3600)
        db.commit()
        transcoding.recover_orphaned_transcode_jobs(db, resume=True)
        db.refresh(reservation)
        assert reservation.status == "expired"
        replacement = reserve_resource(db, owner_installation_id="local", resource_type="gpu",
            device_id="videotoolbox0", capacity=1)
        assert replacement.status == "active"


def test_active_job_reservation_still_blocks_second_job(tmp_path, monkeypatch):
    from backend.app.services.transcode_federation import expire_resource_reservations, reserve_resource, FederationError
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with _session_factory()() as db:
        media_file = _media_file(db, tmp_path)
        job, _ = transcoding.queue_transcode_job(db, _settings(tmp_path), media_file, _compatibility_plan())
        job.status = JobStatus.running
        db.commit()
        reservation = reserve_resource(db, owner_installation_id="local", resource_type="gpu",
            device_id="videotoolbox0", capacity=1, job_id=job.id, lease_seconds=3600)
        db.commit()
        assert expire_resource_reservations(db, now=reservation.expires_at + timedelta(seconds=1)) == 0
        with pytest.raises(FederationError, match="busy"):
            reserve_resource(db, owner_installation_id="local", resource_type="gpu", device_id="videotoolbox0", capacity=1)
        db.refresh(reservation)
        assert reservation.status == "active"


@pytest.mark.parametrize("keep_original", [False, True])
def test_formatted_replacement_keeps_file_identity_and_optionally_archives_original(tmp_path, monkeypatch, keep_original):
    from backend.app.schemas.app_settings import AppSettingsUpdate
    from backend.app.services.app_settings import update_app_settings

    factory = _session_factory()
    settings = _settings(tmp_path)
    monkeypatch.setattr(transcoding, "get_transcode_capabilities", lambda *_args, **_kwargs: _capabilities())
    with factory() as db:
        media = _media_file(db, tmp_path)
        source = Path(media.library_root.path) / media.relative_path
        origin_folder = source.parent / "Old folder"
        origin_folder.mkdir()
        old_path = source.rename(origin_folder / source.name)
        media.relative_path = f"{origin_folder.name}/{source.name}"
        db.commit()
        update_app_settings(db, AppSettingsUpdate(transcoding={
            "replacement_trash_enabled": keep_original, "replacement_trash_directory": "Originals",
        }), settings)
        plan = _compatibility_plan().model_copy(update={
            "output_mode": "replace_original", "replacement_confirmed": True,
            "filename_template": "New {sourceName}", "filename_template_override": True,
            "folder_format_enabled": True, "folder_template_override": True,
            "folder_template": "{folderName} Converted",
        })
        job, _ = transcoding.queue_transcode_job(db, settings, media, plan)
        assert job.output_relative_path == "Old folder Converted/New Movie.mp4"
        result = Path(job.temporary_path)
        result.write_bytes(b"new result")
        output = Path(job.output_path_snapshot)

        # A new file appearing after queueing must neither be overwritten nor
        # cause the source to be retired.
        output.write_bytes(b"unrelated file")
        with pytest.raises(FileExistsError):
            with transcoding.publish_transcode_replacement(db, settings, job, media, result):
                pytest.fail("An existing target must prevent replacement")
        assert output.read_bytes() == b"unrelated file"
        assert old_path.read_bytes() == b"source-video"
        output.unlink()

        with pytest.raises(RuntimeError, match="database failure"):
            with transcoding.publish_transcode_replacement(db, settings, job, media, result):
                raise RuntimeError("database failure")
        assert old_path.read_bytes() == b"source-video"
        assert not output.exists()
        result.write_bytes(b"new result")

        media_id = media.id
        with transcoding.publish_transcode_replacement(db, settings, job, media, result):
            db.commit()
        assert not old_path.exists()
        assert output.read_bytes() == b"new result"
        assert db.get(MediaFile, media_id).relative_path == job.output_relative_path
        assert job.result_file_id == media_id
        archived = list((settings.config_path / "transcode-trash" / "Originals").glob("original-*/Movie.mkv"))
        assert [path.read_bytes() for path in archived] == ([b"source-video"] if keep_original else [])
