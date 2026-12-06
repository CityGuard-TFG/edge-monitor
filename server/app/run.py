"""Drive service control and the interlock for the monitor's raw camera."""

import json
import os
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response

router = APIRouter()
UNIT = "cityguard-edge-run.service"
RUN_STATUS = Path("/var/lib/cityguard-edge/run/status.json")
SYNC_STATUS = Path("/var/lib/cityguard-edge/sync-status.json")

# One monitor process owns the camera endpoints. Hold this lock across the
# full capture or systemd job so a dashboard start waits for rpicam to exit.
camera_access = threading.Lock()


def _systemctl(*args, timeout):
    return subprocess.run(
        ["systemctl", "--no-ask-password", *args, UNIT],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
    )


def _unit_status():
    properties = {}
    error = None
    try:
        result = _systemctl(
            "show", "-p", "LoadState,ActiveState,SubState,ExecMainStartTimestamp", timeout=3
        )
        properties = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if result.returncode and properties.get("LoadState") != "not-found":
            error = result.stderr.strip() or "systemctl show failed"
    except (OSError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    active = None if error else properties.get("ActiveState")
    if not active and not error:
        error = "systemd did not report the drive service state"
    return {
        "active_state": active,
        "sub_state": properties.get("SubState"),
        "exec_main_start_timestamp": properties.get("ExecMainStartTimestamp") or None,
        "installed": properties.get("LoadState") == "loaded",
        "error": error,
    }


def _camera_blocked(unit):
    # Block during teardown as well, and fail closed if systemd is unreachable.
    return unit["active_state"] not in {"inactive", "failed"}


def require_raw_camera():
    from .camera import clear_cache

    unit = _unit_status()
    if _camera_blocked(unit):
        clear_cache()
        if unit["active_state"] is None:
            raise HTTPException(503, "Drive service state unavailable")
        raise HTTPException(409, "Camera in use by drive run")


def _iso_timestamp(value):
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value)
        except ValueError:
            return None
        if timestamp.tzinfo is not None:
            return timestamp
    return None


def _read_status(path, now, max_age):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"freshness": "missing", "data": None}
    except (OSError, ValueError):
        return {"freshness": "invalid", "data": None}
    updated = _iso_timestamp(data.get("updated_at")) if isinstance(data, dict) else None
    if updated is None:
        return {"freshness": "invalid", "data": None}
    age = (now - updated).total_seconds()
    return {"freshness": "fresh" if 0 <= age <= max_age else "stale", "data": data}


def _unit_start(unit):
    try:
        return datetime.strptime(
            unit["exec_main_start_timestamp"] or "", "%a %Y-%m-%d %H:%M:%S UTC"
        ).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@router.get("/run/status")
def get_run_status(response: Response):
    from .camera import clear_cache

    response.headers["Cache-Control"] = "no-store"
    unit = _unit_status()
    blocked = _camera_blocked(unit)
    if blocked:
        clear_cache()
    now = datetime.now(timezone.utc)
    run = _read_status(RUN_STATUS, now, max_age=8)
    sync = _read_status(SYNC_STATUS, now, max_age=60)
    unit_start = _unit_start(unit)
    run_start = _iso_timestamp((run["data"] or {}).get("started_at"))
    if blocked and unit_start and (run_start is None or run_start < unit_start):
        if run["data"] is not None:
            run = {"freshness": "previous run", "data": None}
        run_start = unit_start
    elif blocked and run["freshness"] != "fresh":
        run_start = unit_start
    return {
        "unit": unit,
        "camera_blocked": blocked,
        "run": run,
        "sync": sync,
        "started_at": run_start.isoformat() if run_start else None,
        "elapsed_seconds": (
            max(0, int((now - run_start).total_seconds()))
            if run_start and unit["active_state"] in {"active", "activating", "deactivating"}
            else None
        ),
    }


def _require_same_origin(request):
    origin = request.headers.get("origin")
    if origin is not None and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Use the drive controls from the monitor page")


def _change_unit(verb):
    try:
        _systemctl(verb, timeout=30).check_returncode()
    except subprocess.CalledProcessError as exc:
        raise HTTPException(503, exc.stderr.strip() or f"Could not {verb} drive service") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HTTPException(503, f"Could not {verb} drive service: {exc}") from exc


@router.post("/run/start")
def start_run(request: Request):
    from . import camera, collection

    _require_same_origin(request)
    with camera_access:
        if collection.is_recording():
            raise HTTPException(409, "Stop raw collection before starting a drive run")
        camera.clear_cache()
        _change_unit("start")
    return {"ok": True}


@router.post("/run/stop")
def stop_run(request: Request):
    _require_same_origin(request)
    with camera_access:
        _change_unit("stop")
    return {"ok": True}
