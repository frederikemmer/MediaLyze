from __future__ import annotations
from backend.app.services.access_jobs import record_job, admit_job

import logging
import os
import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import BoundedSemaphore, Lock, Timer
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from uuid import uuid4

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from tzlocal import get_localzone
from watchdog.events import FileMovedEvent, FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from backend.app.core.config import Settings
from backend.app.db.session import SessionLocal
from backend.app.models.entities import (
    ConnectorConnection,
    ConnectorSyncJob,
    JellyfinConnection,
    JellyfinSyncTriggerSource,
    JobStatus,
    Library,
    MediaFile,
    ScanJob,
    ScanMode,
    ScanTriggerSource,
    TranscodeAutomationRun,
    TranscodeFederationMember,
    TranscodeJob,
    TranscodeRule,
)
from backend.app.schemas.transcoding import TranscodePlan, TranscodeValidationRead
from backend.app.schemas.transcoding import TranscodeAutomationScope, TranscodeAutomationRunRead
from backend.app.schemas.history import (
    HistoryReconstructionJobStatus,
    HistoryReconstructionPhase,
    HistoryReconstructionStatusRead,
)
from backend.app.services.app_settings import get_app_settings
from backend.app.services.connector_credentials import read_connector_secret
from backend.app.services.connector_matching import (
    compare_legacy_jellyfin_matches,
)
from backend.app.services.connector_security import redact_connector_error
from backend.app.services.connector_service import is_legacy_default_connection
from backend.app.services.connector_sync import (
    claim_connector_sync_job,
    create_or_get_connector_sync_job,
    mirror_legacy_jellyfin_snapshot,
    recover_orphaned_connector_sync_jobs,
    request_connector_sync_cancellation,
    run_connector_recompute,
    run_connector_sync,
)
from backend.app.services.history_reconstruction import reconstruct_history_from_media_files
from backend.app.services.history_retention import (
    HistoryRetentionResult,
    apply_history_retention,
    has_active_scan_jobs,
    run_pending_history_compaction,
)
from backend.app.services.history_storage import get_history_storage
from backend.app.services.jellyfin_credentials import read_jellyfin_api_key
from backend.app.services.jellyfin_jobs import (
    cancel_queued_jellyfin_sync_job,
    create_or_get_jellyfin_sync_job,
    finish_jellyfin_sync_job,
    get_active_jellyfin_sync_job,
    mark_jellyfin_sync_cancellation_requested,
    mark_jellyfin_sync_job_running,
    recover_orphaned_jellyfin_sync_jobs,
    update_jellyfin_sync_job_progress,
)
from backend.app.services.jellyfin_matching import (
    recompute_jellyfin_matches,
    refresh_jellyfin_mapping_state,
)
from backend.app.services.jellyfin_progress import (
    jellyfin_cancellation_requested,
    request_jellyfin_cancellation,
    reset_jellyfin_cancellation,
)
from backend.app.services.jellyfin_sync import JellyfinSyncCancelled, run_jellyfin_sync
from backend.app.services.library_history_service import get_dashboard_history, get_library_history
from backend.app.services.library_service import get_library_summary
from backend.app.services.path_access import is_watch_supported_for_library
from backend.app.services.scanner import (
    execute_scan_job,
    queue_quality_recompute_job,
    queue_scan_job,
)
from backend.app.services.stats_cache import stats_cache
from backend.app.services.performance import observe_executor
from backend.app.services.telemetry import (
    send_current_telemetry_snapshot,
    send_initial_telemetry_snapshot,
    send_update_telemetry_snapshot,
)
from backend.app.services.transcode_matrix import GPU_SLOT_BUDGET, gpu_job_directions, gpu_job_limit, load_transcode_matrix
from backend.app.services.transcoding import (
    cancel_transcode_job,
    get_transcode_capabilities,
    execute_transcode_job,
    queue_transcode_job,
    reconcile_transcode_variants,
    recover_orphaned_transcode_jobs,
    transcode_capacity,
)
from backend.app.services.transcode_federation import (
    DiscoveryResponder,
    FederationError,
    choose_worker_for_media_file,
    cleanup_federation_attempts,
    execute_remote_transcode_job,
    TranscodeOriginShutdown,
    federation_enabled,
    queue_remote_transcode_job,
    release_resource_reservation,
    reserve_resource,
    run_remote_attempt,
    get_federation_state,
    sync_peer,
)
from backend.app.services.transcode_automation import (
    create_transcode_automation_run,
    finalize_transcode_automation_record,
    process_transcode_automation_run,
    recover_orphaned_transcode_automation_runs,
    request_transcode_automation_cancellation,
    serialize_transcode_automation_run,
)
from backend.app.services.update_status import check_for_updates
from backend.app.utils.time import utc_now

logger = logging.getLogger(__name__)

FEDERATION_PROTOCOL_START_TIMEOUT_SECONDS = 5.0


def _is_address_in_use(error: OSError) -> bool:
    return (
        getattr(error, "winerror", None) == 10048
        or getattr(error, "errno", None) in {48, 98, 10048}
    )


class ScanCancelPersistenceError(RuntimeError):
    def __init__(self, canceled_job_ids: list[int]) -> None:
        self.canceled_job_ids = canceled_job_ids
        super().__init__(
            "Scan cancellation was requested, but SQLite could not persist the canceled status because the database is busy."
        )


def _is_sqlite_database_locked(exc: OperationalError) -> bool:
    return "database is locked" in str(exc).lower()


def resolve_scheduler_timezone():
    configured_timezone = os.environ.get("TZ")
    if configured_timezone:
        try:
            return ZoneInfo(configured_timezone)
        except ZoneInfoNotFoundError:
            logger.warning("Ignoring invalid TZ value for scheduler timezone: %s", configured_timezone)

    try:
        return get_localzone()
    except Exception:
        logger.exception("Failed to resolve local scheduler timezone; falling back to UTC")
        return ZoneInfo("UTC")


class LibraryWatchHandler(FileSystemEventHandler):
    def __init__(self, runtime: "ScanRuntimeManager", library_id: int) -> None:
        self.runtime = runtime
        self.library_id = library_id

    def on_any_event(self, event: FileSystemEvent) -> None:
        self.runtime.handle_watch_event(self.library_id, event)


class ScanRuntimeManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.scheduler = BackgroundScheduler(timezone=resolve_scheduler_timezone())
        self.executor_max_workers = max(1, settings.scan_runtime_worker_count)
        self.executor = self._build_executor(self.executor_max_workers)
        # History reconstruction is a single-flight, write-heavy task. Keep it
        # off the scan workers so it cannot compete with per-file scan work.
        self.history_executor = self._build_history_executor()
        # Serialize reconstruction with retention, compression and VACUUM.
        # The lock is held only while one operation is actively using SQLite.
        self.history_maintenance_lock = Lock()
        self.history_retention_deferred = False
        self.connector_executor_max_workers = 2
        self.connector_executor = self._build_connector_executor(
            self.connector_executor_max_workers
        )
        # Transcoding is deliberately isolated from scan/maintenance workers.
        # The executor is created lazily so installations that never transcode
        # do not pay for another worker pool.
        self.transcode_executor: ThreadPoolExecutor | None = None
        self.transcode_executor_max_workers = 0
        self.transcode_cpu_parallel_jobs = 1
        self.transcode_cpu_slots = BoundedSemaphore(1)
        self.transcode_capacity_signature: tuple[object, ...] | None = None
        self.discovery_responder: DiscoveryResponder | None = None
        self.federation_protocol_server = None
        self.federation_protocol_thread: threading.Thread | None = None
        self.federation_protocol_status = "disabled"
        self.federation_protocol_error: str | None = None
        self.federation_protocol_port: int | None = None
        self.submitted_remote_attempt_ids: set[str] = set()
        self.cancel_requested_remote_attempt_ids: set[str] = set()
        self.federation_maintenance_submitted = False
        self.federation_network_probe_pending = True
        self.connector_futures: dict[int, Future] = {}
        self.maintenance_executor = self._build_maintenance_executor()
        # Inventory automation is isolated from scans/transcodes, but its
        # single worker is created only when the first run is requested.
        self.automation_executor: ThreadPoolExecutor | None = None
        self.lock = Lock()
        self.watch_observers: dict[int, tuple[tuple[str, ...], Observer]] = {}
        self.debounce_timers: dict[int, Timer] = {}
        self.watch_trigger_buffers: dict[int, dict] = {}
        self.active_library_ids: set[int] = set()
        self.submitted_job_ids: set[int] = set()
        self.cancel_requested_job_ids: set[int] = set()
        self.submitted_transcode_job_ids: set[int] = set()
        self.cancel_requested_transcode_job_ids: set[int] = set()
        self.submitted_automation_run_ids: set[int] = set()
        self.cancel_requested_automation_run_ids: set[int] = set()
        self.history_compaction_pending = False
        self.history_storage_refresh_submitted = False
        self.stats_warmup_timer: Timer | None = None
        self.telemetry_send_timer: Timer | None = None
        self.history_reconstruction_status = HistoryReconstructionStatusRead()
        self.jellyfin_match_recompute_submitted = False
        self.jellyfin_match_recompute_rerun = False
        self.jellyfin_match_recompute_status = "idle"
        self.jellyfin_match_recompute_last_error: str | None = None
        self.history_compression_submitted = False
        self.started = False
        self.transcode_shutting_down = False

    def start(self) -> None:
        self.refresh_worker_settings()
        with self.lock:
            if self.started:
                return
            self.scheduler.start()
            self.started = True
        self._ensure_history_maintenance_job()
        self._ensure_telemetry_job()
        self._ensure_update_check_jobs()
        self._recover_orphaned_jellyfin_sync_jobs()
        self._recover_orphaned_connector_sync_jobs()
        self.refresh_jellyfin_schedule()
        self.refresh_connector_schedules()
        self._recover_orphaned_jobs()
        recovered_transcode_jobs = self._recover_orphaned_transcode_jobs()
        self._refresh_federation_transport()
        self._ensure_federation_maintenance_job()
        self._recover_orphaned_transcode_automation_runs()
        for job_id in recovered_transcode_jobs:
            self._submit_transcode_job(job_id)
        self.refresh_transcode_automation_schedule()
        self.request_update_check()
        self.sync_all_libraries()
        self.maintenance_executor.submit(self.run_history_retention)
        self.request_initial_telemetry_send()
        self.request_telemetry_send()
        self.request_update_telemetry_send()
        self.request_stats_warmup()

    def stop(self) -> None:
        with self.lock:
            if not self.started:
                return
            self.started = False
            self.transcode_shutting_down = True

        for timer in self.debounce_timers.values():
            timer.cancel()
        self.debounce_timers.clear()
        if self.stats_warmup_timer is not None:
            self.stats_warmup_timer.cancel()
            self.stats_warmup_timer = None
        if self.telemetry_send_timer is not None:
            self.telemetry_send_timer.cancel()
            self.telemetry_send_timer = None
        self.watch_trigger_buffers.clear()

        for _library_id, (_paths, observer) in list(self.watch_observers.items()):
            observer.stop()
            observer.join(timeout=2)
        self.watch_observers.clear()

        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self._shutdown_executor(self.executor, cancel_futures=True)
        self._shutdown_executor(self.history_executor, cancel_futures=True)
        self._shutdown_executor(self.connector_executor, cancel_futures=True)
        if self.transcode_executor is not None:
            self._shutdown_executor(self.transcode_executor, cancel_futures=True)
            self.transcode_executor = None
        with self.lock:
            self.federation_maintenance_submitted = False
            self.federation_network_probe_pending = True
        if self.discovery_responder is not None:
            self.discovery_responder.stop()
            self.discovery_responder = None
        self._stop_federation_protocol_server()
        self._shutdown_executor(self.maintenance_executor, cancel_futures=True)
        if self.automation_executor is not None:
            self._shutdown_executor(self.automation_executor, cancel_futures=True)
            self.automation_executor = None

    def refresh_worker_settings(self) -> bool:
        db = SessionLocal()
        try:
            persisted = get_app_settings(db, self.settings)
            next_workers = max(1, persisted.scan_performance.parallel_scan_jobs)
            capacity = transcode_capacity(self.settings, persisted)
            gpu_workers = 0
            if persisted.transcoding.execution_mode != "cpu_only":
                matrix = load_transcode_matrix(self.settings)
                overrides = persisted.transcoding.gpu_parallel_overrides
                fallback = persisted.transcoding.gpu_parallel_jobs_per_device
                gpu_workers = sum(
                    max([fallback, *(cell.max_parallel_jobs or 1 for cell in group.cells),
                         *overrides.get(group.device_id, {}).values()])
                    for group in matrix.matrices
                ) or fallback
            next_transcode_workers = int(capacity["cpu_parallel_jobs"]) + gpu_workers
            next_transcode_capacity_signature = (
                int(capacity["cpu_threads"]),
                int(capacity["cpu_threads_per_job"]),
                int(capacity["cpu_parallel_jobs"]),
                persisted.transcoding.gpu_parallel_jobs_per_device,
                persisted.transcoding.execution_mode,
            )
        finally:
            db.close()

        previous_executor: ThreadPoolExecutor | None = None
        previous_transcode_executor: ThreadPoolExecutor | None = None
        with self.lock:
            scan_workers_changed = next_workers != self.executor_max_workers
            transcode_workers_changed = next_transcode_workers != self.transcode_executor_max_workers
            transcode_capacity_changed = next_transcode_capacity_signature != self.transcode_capacity_signature
            if not scan_workers_changed and not transcode_workers_changed and not transcode_capacity_changed:
                return False
            if scan_workers_changed:
                previous_executor = self.executor
                self.executor = self._build_executor(next_workers)
                self.executor_max_workers = next_workers
            self.transcode_executor_max_workers = next_transcode_workers
            self.transcode_cpu_parallel_jobs = int(capacity["cpu_parallel_jobs"])
            self.transcode_capacity_signature = next_transcode_capacity_signature
            self.transcode_cpu_slots = BoundedSemaphore(self.transcode_cpu_parallel_jobs)
            if self.transcode_executor is not None and transcode_workers_changed:
                previous_transcode_executor = self.transcode_executor
                self.transcode_executor = self._build_transcode_executor(next_transcode_workers)

        if previous_executor is not None:
            self._shutdown_executor(previous_executor, cancel_futures=False)
        if previous_transcode_executor is not None:
            self._shutdown_executor(previous_transcode_executor, cancel_futures=False)
        return True

    def sync_all_libraries(self) -> None:
        db = SessionLocal()
        try:
            libraries = db.query(Library).all()
            active_ids = {library.id for library in libraries}
            for library in libraries:
                self.sync_library(library.id, library=library)

            for library_id in list(self.watch_observers):
                if library_id not in active_ids:
                    self._remove_watch_observer(library_id)

            for job in list(self.scheduler.get_jobs()):
                if job.id.startswith("library-schedule-"):
                    library_id = int(job.id.split("-")[-1])
                    if library_id not in active_ids:
                        self.scheduler.remove_job(job.id)
        finally:
            db.close()

    def sync_library(self, library_id: int, library: Library | None = None) -> None:
        db = SessionLocal()
        try:
            active_library = library or db.get(Library, library_id)
            if active_library is None:
                self._remove_scheduled_job(library_id)
                self._remove_watch_observer(library_id)
                return

            if active_library.scan_mode in (ScanMode.scheduled, ScanMode.scheduled_daily):
                self._ensure_scheduled_job(active_library)
            else:
                self._remove_scheduled_job(library_id)

            if active_library.scan_mode == ScanMode.watch:
                self._ensure_watch_observer(active_library)
            else:
                self._remove_watch_observer(library_id)
        finally:
            db.close()

    def request_scan(
        self,
        library_id: int,
        scan_type: str = "incremental",
        *,
        trigger_source: ScanTriggerSource = ScanTriggerSource.manual,
        trigger_details: dict | None = None,
    ) -> tuple[int, bool]:
        created = False
        should_submit = False
        job_id: int | None = None

        with self.lock:
            self._cancel_stats_warmup_locked()
            db = SessionLocal()
            try:
                job, created = queue_scan_job(
                    db,
                    library_id,
                    scan_type,
                    trigger_source=trigger_source,
                    trigger_details=trigger_details,
                )
                job_id = job.id
                if created:
                    from backend.app.services.access_jobs import record_job
                    record_job(db, "scan", job.id, [["library.read", library_id], ["library.scan", library_id]])
                if created and library_id not in self.active_library_ids and job.id not in self.submitted_job_ids and not self._history_blocks_library_locked(library_id):
                    self.active_library_ids.add(library_id)
                    self.submitted_job_ids.add(job.id)
                    should_submit = True
            finally:
                db.close()

        if should_submit and job_id is not None:
            self.executor.submit(self._run_job, job_id, library_id)

        if job_id is None:
            raise ValueError(f"Failed to request scan for library {library_id}")
        return job_id, created

    def request_quality_recompute(self, library_id: int) -> tuple[int, bool]:
        created = False
        should_submit = False
        job_id: int | None = None

        with self.lock:
            self._cancel_stats_warmup_locked()
            db = SessionLocal()
            try:
                job, created = queue_quality_recompute_job(db, library_id)
                job_id = job.id
                if created and library_id not in self.active_library_ids and job.id not in self.submitted_job_ids and not self._history_blocks_library_locked(library_id):
                    self.active_library_ids.add(library_id)
                    self.submitted_job_ids.add(job.id)
                    should_submit = True
            finally:
                db.close()

        if should_submit and job_id is not None:
            self.executor.submit(self._run_job, job_id, library_id)

        if job_id is None:
            raise ValueError(f"Failed to request quality recompute for library {library_id}")
        return job_id, created

    def request_transcode(self, file_id: int, plan: TranscodePlan) -> tuple[TranscodeJob, TranscodeValidationRead]:
        db = SessionLocal()
        try:
            media_file = db.get(MediaFile, file_id)
            if media_file is None:
                raise ValueError("Media file not found")
            selected = None
            if plan.target_mode != "local":
                if not federation_enabled(db, self.settings):
                    raise FederationError(
                        "Federation is not enabled on this installation",
                        status_code=409,
                    )
                selected = choose_worker_for_media_file(db, self.settings, media_file, plan)
            selected_plan = selected.resolved_plan if selected is not None and selected.resolved_plan is not None else plan
            if selected is not None and not selected.candidate.is_local:
                job, validation = queue_remote_transcode_job(
                    db,
                    self.settings,
                    media_file,
                    selected_plan,
                    selected,
                )
            else:
                local_plan = selected_plan.model_copy(
                    update={
                        "target_mode": "local",
                        "target_member_id": None,
                        "target_device_id": (
                            selected_plan.target_device_id
                            if selected_plan.execution_mode == "hardware_preferred"
                            else None
                        ),
                    }
                )
                job, validation = queue_transcode_job(db, self.settings, media_file, local_plan)
            from backend.app.services.access_jobs import record_job
            requirements = [["library.read", media_file.library_id], ["transcode.view", media_file.library_id], ["transcode.run", media_file.library_id]]
            if job.output_mode == "replace_original":
                requirements.append(["transcode.replace", media_file.library_id])
            job._access_origin = record_job(db, "transcode", job.id, requirements)
        finally:
            db.close()
        try:
            self._submit_transcode_job(job.id)
        except Exception:
            with self.lock:
                self.submitted_transcode_job_ids.discard(job.id)
            failed_db = SessionLocal()
            try:
                failed_job = failed_db.get(TranscodeJob, job.id)
                if failed_job is not None:
                    failed_job.status = JobStatus.failed
                    failed_job.error = "Unable to submit transcoding job to the runtime executor"
                    failed_job.finished_at = utc_now()
                    failed_db.commit()
            finally:
                failed_db.close()
            raise
        return job, validation

    def _refresh_federation_transport(self) -> None:
        db = SessionLocal()
        try:
            enabled = federation_enabled(db, self.settings)
            state = get_federation_state(db, self.settings)
            discovery_enabled = bool(state.get("discovery_enabled", True))
        finally:
            db.close()
        if enabled:
            if discovery_enabled:
                if self.discovery_responder is None:
                    self.discovery_responder = DiscoveryResponder(self.settings)
                    self.discovery_responder.start()
            elif self.discovery_responder is not None:
                self.discovery_responder.stop()
                self.discovery_responder = None
            # Discovery can be disabled independently; the authenticated
            # direct protocol remains available for explicitly configured
            # endpoints and already paired members.
            self._ensure_federation_protocol_server()
        else:
            if self.discovery_responder is not None:
                self.discovery_responder.stop()
                self.discovery_responder = None
            self._stop_federation_protocol_server()

    def get_federation_listener_status(self) -> dict[str, object]:
        with self.lock:
            return {
                "status": self.federation_protocol_status,
                "port": self.federation_protocol_port,
                "error": self.federation_protocol_error,
            }

    def _set_federation_listener_status(
        self,
        status: str,
        error: str | None = None,
    ) -> None:
        with self.lock:
            self.federation_protocol_status = status
            self.federation_protocol_error = error
            self.federation_protocol_port = (
                int(self.settings.federation_port)
                if status != "disabled"
                else None
            )

    def _check_federation_port_available(self) -> None:
        host = str(self.settings.federation_host or "0.0.0.0")
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.bind((host, int(self.settings.federation_port)))

    def _federation_listener_error_message(self, error: BaseException) -> str:
        port = int(self.settings.federation_port)
        if isinstance(error, OSError) and _is_address_in_use(error):
            return (
                f"Federation listener is unavailable on port {port}: the port is already in use "
                "by another process. Stop the other MediaLyze instance or configure "
                "MEDIALYZE_FEDERATION_PORT to a free port and advertise the matching address. "
                "Remote sync and network tests remain unavailable until this listener is running."
            )
        return (
            f"Federation listener could not start on port {port}. Remote sync and network tests "
            f"remain unavailable until this listener is running. Details: {error}"
        )

    def _run_federation_protocol_server(self, server) -> None:
        try:
            server.run()
        except BaseException as error:
            message = self._federation_listener_error_message(error)
            self._set_federation_listener_status("error", message)
            logger.exception("Federation protocol listener stopped unexpectedly")
        finally:
            if (
                self.federation_protocol_server is server
                and not getattr(server, "started", False)
                and not getattr(server, "should_exit", False)
                and self.federation_protocol_status != "error"
            ):
                self._set_federation_listener_status(
                    "error",
                    self._federation_listener_error_message(
                        RuntimeError("the listener stopped before it became ready")
                    ),
                )

    def _dispose_federation_protocol_server(self) -> None:
        server = self.federation_protocol_server
        if server is not None:
            server.should_exit = True
        thread = self.federation_protocol_thread
        if (
            thread is not None
            and thread is not threading.current_thread()
            and thread.ident is not None
        ):
            thread.join(timeout=3)
        self.federation_protocol_thread = None
        self.federation_protocol_server = None

    def _ensure_federation_maintenance_job(self) -> None:
        self.scheduler.add_job(
            self.request_federation_maintenance,
            trigger="interval",
            seconds=10,
            id="transcode-federation-maintenance",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    def request_federation_maintenance(self) -> None:
        with self.lock:
            if not self.started or self.federation_maintenance_submitted:
                return
            self.federation_maintenance_submitted = True
        try:
            self.maintenance_executor.submit(self._run_federation_maintenance)
        except Exception:
            with self.lock:
                self.federation_maintenance_submitted = False
            raise

    def _run_federation_maintenance(self) -> None:
        try:
            db = SessionLocal()
            try:
                if federation_enabled(db, self.settings):
                    with self.lock:
                        probe_all = self.federation_network_probe_pending
                        self.federation_network_probe_pending = False
                    member_ids = [
                        member.installation_id
                        for member in db.scalars(
                            select(TranscodeFederationMember).where(
                                TranscodeFederationMember.status == "active"
                            )
                        ).all()
                    ]
                    for installation_id in member_ids:
                        try:
                            sync_peer(
                                db,
                                self.settings,
                                installation_id,
                                probe_all=probe_all,
                            )
                        except FederationError:
                            logger.info(
                                "Federation heartbeat failed for %s",
                                installation_id,
                                exc_info=True,
                            )
                    now = utc_now()
                    for member in db.scalars(
                        select(TranscodeFederationMember).where(
                            TranscodeFederationMember.status == "active"
                        )
                    ).all():
                        if member.last_seen_at and (now - member.last_seen_at).total_seconds() >= 30:
                            member.reachable = False
                            member.connection_status = "offline"
                    cleanup_federation_attempts(db, self.settings, now=now)
                    db.commit()
            finally:
                db.close()
        finally:
            with self.lock:
                self.federation_maintenance_submitted = False

    def _ensure_federation_protocol_server(self) -> None:
        if self.federation_protocol_server is not None:
            if (
                self.federation_protocol_thread is not None
                and self.federation_protocol_thread.is_alive()
                and self.federation_protocol_status in {"starting", "running"}
            ):
                return
            self._dispose_federation_protocol_server()
        # The regular API already exposes the protocol routes.  A second
        # listener is only needed when the configured federation port is
        # distinct, which is the normal desktop/split-network arrangement.
        if int(self.settings.federation_port) == int(self.settings.app_port):
            self._set_federation_listener_status("running")
            return
        self._set_federation_listener_status("starting")
        try:
            self._check_federation_port_available()
            import uvicorn

            from backend.app.api.federation_app import create_federation_app

            server = uvicorn.Server(
                uvicorn.Config(
                    create_federation_app(self.settings, runtime=self),
                    host=self.settings.federation_host,
                    port=int(self.settings.federation_port),
                    ws="websockets-sansio",
                    log_level="warning",
                    access_log=False,
                )
            )
            thread = threading.Thread(
                target=self._run_federation_protocol_server,
                args=(server,),
                name="medialyze-federation-protocol",
                daemon=True,
            )
            self.federation_protocol_server = server
            self.federation_protocol_thread = thread
            thread.start()
        except BaseException as error:
            self._dispose_federation_protocol_server()
            message = self._federation_listener_error_message(error)
            self._set_federation_listener_status("error", message)
            logger.exception("Unable to start the optional federation protocol listener")
            return

        deadline = time.monotonic() + FEDERATION_PROTOCOL_START_TIMEOUT_SECONDS
        while (
            not getattr(server, "started", False)
            and thread.is_alive()
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        if getattr(server, "started", False):
            self._set_federation_listener_status("running")
            return

        message = self.federation_protocol_error or self._federation_listener_error_message(
            RuntimeError("the listener did not become ready in time")
        )
        self._dispose_federation_protocol_server()
        self._set_federation_listener_status("error", message)

    def _stop_federation_protocol_server(self) -> None:
        self._dispose_federation_protocol_server()
        self._set_federation_listener_status("disabled")

    def submit_remote_attempt(self, attempt_id: str) -> None:
        attempt_key = str(getattr(attempt_id, "id", attempt_id))
        with self.lock:
            if attempt_key in self.submitted_remote_attempt_ids:
                return
            self.submitted_remote_attempt_ids.add(attempt_key)
            if self.transcode_executor is None:
                self.transcode_executor = self._build_transcode_executor(
                    max(1, self.transcode_executor_max_workers or self.executor_max_workers)
                )
            executor = self.transcode_executor
        try:
            executor.submit(self._run_remote_attempt, attempt_key)
        except Exception:
            with self.lock:
                self.submitted_remote_attempt_ids.discard(attempt_key)
            raise

    def _run_remote_attempt(self, attempt_id: str) -> None:
        try:
            run_remote_attempt(
                attempt_id,
                self.settings,
                is_cancel_requested=self.is_remote_attempt_cancel_requested,
            )
        finally:
            with self.lock:
                self.submitted_remote_attempt_ids.discard(attempt_id)
                self.cancel_requested_remote_attempt_ids.discard(attempt_id)

    def is_remote_attempt_cancel_requested(self, attempt_id: str) -> bool:
        with self.lock:
            return attempt_id in self.cancel_requested_remote_attempt_ids

    def cancel_remote_attempt(self, attempt_id: str) -> None:
        with self.lock:
            self.cancel_requested_remote_attempt_ids.add(str(attempt_id))

    def _submit_transcode_job(self, job_id: int) -> None:
        with self.lock:
            if job_id in self.submitted_transcode_job_ids:
                return
            self.submitted_transcode_job_ids.add(job_id)
            if self.transcode_executor is None:
                self.transcode_executor = self._build_transcode_executor(
                    max(1, self.transcode_executor_max_workers)
                )
            transcode_executor = self.transcode_executor
        try:
            transcode_executor.submit(self._run_transcode_job, job_id)
        except Exception:
            with self.lock:
                self.submitted_transcode_job_ids.discard(job_id)
            failed_db = SessionLocal()
            try:
                failed_job = failed_db.get(TranscodeJob, job_id)
                if failed_job is not None:
                    failed_job.status = JobStatus.failed
                    failed_job.error = "Unable to submit transcoding job to the runtime executor"
                    failed_job.finished_at = utc_now()
                    finalize_transcode_automation_record(failed_db, failed_job)
                    if failed_db.in_transaction():
                        failed_db.commit()
            finally:
                failed_db.close()
            raise

    def refresh_transcode_automation_schedule(self) -> None:
        with self.lock:
            with SessionLocal() as db:
                automation = get_app_settings(db, self.settings).transcoding
            job_id = "transcode-automation-interval"
            if automation.automation_trigger != "interval":
                if self.scheduler.get_job(job_id) is not None:
                    self.scheduler.remove_job(job_id)
                return
            self.scheduler.add_job(
                self._run_scheduled_transcode_automation,
                trigger="interval",
                minutes=automation.automation_interval_minutes,
                id=job_id,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

    def _run_scheduled_transcode_automation(self) -> None:
        with self.lock:
            if self.submitted_automation_run_ids:
                return
        with SessionLocal() as db:
            automation = get_app_settings(db, self.settings).transcoding
            if automation.automation_trigger != "interval":
                return
            if db.scalar(select(TranscodeRule.id).where(TranscodeRule.enabled.is_(True)).limit(1)) is None:
                return
        self.request_transcode_automation(TranscodeAutomationScope(), trigger="scheduled")

    def request_transcode_automation(
        self,
        scope: TranscodeAutomationScope,
        *,
        trigger: str = "manual",
    ) -> TranscodeAutomationRunRead:
        db = SessionLocal()
        try:
            run = create_transcode_automation_run(db, scope, trigger=trigger)
            # Manual inventory is intentionally restricted to Owner until partial
            # rule/run projections are available. Preserve its account origin.
            requirements = [["settings.app.edit", None]]
            for library_id in db.scalars(select(Library.id)):
                requirements.extend([["transcode.run", library_id], ["transcode.view", library_id], ["library.read", library_id], ["transcode.replace", library_id]])
            record_job(db, "automation", run.id, requirements)
        finally:
            db.close()
        with self.lock:
            self.submitted_automation_run_ids.add(run.id)
            if self.automation_executor is None:
                self.automation_executor = self._build_automation_executor()
            automation_executor = self.automation_executor
        try:
            automation_executor.submit(self._run_transcode_automation, run.id)
        except Exception:
            with self.lock:
                self.submitted_automation_run_ids.discard(run.id)
            failed_db = SessionLocal()
            try:
                failed_run = failed_db.get(TranscodeAutomationRun, run.id)
                if failed_run is not None:
                    failed_run.status = "failed"
                    failed_run.error = "Unable to submit the automation inventory to the runtime executor"
                    failed_run.finished_at = utc_now()
                    failed_db.commit()
            finally:
                failed_db.close()
            raise
        return run

    def _run_transcode_automation(self, run_id: int) -> None:
        from backend.app.models.access import JobAuthority
        from backend.app.services.access import Principal
        from backend.app.services.access_context import principal_context
        origin_token = None
        try:
            with SessionLocal() as authorization_db:
                if not admit_job(authorization_db, "automation", run_id):
                    return
                authority = authorization_db.get(JobAuthority, f"automation:{run_id}")
                if authority is not None and authority.actor_kind != "system":
                    origin_token = principal_context.set(Principal(authority.actor_kind, authority.actor_id, authority.actor_name, False, {}))
            process_transcode_automation_run(
                self.settings,
                run_id,
                submit_job=self._submit_transcode_job,
                is_cancel_requested=self.is_transcode_automation_cancel_requested,
            )
        finally:
            if origin_token is not None:
                principal_context.reset(origin_token)
            with self.lock:
                self.submitted_automation_run_ids.discard(run_id)
                self.cancel_requested_automation_run_ids.discard(run_id)
            self.request_history_storage_refresh()

    def is_transcode_automation_cancel_requested(self, run_id: int) -> bool:
        with self.lock:
            return run_id in self.cancel_requested_automation_run_ids

    def cancel_transcode_automation(self, run_id: int) -> TranscodeAutomationRunRead:
        db = SessionLocal()
        try:
            with self.lock:
                self.cancel_requested_automation_run_ids.add(run_id)
            return request_transcode_automation_cancellation(db, run_id)
        finally:
            db.close()

    def _run_transcode_job(self, job_id: int) -> None:
        library_id = 0
        completed = False
        slot = None
        local_reservation = None
        local_resource_type = None
        local_resource_device_id = None
        local_resource_capacity = None
        resource_slots = 1
        remote = False
        try:
            db = SessionLocal()
            try:
                queued_job = db.get(TranscodeJob, job_id)
                if queued_job is None:
                    return
                from backend.app.services.access_jobs import admit_job
                if not admit_job(db, "transcode", job_id):
                    return
                library_id = queued_job.library_id
                remote = bool(
                    queued_job.target_installation_id
                    and queued_job.assignment_mode in {"automatic", "member"}
                )
                plan_payload = queued_job.plan if isinstance(queued_job.plan, dict) else {}
                has_hardware_video = any(
                    str(item.get("encoder") or item.get("codec") or "").lower().endswith(
                        ("_nvenc", "_qsv", "_vaapi", "_amf", "_videotoolbox")
                    )
                    for item in plan_payload.get("video_streams", [])
                    if isinstance(item, dict) and item.get("action") == "encode"
                )
                if remote:
                    slot = None
                elif has_hardware_video:
                    device_id = queued_job.device_id or f"backend:{queued_job.hardware_backend or 'automatic'}"
                    source = db.get(MediaFile, queued_job.source_file_id) if queued_job.source_file_id else None
                    local_resource_device_id, gpu_directions = gpu_job_directions(
                        self.settings, get_transcode_capabilities(self.settings), device_id,
                        TranscodePlan.model_validate(plan_payload),
                        {stream.stream_index: stream.codec for stream in source.video_streams} if source else {},
                    )
                    local_resource_type = "gpu"
                    local_resource_capacity = GPU_SLOT_BUDGET
                else:
                    slot = self.transcode_cpu_slots
                    local_resource_type = "cpu"
                    local_resource_device_id = "cpu"
                    local_resource_capacity = self.transcode_cpu_parallel_jobs
            finally:
                db.close()
            if slot is not None:
                slot.acquire()
            if not remote:
                while local_reservation is None and not self.transcode_shutting_down:
                    reservation_db = SessionLocal()
                    try:
                        if reservation_db.scalar(select(TranscodeJob.status).where(TranscodeJob.id == job_id)) != JobStatus.queued:
                            return
                        if local_resource_type == "gpu":
                            limit = gpu_job_limit(
                                get_app_settings(reservation_db, self.settings).transcoding,
                                local_resource_device_id, gpu_directions,
                            )
                            resource_slots = GPU_SLOT_BUDGET // limit
                        owner_id = get_federation_state(reservation_db, self.settings)["installation_id"]
                        reservation = reserve_resource(
                            reservation_db,
                            owner_installation_id=owner_id,
                            resource_type=str(local_resource_type),
                            device_id=str(local_resource_device_id),
                            capacity=max(1, int(local_resource_capacity or 1)),
                            job_id=job_id,
                            slots=resource_slots,
                            lease_seconds=3600,
                        )
                        reservation_db.commit()
                        local_reservation = reservation
                    except FederationError as exc:
                        reservation_db.rollback()
                        if exc.status_code != 409:
                            raise
                    except OperationalError as exc:
                        reservation_db.rollback()
                        if not _is_sqlite_database_locked(exc):
                            raise
                    finally:
                        reservation_db.close()
                    if local_reservation is not None:
                        break
                    if self.is_transcode_cancel_requested(job_id):
                        cancel_db = SessionLocal()
                        try:
                            canceled = cancel_transcode_job(cancel_db, job_id)
                            finalize_transcode_automation_record(cancel_db, canceled)
                        finally:
                            cancel_db.close()
                        return
                    time.sleep(0.25)
            while not self.transcode_shutting_down:
                with SessionLocal() as authorization_db:
                    if not admit_job(authorization_db, "transcode", job_id):
                        return
                if remote:
                    library_id = execute_remote_transcode_job(
                        job_id,
                        self.settings,
                        is_cancel_requested=self._check_remote_transcode_cancel,
                    )
                else:
                    library_id = execute_transcode_job(
                        job_id,
                        is_cancel_requested=self.is_transcode_cancel_requested,
                        settings=self.settings,
                        is_shutting_down=lambda: self.transcode_shutting_down,
                    )
                db = SessionLocal()
                try:
                    job = db.get(TranscodeJob, job_id)
                    if job is None:
                        break
                    if self.transcode_shutting_down and job.status in {JobStatus.running, JobStatus.queued}:
                        break
                    if job.status == JobStatus.failed and job.attempt <= job.retry_count:
                        job.status = JobStatus.queued
                        job.error = f"Retrying after failed attempt {job.attempt}"
                        job.finished_at = None
                        db.commit()
                        continue
                    if job.status == JobStatus.queued and remote:
                        # A temporarily unreachable peer remains queued and is
                        # retried by this same origin-owned worker loop.  The
                        # target's deterministic chunk rows make the retry
                        # resumable after a restart.
                        db.commit()
                        time.sleep(2.0)
                        continue
                    completed = job.status == JobStatus.completed
                    if job.status == JobStatus.failed and job.on_error == "stop_queue":
                        db.query(TranscodeJob).filter(
                            TranscodeJob.library_id == job.library_id,
                            TranscodeJob.status == JobStatus.queued,
                        ).update(
                            {
                                TranscodeJob.status: JobStatus.canceled,
                                TranscodeJob.error: "Canceled because the transcode queue is configured to stop on error",
                                TranscodeJob.finished_at: utc_now(),
                            },
                            synchronize_session=False,
                        )
                        db.commit()
                    finalize_transcode_automation_record(db, job)
                    break
                finally:
                    db.close()
            if completed and library_id:
                self.request_scan(
                    library_id,
                    "incremental",
                    trigger_source=ScanTriggerSource.transcode,
                    trigger_details={"reason": "transcode_completed", "transcode_job_id": job_id},
                )
        finally:
            if local_reservation is not None:
                reservation_db = SessionLocal()
                try:
                    release_resource_reservation(
                        reservation_db,
                        local_reservation.id,
                        lease_token=local_reservation.lease_token,
                    )
                    reservation_db.commit()
                except Exception:
                    reservation_db.rollback()
                finally:
                    reservation_db.close()
            if slot is not None:
                slot.release()
            with self.lock:
                self.submitted_transcode_job_ids.discard(job_id)
                self.cancel_requested_transcode_job_ids.discard(job_id)
            self.request_history_storage_refresh()

    def _check_remote_transcode_cancel(self, job_id: int) -> bool:
        canceled = self.is_transcode_cancel_requested(job_id)
        if self.transcode_shutting_down and not canceled:
            raise TranscodeOriginShutdown
        return canceled

    def is_transcode_cancel_requested(self, job_id: int) -> bool:
        with self.lock:
            return job_id in self.cancel_requested_transcode_job_ids

    def cancel_transcode(self, job_id: int) -> TranscodeJob:
        db = SessionLocal()
        try:
            job = db.get(TranscodeJob, job_id)
            if job is None:
                raise ValueError("Transcoding job not found")
            if job.status == JobStatus.running:
                with self.lock:
                    job.cancellation_requested = True
                    db.commit()
                    self.cancel_requested_transcode_job_ids.add(job_id)
                return job
            canceled = cancel_transcode_job(db, job_id)
            finalize_transcode_automation_record(db, canceled)
            return canceled
        finally:
            db.close()

    def _history_blocks_library_locked(self, library_id: int) -> bool:
        return (
            self.history_reconstruction_status.status in {
                HistoryReconstructionJobStatus.queued, HistoryReconstructionJobStatus.running,
            } and library_id in self.history_reconstruction_status.library_ids
        )

    def get_history_reconstruction_status(
        self, *, visible_library_ids: tuple[int, ...] | None = None, library_id: int | None = None,
    ) -> HistoryReconstructionStatusRead:
        with self.lock:
            current = self.history_reconstruction_status
            targets = set(current.library_ids)
            if (library_id is not None and targets != {library_id}) or (
                visible_library_ids is not None and (
                    not targets or not targets <= set(visible_library_ids)
                )
            ):
                return HistoryReconstructionStatusRead()
            result = current.model_copy(deep=True)
            if visible_library_ids is not None and result.status == HistoryReconstructionJobStatus.failed:
                result.error = "History reconstruction failed"
            return result

    def request_history_reconstruction(self, *, library_ids: tuple[int, ...] | None = None) -> HistoryReconstructionStatusRead:
        from backend.app.services.access_jobs import history_target_ids, job_allowed
        from backend.app.models.access import JobAuthority
        from backend.app.services.access import fail

        with SessionLocal() as authority_db:
            targets = history_target_ids(authority_db, library_ids)
        with self.lock:
            current = self.history_reconstruction_status
            if current.status in {
                HistoryReconstructionJobStatus.queued,
                HistoryReconstructionJobStatus.running,
            }:
                if set(current.library_ids) == set(targets):
                    return current.model_copy(deep=True)
                raise ValueError("A history reconstruction is already active")
            with SessionLocal() as scan_db:
                if set(targets) & self.active_library_ids or scan_db.scalar(select(ScanJob.id).where(
                    ScanJob.library_id.in_(targets), ScanJob.status.in_([JobStatus.queued, JobStatus.running]),
                ).limit(1)) is not None:
                    raise ValueError("Selected library scans are active")
            key = uuid4().hex
            with SessionLocal() as authority_db:
                origin = record_job(authority_db, "history", key, [
                    [right, library_id] for library_id in targets
                    for right in ("library.read", "library.scan")
                ])
                authority = authority_db.get(JobAuthority, f"history:{key}")
                if authority is None or not job_allowed(authority_db, authority):
                    fail(403, "Forbidden")
            self.history_reconstruction_status = HistoryReconstructionStatusRead(
                job_id=key,
                status=HistoryReconstructionJobStatus.queued,
                phase=HistoryReconstructionPhase.loading_libraries,
                library_ids=list(targets), libraries_total=len(targets), origin=origin,
            )
            accepted = self.history_reconstruction_status.model_copy(deep=True)
        try:
            self.history_executor.submit(self._run_history_reconstruction, targets, key)
        except RuntimeError:
            self._update_history_reconstruction_status(
                status=HistoryReconstructionJobStatus.failed, phase=HistoryReconstructionPhase.failed,
                finished_at=utc_now(), error="History reconstruction could not be queued",
            )
            fail(503, "History reconstruction is unavailable")
        return accepted

    def request_telemetry_send(self, *, force: bool = False) -> None:
        with self.lock:
            if not self.started:
                return
        self.maintenance_executor.submit(self._run_telemetry_send, force)

    def request_update_check(self) -> None:
        if not self.started:
            return
        self.maintenance_executor.submit(self._run_update_check)

    def request_jellyfin_sync(
        self,
        trigger_source: JellyfinSyncTriggerSource = JellyfinSyncTriggerSource.manual,
    ) -> dict[str, int | str | bool]:
        with self.lock:
            if not self.started:
                raise RuntimeError("Scan runtime is not started")

        db = SessionLocal()
        try:
            connection = db.get(JellyfinConnection, 1)
            if connection is None or not connection.enabled:
                raise ValueError("Jellyfin integration is disabled")
            if not connection.base_url or not read_jellyfin_api_key(
                connection,
                getattr(getattr(self, "settings", None), "jellyfin_api_key_file", None),
            ):
                raise ValueError("Jellyfin URL and API key are required before synchronization")
            standard_connector = next(
                (
                    candidate
                    for candidate in db.scalars(
                        select(ConnectorConnection).where(
                            ConnectorConnection.provider == "jellyfin"
                        )
                    )
                    if is_legacy_default_connection(candidate)
                ),
                None,
            )
            if standard_connector is not None and db.scalar(
                select(ConnectorSyncJob.id).where(
                    ConnectorSyncJob.connection_id == standard_connector.id,
                    ConnectorSyncJob.status.in_([JobStatus.queued, JobStatus.running]),
                )
            ) is not None:
                raise ValueError(
                    "The standard Jellyfin connector is already recomputing matches"
                )
            job, accepted = create_or_get_jellyfin_sync_job(db, trigger_source)
            if accepted:
                record_job(db, "jellyfin", job.id, [["connector.manage", None]])
            result: dict[str, int | str | bool] = {
                "job_id": job.id,
                "status": job.status.value,
                "trigger_source": job.trigger_source.value,
                "accepted": accepted,
            }
        finally:
            db.close()

        if accepted:
            reset_jellyfin_cancellation()
            try:
                self.connector_executor.submit(self._run_jellyfin_sync, job.id)
            except Exception as exc:
                failed_db = SessionLocal()
                try:
                    finish_jellyfin_sync_job(
                        failed_db,
                        job.id,
                        JobStatus.failed,
                        error=str(exc),
                    )
                finally:
                    failed_db.close()
                raise
        return result

    def request_scheduled_jellyfin_sync(self) -> dict[str, int | str | bool]:
        return self.request_jellyfin_sync(JellyfinSyncTriggerSource.scheduled)

    def request_connector_sync(
        self,
        connection_id: int,
        trigger_source: str = "manual",
    ) -> dict[str, int | str | bool]:
        with self.lock:
            if not self.started:
                raise RuntimeError("Scan runtime is not started")
        db = SessionLocal()
        try:
            connection = db.get(ConnectorConnection, connection_id)
            if connection is None:
                raise ValueError("Connector connection not found")
            if is_legacy_default_connection(connection):
                return self.request_jellyfin_sync(
                    JellyfinSyncTriggerSource(trigger_source)
                )
            if not connection.enabled:
                raise ValueError("Connector connection is disabled")
            if not connection.base_url or not read_connector_secret(db, connection.id):
                raise ValueError("Connector URL and secret are required before synchronization")
            job, accepted = create_or_get_connector_sync_job(db, connection_id, trigger_source)
            if accepted:
                record_job(db, "connector", job.id, [["connector.manage", None]], system=trigger_source == "library_roots_changed")
            result = {
                "job_id": job.id,
                "status": job.status.value,
                "trigger_source": job.trigger_source,
                "accepted": accepted,
            }
        finally:
            db.close()
        if accepted:
            future = self.connector_executor.submit(self._run_connector_job, job.id)
            with self.lock:
                self.connector_futures[job.id] = future
            future.add_done_callback(
                lambda _future, submitted_job_id=job.id: self._forget_connector_future(
                    submitted_job_id
                )
            )
        return result

    def request_connector_recompute(
        self,
        connection_id: int,
        trigger_source: str = "binding",
    ) -> dict[str, int | str | bool]:
        with self.lock:
            if not self.started:
                raise RuntimeError("Scan runtime is not started")
        db = SessionLocal()
        try:
            connection = db.get(ConnectorConnection, connection_id)
            if connection is None:
                raise ValueError("Connector connection not found")
            if is_legacy_default_connection(connection):
                legacy_job = get_active_jellyfin_sync_job(db)
                if legacy_job is not None:
                    return {
                        "job_id": legacy_job.id,
                        "status": legacy_job.status.value,
                        "trigger_source": legacy_job.trigger_source.value,
                        "accepted": False,
                    }
            job, accepted = create_or_get_connector_sync_job(
                db,
                connection_id,
                trigger_source,
                job_type="recompute",
            )
            if accepted:
                record_job(db, "connector", job.id, [["connector.manage", None]], system=trigger_source == "library_roots_changed")
            result = {
                "job_id": job.id,
                "status": job.status.value,
                "trigger_source": job.trigger_source,
                "accepted": accepted,
            }
        finally:
            db.close()
        if accepted:
            future = self.connector_executor.submit(self._run_connector_job, job.id)
            with self.lock:
                self.connector_futures[job.id] = future
            future.add_done_callback(
                lambda _future, submitted_job_id=job.id: self._forget_connector_future(
                    submitted_job_id
                )
            )
        return result

    def _forget_connector_future(self, job_id: int) -> None:
        with self.lock:
            self.connector_futures.pop(job_id, None)

    def cancel_connector_sync(
        self,
        connection_id: int,
        job_id: int | None = None,
    ) -> dict[str, int | str | bool | None]:
        db = SessionLocal()
        try:
            connection = db.get(ConnectorConnection, connection_id)
            if connection is None:
                return {
                    "job_id": None,
                    "status": None,
                    "cancellation_requested": False,
                }
            legacy_default = is_legacy_default_connection(connection)
            if legacy_default:
                generic_active = db.scalar(
                    select(ConnectorSyncJob).where(
                        ConnectorSyncJob.connection_id == connection_id,
                        ConnectorSyncJob.status.in_([JobStatus.queued, JobStatus.running]),
                    )
                )
                if generic_active is None:
                    return self.cancel_jellyfin_sync(job_id)
            job = request_connector_sync_cancellation(db, connection_id, job_id)
            if job is not None and job.status == JobStatus.canceled:
                with self.lock:
                    future = self.connector_futures.get(job.id)
                if future is not None:
                    future.cancel()
            return {
                "job_id": job.id if job else None,
                "status": job.status.value if job else None,
                "cancellation_requested": bool(job),
            }
        finally:
            db.close()

    def _run_connector_job(self, job_id: int) -> None:
        db = SessionLocal()
        try:
            if not admit_job(db, "connector", job_id):
                return
            job = claim_connector_sync_job(db, job_id)
            if job is None:
                return
            if job.job_type == "recompute":
                run_connector_recompute(db, job_id)
            else:
                run_connector_sync(db, job_id)
        except Exception as exc:
            logger.error(
                "Connector synchronization failed for job %s: %s",
                job_id,
                redact_connector_error(exc),
            )
        finally:
            db.close()

    def refresh_connector_schedules(self) -> None:
        db = SessionLocal()
        try:
            connections = list(db.scalars(select(ConnectorConnection)))
            desired_ids: set[str] = set()
            for connection in connections:
                # The migrated singleton stays on the legacy Jellyfin schedule in
                # the compatibility release so users/playback continue to sync.
                if is_legacy_default_connection(connection):
                    continue
                job_id = f"connector-sync-{connection.id}"
                enabled = bool(
                    connection.enabled
                    and connection.base_url
                    and read_connector_secret(db, connection.id)
                    and connection.sync_interval_minutes > 0
                )
                if not enabled:
                    if self.scheduler.get_job(job_id):
                        self.scheduler.remove_job(job_id)
                    continue
                desired_ids.add(job_id)
                self.scheduler.add_job(
                    self.request_connector_sync,
                    trigger="interval",
                    minutes=max(5, int(connection.sync_interval_minutes)),
                    args=[connection.id, "scheduled"],
                    id=job_id,
                    replace_existing=True,
                    max_instances=1,
                    coalesce=True,
                )
            for scheduled in self.scheduler.get_jobs():
                if scheduled.id.startswith("connector-sync-") and scheduled.id not in desired_ids:
                    self.scheduler.remove_job(scheduled.id)
        finally:
            db.close()

    def cancel_jellyfin_sync(self, job_id: int | None = None) -> dict[str, int | str | bool | None]:
        db = SessionLocal()
        try:
            job = get_active_jellyfin_sync_job(db)
            if job is None or (job_id is not None and job.id != job_id):
                return {
                    "job_id": job.id if job else None,
                    "status": job.status.value if job else None,
                    "cancellation_requested": False,
                }
            if job.status == JobStatus.queued:
                canceled = cancel_queued_jellyfin_sync_job(db, job.id)
                return {
                    "job_id": job.id,
                    "status": JobStatus.canceled.value if canceled else job.status.value,
                    "cancellation_requested": canceled,
                }
            # Signal the in-process worker before attempting the SQLite write.
            # The compatibility mirror can hold a long write transaction, and
            # waiting for that transaction here used to make cancellation look
            # permanently stuck.
            requested = request_jellyfin_cancellation(job.id)
            if requested:
                mark_jellyfin_sync_cancellation_requested(db, job.id)
            return {
                "job_id": job.id,
                "status": job.status.value,
                "cancellation_requested": requested,
            }
        finally:
            db.close()

    def request_jellyfin_match_recompute(self) -> bool:
        with self.lock:
            if not self.started:
                return False
            if self.jellyfin_match_recompute_submitted:
                self.jellyfin_match_recompute_rerun = True
                return False
            self.jellyfin_match_recompute_submitted = True
            self.jellyfin_match_recompute_status = "queued"
            self.jellyfin_match_recompute_last_error = None
        self.maintenance_executor.submit(self._run_jellyfin_match_recompute)
        return True

    def get_jellyfin_match_recompute_status(self) -> dict[str, str | bool | None]:
        with self.lock:
            return {
                "status": self.jellyfin_match_recompute_status,
                "active": self.jellyfin_match_recompute_submitted,
                "rerun_pending": self.jellyfin_match_recompute_rerun,
                "last_error": self.jellyfin_match_recompute_last_error,
            }

    def _run_jellyfin_match_recompute(self) -> None:
        while True:
            with self.lock:
                self.jellyfin_match_recompute_status = "running"
                self.jellyfin_match_recompute_rerun = False
            db = SessionLocal()
            error: str | None = None
            try:
                refresh_jellyfin_mapping_state(db)
                recompute_jellyfin_matches(db, commit_batch_size=250)
                stats_cache.invalidate_connectors(str(id(db.get_bind())))
            except Exception as exc:
                db.rollback()
                error = str(exc)[:2048]
                logger.exception("Failed to recompute Jellyfin mapping state and matches")
            finally:
                db.close()

            with self.lock:
                if self.jellyfin_match_recompute_rerun:
                    self.jellyfin_match_recompute_status = "queued"
                    continue
                self.jellyfin_match_recompute_submitted = False
                self.jellyfin_match_recompute_status = "error" if error else "success"
                self.jellyfin_match_recompute_last_error = error
                return

    def refresh_jellyfin_schedule(self) -> None:
        job_id = "jellyfin-sync"
        db = SessionLocal()
        try:
            connection = db.get(JellyfinConnection, 1)
            enabled = bool(
                connection
                and connection.enabled
                and connection.base_url
                and read_jellyfin_api_key(
                    connection,
                    getattr(getattr(self, "settings", None), "jellyfin_api_key_file", None),
                )
                and connection.sync_interval_minutes > 0
            )
            interval = max(5, int(connection.sync_interval_minutes)) if connection else 60
        finally:
            db.close()
        if not enabled:
            if self.scheduler.get_job(job_id):
                self.scheduler.remove_job(job_id)
            return
        self.scheduler.add_job(
            self.request_scheduled_jellyfin_sync,
            trigger="interval",
            minutes=interval,
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    def _run_jellyfin_sync(self, job_id: int) -> None:
        db = SessionLocal()
        try:
            if not admit_job(db, "jellyfin", job_id):
                return
            job = mark_jellyfin_sync_job_running(db, job_id)
            if job is None:
                return
            try:
                summary = run_jellyfin_sync(db, job_id=job_id)
                if summary.get("status") == "canceled":
                    finish_jellyfin_sync_job(db, job_id, JobStatus.canceled, summary=summary)
                    return
                update_jellyfin_sync_job_progress(
                    db,
                    job_id,
                    phase="mapping",
                    detail=None,
                    current=0,
                    total=None,
                )

                def check_cancellation() -> None:
                    if jellyfin_cancellation_requested():
                        raise JellyfinSyncCancelled("Jellyfin synchronization was canceled")

                connector_id, connector_matching = mirror_legacy_jellyfin_snapshot(
                    db,
                    cancellation_check=check_cancellation,
                    progress_callback=lambda phase, current, total: (
                        update_jellyfin_sync_job_progress(
                            db,
                            job_id,
                            phase=phase,
                            detail=None,
                            current=current,
                            total=total,
                        )
                    ),
                )
                if connector_id is not None:
                    summary["connector_matching"] = connector_matching
                    summary["connector_shadow"] = compare_legacy_jellyfin_matches(
                        db, connector_id
                    )
            except JellyfinSyncCancelled:
                db.rollback()
                finish_jellyfin_sync_job(
                    db,
                    job_id,
                    JobStatus.canceled,
                    summary={"status": "canceled"},
                )
                return
            except Exception as exc:
                connection = db.get(JellyfinConnection, 1)
                secret = read_jellyfin_api_key(
                    connection,
                    getattr(getattr(self, "settings", None), "jellyfin_api_key_file", None),
                ) if connection is not None else ""
                safe_error = redact_connector_error(exc, secrets=(secret,))
                finish_jellyfin_sync_job(
                    db,
                    job_id,
                    JobStatus.failed,
                    error=safe_error,
                )
                logger.error("Jellyfin sync job %s failed: %s", job_id, safe_error)
                return
            status = (
                JobStatus.canceled
                if summary.get("status") == "canceled"
                else JobStatus.completed
            )
            finish_jellyfin_sync_job(db, job_id, status, summary=summary)
        finally:
            db.close()

    def _recover_orphaned_jellyfin_sync_jobs(self) -> None:
        db = SessionLocal()
        try:
            recovered = recover_orphaned_jellyfin_sync_jobs(db)
            if recovered:
                logger.warning("Canceled %s orphaned Jellyfin sync job(s)", recovered)
        finally:
            db.close()

    def _recover_orphaned_connector_sync_jobs(self) -> None:
        db = SessionLocal()
        try:
            recovered = recover_orphaned_connector_sync_jobs(db)
            if recovered:
                logger.info("Canceled %s orphaned connector sync job(s)", recovered)
        finally:
            db.close()

    def request_initial_telemetry_send(self) -> None:
        with self.lock:
            if not self.started:
                return
        self.maintenance_executor.submit(self._run_initial_telemetry_send)

    def request_update_telemetry_send(self) -> None:
        with self.lock:
            if not self.started:
                return
        self.maintenance_executor.submit(self._run_update_telemetry_send)

    def schedule_telemetry_send_after_settings_change(self) -> None:
        with self.lock:
            if not self.started:
                return
            if self.telemetry_send_timer is not None:
                self.telemetry_send_timer.cancel()
            timer = Timer(60, self._run_delayed_telemetry_send)
            timer.daemon = True
            self.telemetry_send_timer = timer
            timer.start()

    def cancel_pending_telemetry_send(self) -> None:
        with self.lock:
            if self.telemetry_send_timer is not None:
                self.telemetry_send_timer.cancel()
                self.telemetry_send_timer = None

    def submit_scan_job(self, job_id: int) -> None:
        db = SessionLocal()
        try:
            job = db.get(ScanJob, job_id)
            if job is None or job.status not in {JobStatus.queued, JobStatus.running}:
                return
            library_id = job.library_id
        finally:
            db.close()

        with self.lock:
            if library_id in self.active_library_ids or job_id in self.submitted_job_ids or self._history_blocks_library_locked(library_id):
                return
            self.active_library_ids.add(library_id)
            self.submitted_job_ids.add(job_id)

        self.executor.submit(self._run_job, job_id, library_id)

    def _run_job(self, job_id: int, library_id: int) -> None:
        before_db = SessionLocal()
        try:
            from backend.app.services.access_jobs import admit_job
            if not admit_job(before_db, "scan", job_id):
                with self.lock:
                    self.active_library_ids.discard(library_id)
                    self.submitted_job_ids.discard(job_id)
                self._submit_next_active_job(library_id)
                return
            before_files = {
                file_id: (root_id, relative_path)
                for file_id, root_id, relative_path in before_db.execute(
                    select(
                        MediaFile.id,
                        MediaFile.library_root_id,
                        MediaFile.relative_path,
                    ).where(MediaFile.library_id == library_id)
                )
                if root_id is not None
            }
        finally:
            before_db.close()
        try:
            execute_scan_job(job_id, self.settings, is_cancel_requested=self.is_job_cancel_requested)
        finally:
            connector_recompute_ids: list[int] = []
            automation_source_ids: list[int] = []
            scan_completed = False
            match_db = SessionLocal()
            try:
                job = match_db.get(ScanJob, job_id)
                # A scan with file-level analysis errors is terminally
                # completed by the scanner, but it is not a successful scan
                # for automatic transcoding.  Requiring zero errors prevents
                # a partial inventory from silently starting destructive or
                # expensive follow-up work.
                scan_completed = bool(
                    job is not None
                    and job.status == JobStatus.completed
                    and not job.errors
                )
                after_files = {
                    file_id: (root_id, relative_path)
                    for file_id, root_id, relative_path in match_db.execute(
                        select(
                            MediaFile.id,
                            MediaFile.library_root_id,
                            MediaFile.relative_path,
                        ).where(MediaFile.library_id == library_id)
                    )
                    if root_id is not None
                }
                analyzed_video_ids = set(
                    match_db.scalars(
                        select(MediaFile.id).where(
                            MediaFile.library_id == library_id,
                            MediaFile.video_streams.any(),
                            MediaFile.last_analyzed_at.is_not(None),
                            MediaFile.last_analyzed_at >= job.started_at,
                        )
                        )
                    ) if job and job.started_at else set()
                changed_ids = set(
                    match_db.scalars(
                        select(MediaFile.id).where(
                            MediaFile.id.in_(analyzed_video_ids),
                            MediaFile.is_transcode_variant.is_(False),
                        )
                    )
                ) if analyzed_video_ids else set()
                changed_locators = {
                    locator
                    for file_id in set(before_files) | set(after_files)
                    if before_files.get(file_id) != after_files.get(file_id)
                    for locator in (before_files.get(file_id), after_files.get(file_id))
                    if locator is not None
                }
                changed_locators.update(
                    after_files[file_id]
                    for file_id in changed_ids
                    if file_id in after_files
                )
                if changed_ids or changed_locators:
                    recompute_jellyfin_matches(match_db, media_file_ids=changed_ids)
                    connector_recompute_ids = list(
                        match_db.scalars(
                            select(ConnectorConnection.id).where(
                                ConnectorConnection.enabled.is_(True)
                            )
                        )
                )
                reconcile_transcode_variants(match_db, library_id)
                if scan_completed and analyzed_video_ids and (
                    get_app_settings(match_db, self.settings).transcoding.automation_trigger == "scan"
                ):
                    # Variant reconciliation must happen before automatic
                    # processing is selected.  A same-directory output can
                    # be discovered by the follow-up scan while it still has
                    # the default primary-file flag; selecting it earlier
                    # would allow a transcode loop.
                    automation_source_ids = sorted(
                        match_db.scalars(
                            select(MediaFile.id).where(
                                MediaFile.id.in_(analyzed_video_ids),
                                MediaFile.library_id == library_id,
                                MediaFile.is_transcode_variant.is_(False),
                                MediaFile.video_streams.any(),
                            )
                        )
                    )
            except Exception:
                match_db.rollback()
                logger.exception("Failed to refresh Jellyfin matches after scan %s", job_id)
            finally:
                match_db.close()
            if scan_completed and automation_source_ids:
                try:
                    self.request_transcode_automation(
                        TranscodeAutomationScope(
                            library_ids=[library_id],
                            source_file_ids=automation_source_ids,
                            limit=max(len(automation_source_ids), 1),
                        ),
                        trigger="scan",
                    )
                except Exception:
                    logger.exception("Failed to queue transcoding automation after scan %s", job_id)
            for connection_id in connector_recompute_ids:
                try:
                    self.request_connector_recompute(connection_id, trigger_source="scan")
                except Exception:
                    logger.exception(
                        "Failed to queue connector mapping refresh after scan %s for connection %s",
                        job_id,
                        connection_id,
                    )
            should_attempt_compaction = False
            with self.lock:
                self.submitted_job_ids.discard(job_id)
                self.active_library_ids.discard(library_id)
                self.cancel_requested_job_ids.discard(job_id)
                should_attempt_compaction = self.history_compaction_pending and not self.active_library_ids
            self._submit_next_active_job(library_id)
            self.request_history_storage_refresh()
            self.request_stats_warmup(library_id)
            if should_attempt_compaction:
                self.run_pending_history_compaction()

    def _run_history_reconstruction(self, library_ids: tuple[int, ...], authority_key: str) -> None:
        self.history_maintenance_lock.acquire()
        try:
            self._run_history_reconstruction_serialized(library_ids, authority_key)
        finally:
            self._release_history_maintenance()
            with self.lock:
                retry_compaction = self.started and self.history_compaction_pending and not self.active_library_ids
            if retry_compaction:
                try:
                    self.maintenance_executor.submit(self.run_pending_history_compaction)
                except RuntimeError:
                    pass

    def _run_history_reconstruction_serialized(self, library_ids: tuple[int, ...], authority_key: str) -> None:
        from backend.app.models.access import JobAuthority
        from backend.app.services.access_jobs import job_allowed
        with SessionLocal() as authority_db:
            authority = authority_db.get(JobAuthority, f"history:{authority_key}")
            if authority is None or not job_allowed(authority_db, authority):
                self._update_history_reconstruction_status(status=HistoryReconstructionJobStatus.canceled,
                    phase=HistoryReconstructionPhase.canceled, finished_at=utc_now(),
                    error="Canceled because the initiating account no longer has permission")
                for library_id in library_ids:
                    self._submit_next_active_job(library_id)
                return
        started_at = utc_now()
        self._update_history_reconstruction_status(
            status=HistoryReconstructionJobStatus.running,
            phase=HistoryReconstructionPhase.loading_libraries,
            started_at=started_at,
            finished_at=None,
            progress_percent=0.0,
            error=None,
            result=None,
        )
        db = SessionLocal()
        try:
            result = reconstruct_history_from_media_files(
                db,
                progress_callback=self._update_history_reconstruction_status,
                library_ids=library_ids,
            )
        except Exception as exc:
            self._update_history_reconstruction_status(
                status=HistoryReconstructionJobStatus.failed,
                phase=HistoryReconstructionPhase.failed,
                finished_at=utc_now(),
                progress_percent=0.0,
                error=str(exc) or exc.__class__.__name__,
                result=None,
            )
        else:
            self._update_history_reconstruction_status(
                status=HistoryReconstructionJobStatus.completed,
                phase=HistoryReconstructionPhase.completed,
                finished_at=utc_now(),
                progress_percent=100.0,
                libraries_total=result.libraries_processed,
                libraries_processed=result.libraries_processed,
                libraries_with_media=result.libraries_with_media,
                current_library_name=None,
                phase_total=0,
                phase_completed=0,
                created_file_history_entries=result.created_file_history_entries,
                created_library_history_entries=result.created_library_history_entries,
                updated_library_history_entries=result.updated_library_history_entries,
                error=None,
                result=result,
            )
        finally:
            db.close()
            self.request_history_storage_refresh()
            for library_id in library_ids:
                self._submit_next_active_job(library_id)

    def is_job_cancel_requested(self, job_id: int | None) -> bool:
        if job_id is None:
            return False
        with self.lock:
            return job_id in self.cancel_requested_job_ids

    def cancel_active_jobs(self) -> list[int]:
        db = SessionLocal()
        jobs: list[ScanJob] = []
        canceled_ids: list[int] = []
        canceled_library_ids: set[int] = set()
        persistence_error: ScanCancelPersistenceError | None = None
        persistence_cause: OperationalError | None = None
        try:
            jobs = db.scalars(
                select(ScanJob)
                .where(ScanJob.status.in_([JobStatus.queued, JobStatus.running]))
                .order_by(ScanJob.id.asc())
            ).all()

            for job in jobs:
                job.status = JobStatus.canceled
                job.finished_at = utc_now()
                canceled_ids.append(job.id)
                canceled_library_ids.add(job.library_id)

            if canceled_ids:
                with self.lock:
                    self.cancel_requested_job_ids.update(canceled_ids)

            if canceled_ids:
                try:
                    db.commit()
                except OperationalError as exc:
                    db.rollback()
                    if _is_sqlite_database_locked(exc):
                        persistence_error = ScanCancelPersistenceError(canceled_ids)
                        persistence_cause = exc
                    else:
                        raise
        finally:
            db.close()

        with self.lock:
            for library_id in canceled_library_ids:
                pending_timer = self.debounce_timers.pop(library_id, None)
                if pending_timer is not None:
                    pending_timer.cancel()
                self.watch_trigger_buffers.pop(library_id, None)

        if persistence_error is not None:
            raise persistence_error from persistence_cause

        if canceled_ids:
            with self.lock:
                self.cancel_requested_job_ids.difference_update(canceled_ids)

        if canceled_ids:
            self.request_history_storage_refresh()
        return canceled_ids

    def cancel_library_jobs(self, library_id: int) -> list[int]:
        db = SessionLocal()
        canceled_ids: list[int] = []
        persistence_error: ScanCancelPersistenceError | None = None
        persistence_cause: OperationalError | None = None
        try:
            jobs = db.scalars(
                select(ScanJob)
                .where(
                    ScanJob.library_id == library_id,
                    ScanJob.status.in_([JobStatus.queued, JobStatus.running]),
                )
                .order_by(ScanJob.id.asc())
            ).all()

            for job in jobs:
                job.status = JobStatus.canceled
                job.finished_at = utc_now()
                canceled_ids.append(job.id)

            if canceled_ids:
                with self.lock:
                    self.cancel_requested_job_ids.update(canceled_ids)

            if canceled_ids:
                try:
                    db.commit()
                except OperationalError as exc:
                    db.rollback()
                    if _is_sqlite_database_locked(exc):
                        persistence_error = ScanCancelPersistenceError(canceled_ids)
                        persistence_cause = exc
                    else:
                        raise
        finally:
            db.close()

        with self.lock:
            pending_timer = self.debounce_timers.pop(library_id, None)
            if pending_timer is not None:
                pending_timer.cancel()
            self.watch_trigger_buffers.pop(library_id, None)

        if persistence_error is not None:
            raise persistence_error from persistence_cause

        if canceled_ids:
            with self.lock:
                self.cancel_requested_job_ids.difference_update(canceled_ids)

        if canceled_ids:
            self.request_history_storage_refresh()
        return canceled_ids

    def handle_watch_event(self, library_id: int, event: FileSystemEvent) -> None:
        if event.is_directory:
            return

        paths = [event.src_path]
        if isinstance(event, FileMovedEvent):
            paths.append(event.dest_path)

        watched_suffixes = {suffix.lower() for suffix in (*self.settings.allowed_media_extensions, *self.settings.subtitle_extensions)}
        if not any(path.lower().endswith(tuple(watched_suffixes)) for path in paths):
            return

        db = SessionLocal()
        try:
            library = db.get(Library, library_id)
            debounce_seconds = int((library.scan_config or {}).get("debounce_seconds", 15)) if library else 15
            root_rows = list(library.roots or []) if library else []
            watch_roots = (
                [(root.id, str(root.path), root.display_name) for root in root_rows]
                if root_rows
                else [(None, str(library.path), "") for library in [library] if library]
            )
        finally:
            db.close()

        event_paths: list[str] = []
        root_ids: set[int] = set()
        for path in paths:
            for root_id, root_path, root_name in watch_roots:
                relative_path = self._relative_watch_path(path, root_path)
                if relative_path is None:
                    continue
                event_paths.append(f"{root_name}/{relative_path}" if root_name else relative_path)
                if root_id is not None:
                    root_ids.add(root_id)
                break
        self._record_watch_trigger(
            library_id,
            event.event_type,
            [path for path in event_paths if path],
            debounce_seconds,
            root_ids=sorted(root_ids),
        )

        existing = self.debounce_timers.pop(library_id, None)
        if existing:
            existing.cancel()

        timer = Timer(debounce_seconds, lambda: self._request_watch_scan(library_id))
        timer.daemon = True
        self.debounce_timers[library_id] = timer
        timer.start()

    def _ensure_scheduled_job(self, library: Library) -> None:
        if library.scan_mode == ScanMode.scheduled_daily:
            scheduled_time = str((library.scan_config or {}).get("scheduled_time", "02:00"))
            try:
                hour_str, minute_str = scheduled_time.split(":", 1)
                hour = max(0, min(23, int(hour_str)))
                minute = max(0, min(59, int(minute_str)))
            except (ValueError, AttributeError):
                hour, minute = 2, 0
            normalized_time = f"{hour:02d}:{minute:02d}"
            self.scheduler.add_job(
                self.request_scan,
                trigger="cron",
                hour=hour,
                minute=minute,
                kwargs={
                    "library_id": library.id,
                    "scan_type": "incremental",
                    "trigger_source": ScanTriggerSource.scheduled,
                    "trigger_details": {"scheduled_time": normalized_time},
                },
                id=self._scheduled_job_id(library.id),
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
        else:
            interval_minutes = int((library.scan_config or {}).get("interval_minutes", 60))
            self.scheduler.add_job(
                self.request_scan,
                trigger="interval",
                minutes=interval_minutes,
                kwargs={
                    "library_id": library.id,
                    "scan_type": "incremental",
                    "trigger_source": ScanTriggerSource.scheduled,
                    "trigger_details": {"interval_minutes": interval_minutes},
                },
                id=self._scheduled_job_id(library.id),
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

    def _ensure_history_maintenance_job(self) -> None:
        self.scheduler.add_job(
            self.run_history_retention,
            trigger="interval",
            hours=24,
            id="history-retention-maintenance",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self.request_history_storage_refresh,
            trigger="interval",
            hours=1,
            id="history-storage-refresh",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self.request_history_compression,
            trigger="interval", minutes=1,
            id="history-compression-maintenance", replace_existing=True,
            max_instances=1, coalesce=True,
        )

    def _ensure_telemetry_job(self) -> None:
        self.scheduler.add_job(
            self.request_telemetry_send,
            trigger="cron",
            hour=0,
            minute=0,
            jitter=600,
            kwargs={"force": False},
            id="telemetry-daily-snapshot",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=3600,
        )

    def _ensure_update_check_jobs(self) -> None:
        for hour, job_id in ((0, "update-check-primary"), (12, "update-check-secondary")):
            self.scheduler.add_job(
                self.request_update_check,
                trigger="cron",
                hour=hour,
                minute=0,
                jitter=600,
                id=job_id,
                replace_existing=True,
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,
            )

    def _ensure_watch_observer(self, library: Library) -> None:
        root_paths = [str(root.path) for root in (library.roots or [])] or [str(library.path)]
        root_paths = [path for path in root_paths if path.strip()]
        if not root_paths:
            return
        if any(not Path(path).exists() for path in root_paths):
            return
        if any(not is_watch_supported_for_library(self.settings, path) for path in root_paths):
            self._remove_watch_observer(library.id)
            return

        current = self.watch_observers.get(library.id)
        path_signature = tuple(sorted(root_paths))
        if current and current[0] == path_signature:
            return

        self._remove_watch_observer(library.id)
        observer = Observer()
        handler = LibraryWatchHandler(self, library.id)
        for root_path in root_paths:
            observer.schedule(handler, root_path, recursive=True)
        observer.daemon = True
        observer.start()
        self.watch_observers[library.id] = (path_signature, observer)

    def _recover_orphaned_jobs(self) -> None:
        db = SessionLocal()
        try:
            # Recovery only needs status/timestamps, not potentially large
            # summaries left by interrupted scans.
            db.execute(
                update(ScanJob)
                .where(ScanJob.status.in_([JobStatus.queued, JobStatus.running]))
                .values(status=JobStatus.canceled, finished_at=utc_now())
            )
            db.commit()
        finally:
            db.close()

    def _recover_orphaned_transcode_jobs(self) -> list[int]:
        with SessionLocal() as db:
            resume = get_app_settings(db, self.settings).transcoding.resume_interrupted_jobs
            recovered = recover_orphaned_transcode_jobs(db, resume=resume)
            if recovered:
                logger.info("Requeued %s interrupted transcoding job(s)", len(recovered))
            return recovered

    def _recover_orphaned_transcode_automation_runs(self) -> None:
        db = SessionLocal()
        try:
            recovered = recover_orphaned_transcode_automation_runs(db)
            if recovered:
                logger.info("Canceled %s orphaned transcoding automation run(s)", recovered)
        finally:
            db.close()

    def _run_telemetry_send(self, force: bool = False) -> None:
        db = SessionLocal()
        try:
            send_current_telemetry_snapshot(db, self.settings, force=force)
        finally:
            db.close()

    def _run_initial_telemetry_send(self) -> None:
        db = SessionLocal()
        try:
            send_initial_telemetry_snapshot(db, self.settings)
        finally:
            db.close()

    def _run_update_telemetry_send(self) -> None:
        db = SessionLocal()
        try:
            send_update_telemetry_snapshot(db, self.settings)
        finally:
            db.close()

    def _run_update_check(self) -> None:
        db = SessionLocal()
        try:
            check_for_updates(db, self.settings)
        finally:
            db.close()

    def _run_delayed_telemetry_send(self) -> None:
        with self.lock:
            self.telemetry_send_timer = None
        self.request_telemetry_send(force=True)

    def _submit_next_active_job(self, library_id: int) -> None:
        db = SessionLocal()
        try:
            next_job = db.scalar(
                select(ScanJob)
                .where(
                    ScanJob.library_id == library_id,
                    ScanJob.status.in_([JobStatus.queued, JobStatus.running]),
                )
                .order_by(ScanJob.id.asc())
            )
        finally:
            db.close()

        if next_job is not None:
            self.submit_scan_job(next_job.id)

    def _remove_scheduled_job(self, library_id: int) -> None:
        job_id = self._scheduled_job_id(library_id)
        if self.scheduler.get_job(job_id):
            self.scheduler.remove_job(job_id)

    def _remove_watch_observer(self, library_id: int) -> None:
        existing = self.watch_observers.pop(library_id, None)
        if not existing:
            return
        self.watch_trigger_buffers.pop(library_id, None)
        _paths, observer = existing
        observer.stop()
        observer.join(timeout=2)

    @staticmethod
    def _scheduled_job_id(library_id: int) -> str:
        return f"library-schedule-{library_id}"

    def _release_history_maintenance(self) -> None:
        # Coordinate release with a failed non-blocking retention attempt so
        # a deferred pass cannot be missed between checking and unlocking.
        with self.lock:
            self.history_maintenance_lock.release()
            retry = self.history_retention_deferred and self.started
            if retry:
                self.history_retention_deferred = False
        if retry:
            try:
                self.maintenance_executor.submit(self.run_history_retention)
            except RuntimeError:
                with self.lock:
                    self.history_retention_deferred = True

    def request_replacement_trash_prune(self) -> None:
        try:
            self.maintenance_executor.submit(self._prune_replacement_trash)
        except RuntimeError:
            logger.debug("Replacement trash maintenance executor is unavailable")

    def _prune_replacement_trash(self) -> None:
        from backend.app.services.transcode_trash import prune_replacement_trash

        if not (self.settings.config_path / "transcode-trash").is_dir():
            return
        with SessionLocal() as db:
            policy = get_app_settings(db, self.settings).transcoding
        prune_replacement_trash(self.settings.config_path, policy)

    def run_history_retention(self) -> HistoryRetentionResult:
        with self.lock:
            if not self.history_maintenance_lock.acquire(blocking=False):
                self.history_retention_deferred = True
                return HistoryRetentionResult(compaction_deferred=True)
        db = SessionLocal()
        try:
            logging.getLogger("uvicorn.error").info("History retention: checking age and storage budgets")
            result = apply_history_retention(db, self.settings)
            self._prune_replacement_trash()
            logging.getLogger("uvicorn.error").info("History retention complete: %s entries removed", result.deleted_entries)
        except Exception:
            logging.getLogger("uvicorn.error").exception("History retention failed")
            raise
        finally:
            db.close()
            self._release_history_maintenance()

        with self.lock:
            self.history_compaction_pending = result.compaction_deferred
        self.request_history_storage_refresh()
        return result

    def request_history_compression(self) -> bool:
        with self.lock:
            if not self.started or self.history_compression_submitted:
                return False
            self.history_compression_submitted = True
        try:
            self.maintenance_executor.submit(self._run_history_compression)
        except RuntimeError:
            with self.lock:
                self.history_compression_submitted = False
            return False
        return True

    def _run_history_compression(self) -> None:
        from backend.app.services.history_compression import compress_file_history_batch
        db = SessionLocal()
        try:
            def idle():
                return self.started and not has_active_scan_jobs(db)
            if self.history_maintenance_lock.acquire(blocking=False):
                try:
                    if idle():
                        compress_file_history_batch(db, should_continue=idle)
                finally:
                    self._release_history_maintenance()
        except Exception:
            db.rollback()
            logging.getLogger("uvicorn.error").exception("File-history compression failed")
        finally:
            db.close()
            with self.lock:
                self.history_compression_submitted = False

    def request_history_storage_refresh(self) -> bool:
        with self.lock:
            if not self.started or self.history_storage_refresh_submitted:
                return False
            self.history_storage_refresh_submitted = True

        try:
            self.maintenance_executor.submit(self._run_history_storage_refresh)
        except RuntimeError:
            with self.lock:
                self.history_storage_refresh_submitted = False
            return False
        return True

    def request_stats_warmup(self, library_id: int | None = None) -> bool:
        with self.lock:
            if not self.started:
                return False
            self._cancel_stats_warmup_locked()
            timer = Timer(0, lambda: self._submit_stats_warmup(library_id))
            timer.daemon = True
            self.stats_warmup_timer = timer
            timer.start()
            return True

    def _cancel_stats_warmup_locked(self) -> None:
        if self.stats_warmup_timer is not None:
            self.stats_warmup_timer.cancel()
            self.stats_warmup_timer = None

    def _submit_stats_warmup(self, library_id: int | None) -> None:
        with self.lock:
            self.stats_warmup_timer = None
            if self.active_library_ids:
                return
        try:
            self.maintenance_executor.submit(self._run_stats_warmup, library_id)
        except RuntimeError:
            return

    def _run_stats_warmup(self, library_id: int | None = None) -> None:
        with self.lock:
            if self.active_library_ids:
                return
        db = SessionLocal()
        try:
            # Favor the just-mutated library first, then use idle time to warm the rest.
            library_ids = [library_id] if library_id is not None else []
            library_ids.extend(
                candidate_library_id
                for candidate_library_id in db.scalars(select(Library.id).order_by(Library.id.asc()))
                if candidate_library_id != library_id
            )
            for candidate_library_id in library_ids:
                with self.lock:
                    if self.active_library_ids:
                        return
                get_library_summary(db, candidate_library_id)
                get_library_history(db, candidate_library_id)
            get_dashboard_history(db)
        except Exception:
            logger.exception("Failed to warm statistics caches")
        finally:
            db.close()

    def _run_history_storage_refresh(self) -> None:
        db = SessionLocal()
        try:
            get_history_storage(db, self.settings)
        except Exception:
            logger.exception("Failed to refresh history storage cache")
        finally:
            db.close()
            with self.lock:
                self.history_storage_refresh_submitted = False

    def _update_history_reconstruction_status(self, **updates) -> None:
        with self.lock:
            current = self.history_reconstruction_status
            next_status = current.model_copy(update=updates)
            if next_status.status == HistoryReconstructionJobStatus.queued:
                next_status.status = HistoryReconstructionJobStatus.running
            self.history_reconstruction_status = next_status

    def run_pending_history_compaction(self) -> bool:
        if not self.history_maintenance_lock.acquire(blocking=False):
            return False
        db = SessionLocal()
        try:
            completed = run_pending_history_compaction(db)
        finally:
            db.close()
            self._release_history_maintenance()

        if completed:
            with self.lock:
                self.history_compaction_pending = False
            self.request_history_storage_refresh()
        return completed

    def _request_watch_scan(self, library_id: int) -> None:
        with self.lock:
            details = self.watch_trigger_buffers.pop(
                library_id,
                {"debounce_seconds": 15, "event_count": 0, "event_types": [], "paths": []},
            )
            self.debounce_timers.pop(library_id, None)
        self.request_scan(
            library_id,
            "incremental",
            trigger_source=ScanTriggerSource.watchdog,
            trigger_details=details,
        )

    def _record_watch_trigger(
        self,
        library_id: int,
        event_type: str,
        relative_paths: list[str],
        debounce_seconds: int,
        *,
        root_ids: list[int] | None = None,
    ) -> None:
        with self.lock:
            buffer = self.watch_trigger_buffers.setdefault(
                library_id,
                {
                    "debounce_seconds": debounce_seconds,
                    "event_count": 0,
                    "event_types": [],
                    "paths": [],
                    "paths_truncated_count": 0,
                },
            )
            buffer["debounce_seconds"] = debounce_seconds
            buffer["event_count"] = int(buffer.get("event_count", 0)) + 1
            event_types = list(buffer.get("event_types") or [])
            if event_type not in event_types:
                event_types.append(event_type)
            buffer["event_types"] = event_types
            if root_ids:
                current_root_ids = {int(root_id) for root_id in buffer.get("root_ids") or []}
                current_root_ids.update(root_ids)
                buffer["root_ids"] = sorted(current_root_ids)

            current_paths = list(buffer.get("paths") or [])
            known_paths = set(current_paths)
            truncated_count = int(buffer.get("paths_truncated_count") or 0)
            for path in relative_paths:
                if path in known_paths:
                    continue
                known_paths.add(path)
                if len(current_paths) < 20:
                    current_paths.append(path)
                else:
                    truncated_count += 1
            buffer["paths"] = current_paths
            buffer["paths_truncated_count"] = truncated_count

    @staticmethod
    def _relative_watch_path(path: str, library_path: str) -> str | None:
        if not library_path:
            return None
        try:
            relative_path = os.path.relpath(path, library_path)
        except ValueError:
            return None
        if relative_path.startswith(".."):
            return None
        return Path(relative_path).as_posix()

    @staticmethod
    def _shutdown_executor(executor: ThreadPoolExecutor, *, cancel_futures: bool) -> None:
        try:
            executor.shutdown(wait=False, cancel_futures=cancel_futures)
        except TypeError:
            executor.shutdown(wait=False)

    @staticmethod
    def _build_executor(max_workers: int) -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="medialyze-runtime",
        ), "scan")

    @staticmethod
    def _build_maintenance_executor() -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="medialyze-maintenance",
        ), "maintenance")

    @staticmethod
    def _build_history_executor() -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="medialyze-history",
        ), "history")

    @staticmethod
    def _build_automation_executor() -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="medialyze-transcode-automation",
        ), "automation")

    @staticmethod
    def _build_connector_executor(max_workers: int) -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="medialyze-connector",
        ), "connector")

    @staticmethod
    def _build_transcode_executor(max_workers: int) -> ThreadPoolExecutor:
        return observe_executor(ThreadPoolExecutor(
            max_workers=max(1, max_workers),
            thread_name_prefix="medialyze-transcode",
        ), "transcode")
