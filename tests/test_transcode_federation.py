from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.core.config import Settings
from backend.app.db.base import Base
from backend.app.models.entities import (
    AppSetting,
    TranscodeFederationMember,
    TranscodeRemoteAttempt,
    TranscodeTransfer,
)
from backend.app.schemas.transcoding import (
    TranscodeCapabilityMatrixRead,
    TranscodeFederationEndpointPreferenceUpdate,
    TranscodePlan,
    TranscodeStreamAction,
    TranscodeStreamPlan,
)
from backend.app.services import transcode_federation as federation
from backend.app.services import transcoding
from backend.app.utils.time import utc_now


def _session_factory() -> sessionmaker[Session]:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _settings(tmp_path: Path) -> Settings:
    config_path = tmp_path / "config"
    media_path = tmp_path / "media"
    config_path.mkdir()
    media_path.mkdir()
    return Settings(
        runtime_mode="desktop",
        config_path=config_path,
        media_root=media_path,
        ffmpeg_path="ffmpeg-test",
    )


def _cpu_plan(target_mode: str = "local") -> TranscodePlan:
    return TranscodePlan(
        profile="expert",
        container="mkv",
        execution_mode="cpu_only",
        target_mode=target_mode,
        video_streams=[
            TranscodeStreamPlan(
                stream_index=0,
                action=TranscodeStreamAction.encode,
                codec="h264",
                encoder="libx264",
            )
        ],
    )


def _candidate(
    installation_id: str,
    *,
    is_local: bool,
    speed_factor: float = 1.0,
    network_mbps: float = 100.0,
    active_jobs: int = 0,
) -> federation.WorkerCandidate:
    return federation.WorkerCandidate(
        installation_id=installation_id,
        display_name=installation_id,
        is_local=is_local,
        reachable=True,
        accept_jobs=True,
        capabilities={"encoders": [{"name": "libx264", "available": True}]},
        capability_matrix={},
        resources={"transcode_speed_factor": speed_factor, "parallel_jobs": 1},
        active_jobs=active_jobs,
        network_mbps=network_mbps,
    )


def _attempt(tmp_path: Path) -> TranscodeRemoteAttempt:
    now = utc_now()
    return TranscodeRemoteAttempt(
        id="attempt-1",
        global_job_id="global-1",
        attempt_number=1,
        origin_installation_id="origin-1",
        target_installation_id="target-1",
        plan=_cpu_plan().model_dump(mode="json"),
        source_snapshot={},
        source_filename="source.mkv",
        source_size_bytes=11,
        source_sha256="0" * 64,
        workspace_path=str(tmp_path),
        lease_token="lease",
        lease_expires_at=now + timedelta(minutes=2),
        last_origin_contact_at=now,
    )


def test_remote_attempt_processes_progress_and_prepares_result(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    session_factory = _session_factory()
    source = tmp_path / "source.mkv"
    source.write_bytes(b"test source")
    output = tmp_path / ".result.mkv.part"
    with session_factory() as db:
        attempt = _attempt(tmp_path)
        attempt.source_snapshot = {"duration_seconds": 2.0}
        db.add(attempt)
        db.flush()
        upload = federation.create_transfer(
            db, attempt, direction="upload", role="source", relative_name=source.name,
            local_path=source, total_bytes=source.stat().st_size,
            sha256=federation.sha256_file(source), chunk_size=1024,
        )
        upload.status = "complete"
        db.commit()

    command = [
        sys.executable, "-c",
        "from pathlib import Path; import sys; "
        "Path(sys.argv[1]).write_bytes(b'remuxed'); "
        "print('out_time_us=2000000\\nspeed=2x\\nprogress=end')",
        str(output),
    ]
    monkeypatch.setattr(federation, "SessionLocal", session_factory)
    monkeypatch.setattr(federation, "get_transcode_capabilities", lambda settings: None)
    monkeypatch.setattr(federation, "transcode_capacity", lambda settings: {"cpu_parallel_jobs": 1})
    monkeypatch.setattr(
        transcoding, "validate_transcode_plan",
        lambda *args, **kwargs: SimpleNamespace(
            valid=True, hardware_backend=None, ffmpeg_arguments=command,
        ),
    )
    federation.run_remote_attempt("attempt-1", settings)

    with session_factory() as db:
        attempt = db.get(TranscodeRemoteAttempt, "attempt-1")
        assert attempt.status == "result_ready", attempt.error
        assert attempt.processed_seconds == 2.0
        assert attempt.speed == "2.00x"
        assert attempt.progress_percent == 100
        assert attempt.result_size_bytes == len(b"remuxed")


def test_remote_media_object_exposes_nullable_library_root_identity(tmp_path: Path) -> None:
    media_file = federation._remote_media_object(_attempt(tmp_path))

    assert media_file.library_root_id is None
    assert media_file.library_root.path == str(tmp_path)


def test_member_read_handles_discovered_peer_without_capabilities() -> None:
    member = TranscodeFederationMember(
        id=1,
        installation_id="discovered-peer",
        federation_id="federation-1",
        display_name="Discovered peer",
        endpoint_urls=[],
        protocol_version=1,
        status="discovered",
        connection_status="discovered",
        reachable=False,
        accept_jobs=False,
        resources={},
        capabilities={},
        capability_matrix={},
        active_jobs=0,
        network_mbps=100.0,
    )

    result = federation._member_read(member)

    assert result.capabilities is None
    assert result.capability_matrix is None


def test_remote_member_capability_matrix_persists_remote_test_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    remote_matrix = TranscodeCapabilityMatrixRead(
        status="completed",
        tested_at=utc_now(),
        ffmpeg_version="ffmpeg version remote-test",
        matrices=[],
    )

    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.commit()
        member = TranscodeFederationMember(
            installation_id="remote-test-member",
            federation_id="federation-1",
            display_name="Remote test member",
            endpoint_urls=["http://remote-test-member:8091"],
            protocol_version=1,
            status="active",
            connection_status="offline",
            reachable=False,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix={},
            active_jobs=0,
            network_mbps=100.0,
            shared_secret="s" * 32,
        )
        db.add(member)
        db.commit()

        def fake_post_secure_member(
            _db: Session,
            _settings: Settings,
            _member: TranscodeFederationMember,
            route: str,
            payload: dict[str, object],
            *,
            timeout_seconds: float | None = None,
        ) -> dict[str, object]:
            assert route == "capability-matrix/test"
            assert payload == {"kind": "capability_matrix_test"}
            assert timeout_seconds is not None and timeout_seconds >= 300
            return {"capability_matrix": remote_matrix.model_dump(mode="json")}

        monkeypatch.setattr(federation, "_post_secure_member", fake_post_secure_member)

        result = federation.test_remote_member_capability_matrix(
            db,
            settings,
            member.installation_id,
        )

        assert result.status == "completed"
        assert member.capability_matrix["status"] == "completed"
        assert member.connection_status == "connected"
        assert member.reachable is True
        assert member.last_error is None


def test_remote_member_capability_matrix_progress_uses_secure_protocol(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)

    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.commit()
        member = TranscodeFederationMember(
            installation_id="remote-progress-member",
            federation_id="federation-1",
            display_name="Remote progress member",
            endpoint_urls=["http://remote-progress-member:8091"],
            protocol_version=1,
            status="active",
            connection_status="connected",
            reachable=True,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix={},
            active_jobs=0,
            network_mbps=100.0,
            shared_secret="s" * 32,
        )
        db.add(member)
        db.commit()

        def fake_post_secure_member(
            _db: Session,
            _settings: Settings,
            _member: TranscodeFederationMember,
            route: str,
            payload: dict[str, object],
            *,
            timeout_seconds: float | None = None,
        ) -> dict[str, object]:
            assert route == "capability-matrix/test/progress"
            assert payload == {"kind": "capability_matrix_test_progress"}
            assert timeout_seconds == 3.0
            return {"progress": {"running": True, "completed": 42, "total": 105}}

        monkeypatch.setattr(federation, "_post_secure_member", fake_post_secure_member)

        progress = federation.get_remote_member_capability_matrix_test_progress(
            db,
            settings,
            member.installation_id,
        )

        assert progress.running is True
        assert progress.completed == 42
        assert progress.total == 105


def test_federation_protocol_capability_matrix_test_runs_target_probe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.api import federation_routes

    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    remote_matrix = TranscodeCapabilityMatrixRead(status="completed")

    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.commit()
        member = TranscodeFederationMember(
            installation_id="protocol-test-member",
            federation_id=state["federation_id"],
            display_name="Protocol test member",
            status="active",
            shared_secret="s" * 32,
        )

        monkeypatch.setattr(
            federation_routes,
            "decrypt_member_request",
            lambda _db, _installation_id, _envelope: (member, {"kind": "capability_matrix_test"}),
        )
        monkeypatch.setattr(
            federation_routes,
            "run_transcode_matrix_test_if_changed",
            lambda _settings: remote_matrix,
        )
        monkeypatch.setattr(
            federation_routes,
            "encrypt_member_response",
            lambda _member, payload: payload,
        )

        result = federation_routes.federation_protocol_capability_matrix_test(
            envelope={},
            installation_id="protocol-test-origin",
            db=db,
            settings=settings,
        )

        assert result == {"capability_matrix": remote_matrix.model_dump(mode="json")}


def test_remote_member_capability_matrix_delegates_refresh_decision_to_peer(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    stored_matrix = TranscodeCapabilityMatrixRead(status="completed")

    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        member = TranscodeFederationMember(
            installation_id="completed-member",
            federation_id="federation-1",
            display_name="Completed member",
            endpoint_urls=["http://completed-member:8091"],
            status="active",
            connection_status="connected",
            reachable=True,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix=stored_matrix.model_dump(mode="json"),
            shared_secret="s" * 32,
        )
        db.add(member)
        db.commit()

        calls: list[tuple[str, dict[str, object]]] = []

        def fake_post_secure_member(
            _db: Session,
            _settings: Settings,
            _member: TranscodeFederationMember,
            route: str,
            payload: dict[str, object],
            **_kwargs: object,
        ) -> dict[str, object]:
            calls.append((route, payload))
            return {"capability_matrix": stored_matrix.model_dump(mode="json")}

        monkeypatch.setattr(
            federation,
            "_post_secure_member",
            fake_post_secure_member,
        )

        result = federation.test_remote_member_capability_matrix(
            db,
            settings,
            member.installation_id,
        )

        assert result.status == "completed"
        assert result.model_dump(mode="json") == stored_matrix.model_dump(mode="json")
        assert calls == [("capability-matrix/test", {"kind": "capability_matrix_test"})]
def test_federation_settings_expose_hostname_and_ip_pairing_endpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path).model_copy(
        update={
            "federation_port": 8091,
            "federation_advertise_urls": "https://worker.example.lan:9443,http://192.168.1.40:8091,http://[2001:db8::40]:8091,http://127.0.0.1:8091",
        }
    )

    monkeypatch.setattr(federation.psutil, "net_if_addrs", lambda: {})
    monkeypatch.setattr(federation.socket, "gethostname", lambda: "medialyze-nas")
    monkeypatch.setattr(federation.socket, "getfqdn", lambda: "medialyze-nas.local")

    def fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple[object, ...]]:
        return [
            (federation.socket.AF_INET, federation.socket.SOCK_STREAM, 6, "", ("192.168.1.20", 0)),
            (federation.socket.AF_INET, federation.socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
            (federation.socket.AF_INET6, federation.socket.SOCK_STREAM, 6, "", ("2001:db8::20", 0, 0, 0)),
            (federation.socket.AF_INET6, federation.socket.SOCK_STREAM, 6, "", ("fe80::20", 0, 0, 0)),
        ]

    monkeypatch.setattr(federation.socket, "getaddrinfo", fake_getaddrinfo)

    with SessionLocal() as db:
        result = federation.federation_settings_read(db, settings)
        state = federation.get_federation_state(db, settings)
        advertised = federation._local_advertised_endpoint_urls(settings, state)

    assert result.hostname_urls == [
        "https://worker.example.lan:9443",
        "http://medialyze-nas:8091",
        "http://medialyze-nas.local:8091",
    ]
    assert result.ip_urls == [
        "http://192.168.1.40:8091",
        "http://[2001:db8::40]:8091",
        "http://192.168.1.20:8091",
        "http://[2001:db8::20]:8091",
    ]
    assert set(result.hostname_urls + result.ip_urls).issubset(advertised)


def test_linux_desktop_advertises_active_interfaces_when_hostname_resolves_to_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(federation.sys, "platform", "linux")
    monkeypatch.setattr(federation.socket, "gethostname", lambda: "dev-pi")
    monkeypatch.setattr(federation.socket, "getfqdn", lambda: "dev-pi")
    monkeypatch.setattr(
        federation.socket, "getaddrinfo",
        lambda *args, **kwargs: [(federation.socket.AF_INET, 0, 0, "", ("127.0.1.1", 0))],
    )
    monkeypatch.setattr(federation.psutil, "net_if_addrs", lambda: {
        "eth0": [SimpleNamespace(family=federation.socket.AF_INET, address="192.168.178.150")],
        "wlan0": [SimpleNamespace(family=federation.socket.AF_INET, address="192.168.178.151")],
    })
    monkeypatch.setattr(federation.psutil, "net_if_stats", lambda: {
        "eth0": SimpleNamespace(isup=True), "wlan0": SimpleNamespace(isup=False),
    })

    settings = _settings(tmp_path).model_copy(update={"federation_port": 8091})
    state = {"endpoint_urls": ["http://100.67.27.75:8091"]}

    assert federation._local_network_endpoints(settings, state) == (
        ["http://dev-pi:8091"], ["http://100.67.27.75:8091", "http://192.168.178.150:8091"],
    )


def test_discovery_does_not_replace_paired_members_direct_connection_state() -> None:
    with _session_factory()() as db:
        descriptor = {"installation_id": "pi", "display_name": "DEV-PI", "accept_jobs": True}
        member = federation._upsert_member(db, descriptor, shared_secret="test-shared-key")
        db.flush()
        discovery = dict(descriptor, accept_jobs=False, endpoint_urls=["http://dev-pi:8091"])
        federation._upsert_member(db, discovery, connection_status="discovered", reachable=False)

        assert member.status == "active"
        assert member.connection_status == "connected"
        assert member.reachable is True
        assert member.accept_jobs is True
        assert member.endpoint_urls == ["http://dev-pi:8091"]


def test_federation_settings_expose_listener_failure(
    tmp_path: Path,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    runtime = SimpleNamespace(
        get_federation_listener_status=lambda: {
            "status": "error",
            "port": 8091,
            "error": "Federation listener is unavailable because port 8091 is already in use.",
        }
    )

    with SessionLocal() as db:
        result = federation.federation_settings_read(db, settings, runtime=runtime)

    assert result.listener_status == "error"
    assert result.listener_port == 8091
    assert result.listener_error == (
        "Federation listener is unavailable because port 8091 is already in use."
    )


def test_sync_marks_member_offline_when_heartbeat_route_is_not_supported(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)

    class FakeResponse:
        status_code = 404
        text = '{"detail":"Not Found"}'

        def raise_for_status(self) -> None:
            request = httpx.Request("POST", "http://old-listener:8091")
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError("404 Not Found", request=request, response=response)

    class FakeClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def post(self, *_args: object, **_kwargs: object) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(federation.httpx, "Client", FakeClient)
    monkeypatch.setattr(
        federation,
        "local_descriptor",
        lambda _db, _settings: {"installation_id": "local-installation"},
    )

    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        member = TranscodeFederationMember(
            installation_id="old-listener-member",
            federation_id=state["federation_id"],
            display_name="Old listener",
            endpoint_urls=["http://old-listener:8091"],
            protocol_version=1,
            status="active",
            connection_status="connected",
            reachable=True,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix={},
            shared_secret="s" * 32,
        )
        db.add(member)
        db.commit()

        with pytest.raises(federation.FederationError, match="older or different listener"):
            federation.sync_peer(db, settings, member.installation_id)

        assert member.connection_status == "offline"
        assert member.reachable is False
        assert "heartbeat" in (member.last_error or "")


def test_federation_listener_guard_explains_unavailable_operations() -> None:
    from backend.app.api import federation_routes

    runtime = SimpleNamespace(
        get_federation_listener_status=lambda: {
            "status": "error",
            "port": 8091,
            "error": "Federation listener is unavailable on port 8091.",
        }
    )

    with pytest.raises(federation.FederationError) as exc_info:
        federation_routes._ensure_federation_listener_ready(runtime)

    assert exc_info.value.status_code == 503
    assert str(exc_info.value) == "Federation listener is unavailable on port 8091."


def test_member_endpoint_probe_selects_best_route_and_persists_every_observation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    endpoints = [
        "http://slow-peer:8091",
        "http://fast-peer:8091",
        "http://low-latency-peer:8091",
    ]
    with SessionLocal() as db:
        member = TranscodeFederationMember(
            installation_id="probe-member",
            federation_id="federation-1",
            display_name="Probe member",
            endpoint_urls=endpoints,
            status="active",
            connection_status="connected",
            reachable=True,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix={},
            shared_secret="p" * 64,
        )
        db.add(member)
        db.commit()

        observations = {
            endpoints[0]: {"latency_ms": 5.0, "upload_mbps": 100.0, "download_mbps": 100.0, "throughput_mbps": 100.0, "score_ms": 85.0},
            endpoints[1]: {"latency_ms": 15.0, "upload_mbps": 1000.0, "download_mbps": 1000.0, "throughput_mbps": 1000.0, "score_ms": 23.0},
            endpoints[2]: {"latency_ms": 1.0, "upload_mbps": 50.0, "download_mbps": 50.0, "throughput_mbps": 50.0, "score_ms": 161.0},
        }
        calls: list[str] = []

        def fake_probe(
            _settings: Settings,
            _shared_secret: str,
            endpoint: str,
            **_kwargs: object,
        ) -> dict[str, float]:
            calls.append(endpoint)
            return observations[endpoint]

        monkeypatch.setattr(federation, "_probe_endpoint", fake_probe)

        result = federation.probe_member_endpoints(db, settings, member, force=True)

        assert calls == endpoints
        assert result["http://slow-peer:8091"]["reachable"] is True
        assert member.preferred_endpoint_url == "http://fast-peer:8091"
        assert member.network_latency_ms == 15.0
        assert member.network_mbps == 1000.0
        assert set(member.endpoint_metrics) == set(endpoints)
        assert all(item["reachable"] for item in member.endpoint_metrics.values())
        assert member.network_probe_at is not None

        federation._upsert_member(
            db,
            {
                "installation_id": member.installation_id,
                "federation_id": member.federation_id,
                "display_name": member.display_name,
                "endpoint_urls": endpoints,
                "network_mbps": 10.0,
            },
            shared_secret=member.shared_secret,
        )
        assert member.network_mbps == 1000.0

        member.network_probe_at = utc_now()
        federation._upsert_member(
            db,
            {
                "installation_id": member.installation_id,
                "federation_id": member.federation_id,
                "display_name": member.display_name,
                "endpoint_urls": [*endpoints, "http://new-peer:8091"],
            },
            shared_secret=member.shared_secret,
        )
        assert member.network_probe_at is None


def test_failed_endpoint_probes_use_backoff_until_the_route_is_due() -> None:
    endpoint = "http://temporarily-unavailable-peer:8091"
    member = TranscodeFederationMember(
        installation_id="backoff-member",
        federation_id="federation-1",
        display_name="Backoff member",
        endpoint_urls=[endpoint],
        status="active",
        connection_status="connected",
        reachable=True,
        shared_secret="b" * 64,
    )

    federation._record_endpoint_observation(
        member,
        endpoint,
        reachable=False,
        error="temporary failure",
    )

    metric = member.endpoint_metrics[endpoint]
    assert metric["failure_count"] == 1
    assert metric["next_probe_at"]
    assert federation._member_endpoint_probe_candidates(member) == []

    metric["next_probe_at"] = (utc_now() - timedelta(seconds=1)).isoformat()
    assert federation._member_endpoint_probe_candidates(member) == [endpoint]


def test_manual_federation_network_test_forces_all_connected_member_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path).model_copy(update={"federation_enabled": True})
    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.add_all([
            TranscodeFederationMember(
                installation_id="manual-test-member-a",
                federation_id="federation-1",
                display_name="Member A",
                endpoint_urls=["http://member-a:8091", "http://member-a-ip:8091"],
                status="active",
                connection_status="connected",
                reachable=True,
                shared_secret="a" * 64,
            ),
            TranscodeFederationMember(
                installation_id="manual-test-member-b",
                federation_id="federation-1",
                display_name="Member B",
                endpoint_urls=["http://member-b:8091"],
                status="active",
                connection_status="connected",
                reachable=True,
                shared_secret="b" * 64,
            ),
        ])
        db.commit()
        calls: list[tuple[str, bool, list[str] | None]] = []

        def fake_probe(
            _db: Session,
            _settings: Settings,
            member: TranscodeFederationMember,
            *,
            force: bool = False,
            endpoints: list[str] | None = None,
            **_kwargs: object,
        ) -> dict[str, dict[str, object]]:
            calls.append((member.installation_id, force, endpoints))
            return {endpoint: {"reachable": True} for endpoint in (endpoints or member.endpoint_urls)}

        monkeypatch.setattr(federation, "probe_member_endpoints", fake_probe)

        federation.test_federation_network(db, settings)

        assert calls == [
            ("manual-test-member-a", True, None),
            ("manual-test-member-b", True, None),
        ]


def test_secure_member_request_falls_back_after_the_preferred_endpoint_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    endpoints = ["http://unavailable-peer:8091", "http://available-peer:8091"]
    with SessionLocal() as db:
        member = TranscodeFederationMember(
            installation_id="fallback-member",
            federation_id="federation-1",
            display_name="Fallback member",
            endpoint_urls=endpoints,
            status="active",
            connection_status="connected",
            reachable=True,
            accept_jobs=True,
            resources={},
            capabilities={},
            capability_matrix={},
            shared_secret="f" * 64,
            preferred_endpoint_url=endpoints[0],
            network_probe_at=utc_now(),
        )
        db.add(member)
        db.commit()
        calls: list[str] = []

        class FakeResponse:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, object]:
                return federation.encrypt_secure_payload(member.shared_secret or "", {"ok": True})

        class FakeClient:
            def __init__(self, **_kwargs: object) -> None:
                pass

            def __enter__(self) -> "FakeClient":
                return self

            def __exit__(self, *_args: object) -> None:
                return None

            def post(self, url: str, **_kwargs: object) -> FakeResponse:
                calls.append(url)
                if "unavailable-peer" in url:
                    raise federation.httpx.HTTPError("connection refused")
                return FakeResponse()

        monkeypatch.setattr(federation.httpx, "Client", FakeClient)

        result = federation._post_secure_member(
            db,
            settings,
            member,
            "heartbeat",
            {"kind": "heartbeat"},
        )

        assert result == {"ok": True}
        assert calls == [
            "http://unavailable-peer:8091/api/transcoding/federation/protocol/heartbeat",
            "http://available-peer:8091/api/transcoding/federation/protocol/heartbeat",
        ]
        assert member.endpoint_metrics["http://unavailable-peer:8091"]["reachable"] is False
        assert member.endpoint_metrics["http://available-peer:8091"]["reachable"] is True
        assert member.preferred_endpoint_url == "http://available-peer:8091"


def test_favorite_endpoint_is_skipped_only_for_a_known_failure_with_a_reachable_alternative() -> None:
    favorite = "http://favorite-peer:8091"
    alternative = "http://alternative-peer:8091"
    member = TranscodeFederationMember(
        installation_id="favorite-member",
        federation_id="federation-1",
        display_name="Favorite member",
        endpoint_urls=[favorite, alternative],
        status="active",
        connection_status="connected",
        reachable=True,
        shared_secret="v" * 64,
        preferred_endpoint_url=alternative,
        favorite_endpoint_url=favorite,
        endpoint_metrics={
            favorite: {"reachable": False, "latency_ms": 2.0, "throughput_mbps": 1000.0},
            alternative: {"reachable": True, "latency_ms": 15.0, "throughput_mbps": 100.0},
        },
    )

    assert federation._ordered_member_endpoints(member) == [alternative, favorite]
    assert federation._select_best_member_endpoint(member) == alternative
    assert member.preferred_endpoint_url == alternative
    assert member.favorite_endpoint_url == favorite

    member.endpoint_metrics[favorite]["reachable"] = None
    assert federation._ordered_member_endpoints(member)[0] == favorite


def test_member_endpoint_preferences_persist_favorite_and_blocked_state(
    tmp_path: Path,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    favorite = "http://favorite-peer:8091"
    alternative = "http://alternative-peer:8091"
    with SessionLocal() as db:
        member = TranscodeFederationMember(
            installation_id="preference-member",
            federation_id="federation-1",
            display_name="Preference member",
            endpoint_urls=[favorite, alternative],
            status="active",
            connection_status="connected",
            reachable=True,
            shared_secret="w" * 64,
            endpoint_metrics={
                favorite: {"reachable": True, "latency_ms": 2.0, "throughput_mbps": 1000.0},
                alternative: {"reachable": True, "latency_ms": 15.0, "throughput_mbps": 100.0},
            },
        )
        db.add(member)
        db.commit()

        federation.update_member_endpoint_preference(
            db,
            settings,
            member.installation_id,
            TranscodeFederationEndpointPreferenceUpdate(endpoint=favorite, favorite=True),
        )
        assert member.favorite_endpoint_url == favorite
        assert member.preferred_endpoint_url == favorite

        federation.update_member_endpoint_preference(
            db,
            settings,
            member.installation_id,
            TranscodeFederationEndpointPreferenceUpdate(endpoint=favorite, blocked=True),
        )
        assert member.endpoint_metrics[favorite]["blocked"] is True
        assert member.preferred_endpoint_url == alternative
        assert member.favorite_endpoint_url == favorite

        federation.update_member_endpoint_preference(
            db,
            settings,
            member.installation_id,
            TranscodeFederationEndpointPreferenceUpdate(endpoint=favorite, blocked=False),
        )
        assert "blocked" not in member.endpoint_metrics[favorite]
        assert member.preferred_endpoint_url == favorite


def test_network_probe_protocol_returns_a_bounded_authenticated_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.api import federation_routes

    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    member = TranscodeFederationMember(
        installation_id="probe-target",
        federation_id="federation-1",
        display_name="Probe target",
        status="active",
        shared_secret="t" * 64,
    )
    payload = {
        "kind": "network_probe",
        "probe_id": "probe-1",
        "request_bytes": 3,
        "response_bytes": 5,
        "payload": federation.base64.urlsafe_b64encode(b"abc").decode("ascii"),
    }

    with SessionLocal() as db:
        monkeypatch.setattr(
            federation_routes,
            "decrypt_member_request",
            lambda _db, _installation_id, _envelope: (member, payload),
        )
        monkeypatch.setattr(
            federation_routes,
            "encrypt_member_response",
            lambda _member, response: response,
        )

        result = federation_routes.federation_protocol_network_probe(
            envelope={},
            installation_id="probe-origin",
            db=db,
            settings=settings,
        )

    assert result["kind"] == "network_probe_response"
    assert result["probe_id"] == "probe-1"
    assert result["request_bytes"] == 3
    assert result["response_bytes"] == 5
    assert len(federation.base64.urlsafe_b64decode(str(result["payload"]).encode("ascii"))) == 5


def test_probe_endpoint_measures_latency_and_both_transfer_directions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(tmp_path)
    secret = "m" * 64
    member = TranscodeFederationMember(shared_secret=secret)
    clock = iter([0.0, 0.01, 0.01, 0.07, 0.07, 0.13])

    class FakeResponse:
        def __init__(self, envelope: dict[str, object]) -> None:
            self.envelope = envelope

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, object]:
            return self.envelope

    class FakeClient:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def __enter__(self) -> "FakeClient":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def post(self, _url: str, *, json: dict[str, object], **_kwargs: object) -> FakeResponse:
            request = federation.decrypt_secure_payload(secret, json, seen_nonces=set())
            response = federation.network_probe_response(request)
            return FakeResponse(federation.encrypt_secure_payload(secret, response))

    monkeypatch.setattr(federation.httpx, "Client", FakeClient)
    monkeypatch.setattr(federation.time, "monotonic", lambda: next(clock))

    result = federation._probe_endpoint(
        settings,
        secret,
        "http://probe-peer:8091",
        origin_installation_id="origin",
    )

    assert result["latency_ms"] == pytest.approx(10.0)
    assert result["upload_mbps"] == pytest.approx(result["download_mbps"])
    assert result["throughput_mbps"] == pytest.approx(result["upload_mbps"])
    assert result["score_ms"] == pytest.approx(
        federation._endpoint_score_ms(result["latency_ms"], result["throughput_mbps"])
    )


def test_lan_discovery_excludes_the_local_installation_and_its_endpoints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _settings(tmp_path)
    descriptor = {
        "protocol_version": federation.PROTOCOL_VERSION,
        "installation_id": "local-installation",
        "federation_id": "federation-1",
        "display_name": "Local",
        "endpoint_urls": ["http://192.168.1.20:8091"],
    }
    remote = {
        "message": federation.DISCOVERY_MESSAGE,
        "protocol_version": federation.PROTOCOL_VERSION,
        "installation_id": "remote-installation",
        "federation_id": "federation-1",
        "display_name": "Remote",
        "endpoint_urls": ["http://192.168.1.21:8091"],
        "reachable": True,
    }
    responses = [
        (federation.discovery_payload(descriptor), ("192.168.1.20", 43211)),
        (remote, ("192.168.1.21", 43211)),
    ]

    class FakeSocket:
        def __enter__(self) -> "FakeSocket":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def setsockopt(self, *_args: object) -> None:
            return None

        def settimeout(self, *_args: object) -> None:
            return None

        def sendto(self, *_args: object) -> None:
            return None

        def recvfrom(self, _size: int) -> tuple[bytes, tuple[str, int]]:
            if not responses:
                raise federation.socket.timeout
            payload, address = responses.pop(0)
            return federation.json.dumps(payload).encode("utf-8"), address

    monkeypatch.setattr(federation.socket, "socket", lambda *_args, **_kwargs: FakeSocket())

    found = federation.discover_peers(settings, descriptor)

    assert [peer["installation_id"] for peer in found] == ["remote-installation"]


def test_federation_read_omits_paired_installations_from_lan_discovery(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    paired = {"installation_id": "paired", "display_name": "Paired"}
    known = {"installation_id": "known", "display_name": "Known"}
    with _session_factory()() as db:
        federation._upsert_member(db, paired, shared_secret="test-shared-key", reachable=False)
        federation._upsert_member(db, known, connection_status="discovered")
        db.commit()

        result = federation.federation_read(db, settings, [paired, known, known])

    assert {member.installation_id for member in result.members} == {"paired", "known"}
    assert [peer.installation_id for peer in result.discovered] == ["known"]


def test_federation_read_keeps_an_excluded_lan_peer_available_for_re_pairing(tmp_path: Path) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path).model_copy(update={"federation_enabled": True})
    discovered = {
        "installation_id": "remote-installation",
        "federation_id": "federation-1",
        "display_name": "Remote",
        "endpoint_urls": ["http://remote:8091"],
        "protocol_version": federation.PROTOCOL_VERSION,
        "reachable": True,
        "last_seen_at": None,
    }
    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        state["enabled"] = True
        state["excluded_installation_ids"] = ["remote-installation"]
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.add(
            TranscodeFederationMember(
                installation_id="remote-installation",
                federation_id="federation-1",
                display_name="Remote",
                endpoint_urls=["http://remote:8091"],
                protocol_version=federation.PROTOCOL_VERSION,
                status="excluded",
                connection_status="offline",
                reachable=False,
                accept_jobs=False,
                resources={},
                capabilities={},
                capability_matrix={},
                active_jobs=0,
                network_mbps=100.0,
            )
        )
        db.commit()

        result = federation.federation_read(db, settings, [discovered])

    assert result.members == []
    assert [peer.installation_id for peer in result.discovered] == ["remote-installation"]


def test_pairing_re_admits_a_previously_excluded_member(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path).model_copy(update={"federation_enabled": True})
    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        target_id = "target-peer"
        state["enabled"] = True
        state["excluded_installation_ids"] = [target_id]
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.commit()

        def fake_local_descriptor(_db: Session, _settings: Settings) -> dict:
            return {
                "protocol_version": federation.PROTOCOL_VERSION,
                "installation_id": state["installation_id"],
                "federation_id": state["federation_id"],
                "display_name": "Local",
                "endpoint_urls": [],
                "accept_jobs": True,
                "resources": {},
                "capabilities": {},
                "capability_matrix": {},
                "active_jobs": 0,
                "network_mbps": 100.0,
            }

        def fake_http_json(
            _settings: Settings,
            _endpoint: str,
            route: str,
            _payload: dict,
        ) -> dict:
            if route == "hello":
                return {
                    "protocol_version": federation.PROTOCOL_VERSION,
                    "installation_id": target_id,
                    "federation_id": state["federation_id"],
                    "display_name": "Target",
                    "endpoint_urls": ["http://target-peer:8091"],
                }
            assert route == "pair"
            return {
                "server_nonce": "server-nonce",
                "target": {
                    "protocol_version": federation.PROTOCOL_VERSION,
                    "installation_id": target_id,
                    "federation_id": state["federation_id"],
                    "display_name": "Target",
                    "endpoint_urls": ["http://target-peer:8091"],
                    "accept_jobs": True,
                    "resources": {},
                    "capabilities": {},
                    "capability_matrix": {},
                    "active_jobs": 0,
                    "network_mbps": 100.0,
                },
                "known_members": [],
            }

        monkeypatch.setattr(federation, "local_descriptor", fake_local_descriptor)
        monkeypatch.setattr(federation, "_http_json", fake_http_json)

        member = federation.pair_with_peer(
            db,
            settings,
            "http://target-peer:8091",
            "pairing-code",
        )

        refreshed_state = federation.get_federation_state(db, settings)
        assert target_id not in refreshed_state["excluded_installation_ids"]
        assert member.status == "active"


def test_federation_state_drops_its_own_exclusion(tmp_path: Path) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    with SessionLocal() as db:
        state = federation.get_federation_state(db, settings)
        local_id = state["installation_id"]
        state["excluded_installation_ids"] = [local_id, "other-peer", "other-peer"]
        db.get(AppSetting, federation.FEDERATION_STATE_KEY).value = state
        db.commit()

        refreshed_state = federation.get_federation_state(db, settings)

        assert refreshed_state["excluded_installation_ids"] == ["other-peer"]


def test_secure_envelope_rejects_tampering_stale_messages_and_replays() -> None:
    secret = "f" * 64
    envelope = federation.encrypt_secure_payload(
        secret,
        {"kind": "heartbeat", "value": 7},
        timestamp=1000,
        nonce=b"0123456789abcdef",
    )
    seen: set[str] = set()

    assert federation.decrypt_secure_payload(secret, envelope, now=1000, seen_nonces=seen) == {
        "kind": "heartbeat",
        "value": 7,
    }
    with pytest.raises(federation.FederationAuthenticationError, match="replay"):
        federation.decrypt_secure_payload(secret, envelope, now=1000, seen_nonces=seen)

    tampered = dict(envelope)
    tampered["ciphertext"] = federation.encrypt_secure_payload(
        secret,
        {"kind": "heartbeat", "value": 8},
        timestamp=1000,
        nonce=b"fedcba9876543210",
    )["ciphertext"]
    with pytest.raises(federation.FederationAuthenticationError):
        federation.decrypt_secure_payload(secret, tampered, now=1000)
    with pytest.raises(federation.FederationAuthenticationError, match="Stale"):
        federation.decrypt_secure_payload(secret, envelope, now=1401)


def test_pairing_code_state_keeps_stable_identity_and_rotates_future_pairings(tmp_path: Path) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    with SessionLocal() as db:
        first = federation.get_federation_state(db, settings)
        installation_id = first["installation_id"]
        old_code = first["pairing_code"]
        new_code, from_environment = federation.reset_pairing_code(db, settings)
        second = federation.get_federation_state(db, settings)

        assert not from_environment
        assert second["installation_id"] == installation_id
        assert new_code != old_code
        assert not federation.verify_pairing_code(settings, second, old_code)
        assert federation.verify_pairing_code(settings, second, new_code)


def test_pairing_code_is_six_digits_and_rotates_every_minute(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    SessionLocal = _session_factory()
    settings = _settings(tmp_path)
    clock = {"now": 960.25}
    monkeypatch.setattr(federation.time, "time", lambda: clock["now"])
    monkeypatch.setattr(federation, "_new_pairing_secret", lambda: "a" * 64)

    with SessionLocal() as db:
        first = federation.get_federation_state(db, settings)
        first_code = first["pairing_code"]
        assert len(first_code) == 6
        assert first_code.isascii() and first_code.isdecimal()
        assert federation.PAIRING_CODE_ROTATION_SECONDS == 60
        assert federation.pairing_code_expires_at() == 1020

        clock["now"] = 1019.99
        assert federation.get_federation_state(db, settings)["pairing_code"] == first_code

        clock["now"] = 1020.25
        second = federation.get_federation_state(db, settings)
        second_code = second["pairing_code"]
        assert second_code != first_code
        assert federation.verify_pairing_code(settings, second, second_code)

        assert federation.verify_pairing_code(settings, second, first_code)

        clock["now"] = 1050.25
        assert not federation.verify_pairing_code(settings, second, first_code)


def test_explicit_member_assignment_does_not_run_on_faster_local_worker(tmp_path: Path, monkeypatch):
    local = _candidate("nas", is_local=True)
    remote = _candidate("worker", is_local=False, speed_factor=10)
    monkeypatch.setattr(federation, "candidates_for_plan", lambda *_args: [local, remote])
    media = SimpleNamespace(size_bytes=3_368_755, duration_seconds=30.0)
    plan = _cpu_plan("member").model_copy(update={"target_member_id": "worker"})

    with _session_factory()() as db:
        selection = federation.choose_worker_for_media_file(db, _settings(tmp_path), media, plan)

    assert selection.candidate is remote


def test_hardware_preferred_picks_a_hardware_worker_then_falls_back_to_cpu():
    cpu = _candidate("local", is_local=True)
    remote = _candidate("remote", is_local=False, speed_factor=10)
    remote.capabilities["devices"] = [
        {"id": "cuda0", "name": "GPU", "vendor": "nvidia", "backend": "cuda", "status": "available"},
    ]
    remote.capabilities["encoders"].append({
        "name": "h264_nvenc", "available": True, "tested": True,
        "hardware": True, "device_ids": ["cuda0"],
    })
    plan = _cpu_plan("automatic").model_copy(update={"execution_mode": "hardware_preferred"})

    selection = federation.select_worker([cpu, remote], plan, source_size_bytes=1000, duration_seconds=60)
    assert selection.candidate is remote
    assert selection.resolved_plan.execution_mode == "hardware_required"
    assert selection.resolved_plan.video_streams[0].encoder == "h264_nvenc"

    remote.resources["resource_policy"] = {"gpu": {"cuda0": False}}
    selection = federation.select_worker([cpu, remote], plan, source_size_bytes=1000, duration_seconds=60)
    assert selection.candidate is cpu
    assert selection.resolved_plan.video_streams[0].encoder == "libx264"

    selection = federation.select_worker([remote], plan, source_size_bytes=1000, duration_seconds=60)
    assert selection.resolved_plan.execution_mode == "cpu_only"
    assert selection.resolved_plan.video_streams[0].encoder == "libx264"


def test_worker_selection_accounts_for_network_and_prefers_local_on_true_tie() -> None:
    plan = _cpu_plan()
    remote = _candidate("remote", is_local=False, speed_factor=0.05, network_mbps=1000)
    local = _candidate("local", is_local=True, speed_factor=2.0)

    selected = federation.select_worker(
        [local, remote],
        plan,
        source_size_bytes=100 * 1024 * 1024,
        duration_seconds=100,
    )
    assert selected.candidate.installation_id == "remote"
    assert selected.estimated_seconds > 0

    tie = federation.select_worker(
        [_candidate("remote", is_local=False), _candidate("local", is_local=True)],
        plan,
        source_size_bytes=0,
        duration_seconds=0,
    )
    assert tie.candidate.installation_id == "local"


def test_worker_selection_resolves_target_codec_against_selected_worker() -> None:
    plan = _cpu_plan(target_mode="automatic").model_copy(
        update={"execution_mode": "hardware_required"}
    )
    plan.video_streams[0].encoder = "h264_nvenc"
    candidate = federation.WorkerCandidate(
        installation_id="windows-worker",
        display_name="Windows worker",
        is_local=False,
        reachable=True,
        accept_jobs=True,
        capabilities={
            "platform": "win32",
            "encoders": [
                {
                    "name": "h264_qsv",
                    "codec": "h264",
                    "hardware": True,
                    "tested": True,
                    "available": True,
                    "device_ids": ["qsv0"],
                }
            ],
            "devices": [
                {
                    "id": "qsv0",
                    "name": "Intel Quick Sync",
                    "vendor": "intel",
                    "backend": "qsv",
                    "status": "available",
                    "encoder_names": ["h264_qsv"],
                }
            ],
        },
        capability_matrix={},
        resources={"parallel_jobs": 1},
    )

    selected = federation.select_worker(
        [candidate],
        plan,
        source_size_bytes=10,
        duration_seconds=10,
    )

    assert selected.resolved_plan is not None
    assert selected.resolved_plan.video_streams[0].codec == "h264"
    assert selected.resolved_plan.video_streams[0].encoder == "h264_qsv"


def test_transfer_names_are_relative_and_chunk_state_is_resumable(tmp_path: Path) -> None:
    assert federation.validate_transfer_name("subtitles/Movie.en.srt") == "subtitles/Movie.en.srt"
    for unsafe in ("../secret", r"..\secret", "C:secret", r"C:\secret", r"\\server\secret", "/etc/passwd"):
        with pytest.raises(federation.FederationError):
            federation.validate_transfer_name(unsafe)

    SessionLocal = _session_factory()
    source = tmp_path / "source.bin"
    source.write_bytes(b"hello world")
    target = tmp_path / "received.bin"
    with SessionLocal() as db:
        attempt = _attempt(tmp_path)
        db.add(attempt)
        db.flush()
        transfer = TranscodeTransfer(
            id=federation.transfer_id_for_attempt(attempt.id, "upload", "source"),
            attempt_id=attempt.id,
            direction="upload",
            role="source",
            relative_name="source.bin",
            total_bytes=source.stat().st_size,
            chunk_size=4,
            sha256=federation.sha256_file(source),
            local_path=str(target),
        )
        db.add(transfer)
        db.commit()

        for index in range(federation.chunk_count(transfer.total_bytes, transfer.chunk_size)):
            offset, data = federation.read_transfer_chunk(source, index, transfer.chunk_size, transfer.total_bytes)
            complete = federation.record_transfer_chunk(
                db,
                transfer,
                chunk_index=index,
                offset=offset,
                data=data,
                sha256=federation.hashlib.sha256(data).hexdigest(),
            )
            db.commit()
            if index < 2:
                assert not complete

        assert complete
        assert transfer.status == "complete"
        assert target.read_bytes() == source.read_bytes()
        assert federation.verify_transfer_checksum(transfer)


def test_resource_reservation_uses_capacity_and_releases_leases(tmp_path: Path) -> None:
    SessionLocal = _session_factory()
    with SessionLocal() as db:
        first = federation.reserve_resource(
            db,
            owner_installation_id="worker",
            resource_type="gpu",
            device_id="cuda0",
            capacity=1,
            lease_seconds=60,
        )
        db.commit()
        with pytest.raises(federation.FederationError, match="busy"):
            federation.reserve_resource(
                db,
                owner_installation_id="worker",
                resource_type="gpu",
                device_id="cuda0",
                capacity=1,
                lease_seconds=60,
            )
        federation.release_resource_reservation(db, first.id, lease_token=first.lease_token)
        db.commit()
        second = federation.reserve_resource(
            db,
            owner_installation_id="worker",
            resource_type="gpu",
            device_id="cuda0",
            capacity=1,
            lease_seconds=60,
        )
        assert second.status == "active"
