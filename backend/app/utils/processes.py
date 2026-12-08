from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager
from threading import Event, Thread
from typing import Any, Callable


def get_hidden_subprocess_kwargs() -> dict[str, Any]:
    """Keep console-based helper processes invisible on Windows."""

    if os.name != "nt":
        return {}

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    return {
        "creationflags": subprocess.CREATE_NO_WINDOW,
        "startupinfo": startupinfo,
    }


def lower_background_process_priority(process) -> None:
    """Lower only the executing FFmpeg process, without unsafe fork hooks."""
    import psutil

    try:
        target = psutil.Process(process.pid)
        if os.name == "nt":
            if target.nice() not in {psutil.IDLE_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS}:
                target.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        else:
            target.nice(max(10, target.nice()))
    except (AttributeError, OSError, psutil.Error):
        # Restricted containers and short-lived processes may not permit it.
        # Priority is best effort; it must never fail an otherwise valid job.
        pass


@contextmanager
def drain_transcode_process(
    process: subprocess.Popen[str], cancel_requested: Callable[[], bool],
):
    """Drain diagnostics while progress is read and check cancellation even while FFmpeg is silent."""
    stopped = Event()
    stderr_tail = ""

    def drain_diagnostics():
        nonlocal stderr_tail
        if process.stderr is not None:
            for chunk in iter(lambda: process.stderr.read(4096), ""):
                stderr_tail = (stderr_tail + chunk)[-32000:]

    def watch_cancellation():
        while not stopped.wait(0.25):
            if cancel_requested():
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                return

    diagnostics = Thread(target=drain_diagnostics, daemon=True)
    cancellation = Thread(target=watch_cancellation, daemon=True)
    diagnostics.start()
    cancellation.start()

    def read_diagnostics() -> str:
        diagnostics.join()
        return stderr_tail

    try:
        yield read_diagnostics
    finally:
        stopped.set()
        if process.poll() is None:
            process.kill()
        process.wait()
        cancellation.join()
        diagnostics.join()
