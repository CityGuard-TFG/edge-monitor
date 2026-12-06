import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import camera, run
from app.main import app


class TestDriveRun(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(camera.clear_cache)
        self.systemctl = self.enterContext(patch("app.run.subprocess.run"))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.runner_status = directory / "status.json"
        self.sync_status = directory / "sync-status.json"
        self.enterContext(patch.object(run, "RUN_STATUS", self.runner_status))
        self.enterContext(patch.object(run, "SYNC_STATUS", self.sync_status))

    def unit_state(self, state, substate="running"):
        return subprocess.CompletedProcess(
            [], 0, f"LoadState=loaded\nActiveState={state}\nSubState={substate}\n"
            "ExecMainStartTimestamp=Sun 2026-12-06 09:00:00 UTC\n", ""
        )

    def seed_cache(self):
        camera._state.update(jpeg_bytes=b"cached raw", captured_at=1, error="old error")

    def assert_cache_empty(self):
        self.assertEqual(camera._state, {"jpeg_bytes": None, "captured_at": None, "error": None})

    def test_status_merges_runner_and_sync_with_independent_freshness(self):
        self.systemctl.return_value = self.unit_state("active")
        now = datetime.now(timezone.utc)
        self.runner_status.write_text(json.dumps({
            "updated_at": now.isoformat(), "started_at": (now - timedelta(seconds=20)).isoformat(),
            "captured": 14, "gps": {"mode": 3, "fresh": True},
        }))
        self.sync_status.write_text(json.dumps({
            "updated_at": (now - timedelta(minutes=5)).isoformat(), "pending": 2, "sent": 9,
        }))
        self.seed_cache()

        response = self.client.get("/api/run/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(body["unit"]["active_state"], "active")
        self.assertEqual(body["unit"]["sub_state"], "running")
        self.assertIn("ExecMainStartTimestamp", self.systemctl.call_args.args[0][-2])
        self.assertTrue(body["camera_blocked"])
        self.assertEqual(body["run"]["freshness"], "fresh")
        self.assertEqual(body["run"]["data"]["captured"], 14)
        self.assertGreaterEqual(body["elapsed_seconds"], 20)
        self.assertEqual(body["sync"]["freshness"], "stale")
        self.assertEqual(body["sync"]["data"]["sent"], 9)
        self.assert_cache_empty()

    def test_missing_and_invalid_files_report_separately(self):
        self.systemctl.return_value = self.unit_state("inactive", "dead")
        self.sync_status.write_text("[]")
        status = self.client.get("/api/run/status").json()
        self.assertEqual(status["run"], {"freshness": "missing", "data": None})
        self.assertEqual(status["sync"], {"freshness": "invalid", "data": None})
        self.assertFalse(status["camera_blocked"])

    def test_start_and_stop_use_fixed_unit(self):
        self.systemctl.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.seed_cache()
        with patch("app.collection.is_recording", return_value=False):
            self.assertEqual(self.client.post("/api/run/start").status_code, 200)
        self.assert_cache_empty()
        self.assertEqual(self.client.post("/api/run/stop").status_code, 200)
        self.assertEqual([call.args[0] for call in self.systemctl.call_args_list], [
            ["systemctl", "--no-ask-password", "start", run.UNIT],
            ["systemctl", "--no-ask-password", "stop", run.UNIT],
        ])

    def test_start_conflicts_with_raw_collection(self):
        with patch("app.collection.is_recording", return_value=True):
            self.assertEqual(self.client.post("/api/run/start").status_code, 409)
        self.systemctl.assert_not_called()

    def test_active_and_transitioning_unit_block_raw_camera_and_collection(self):
        for state in ("active", "activating", "deactivating"):
            for path, method in (
                ("/api/camera/snapshot.jpg", "GET"),
                ("/api/camera/status", "GET"),
                ("/api/collection/start", "POST"),
            ):
                with self.subTest(state=state, path=path), patch("app.camera._capture_now") as capture:
                    self.systemctl.return_value = self.unit_state(state)
                    self.seed_cache()
                    self.assertEqual(self.client.request(method, path).status_code, 409)
                    self.assert_cache_empty()
                    capture.assert_not_called()

    def test_external_start_mid_snapshot_discards_new_frame(self):
        self.systemctl.side_effect = [self.unit_state("inactive"), self.unit_state("activating")]
        with patch("app.camera._capture_now", return_value=(b"raw", None)):
            self.assertEqual(self.client.get("/api/camera/snapshot.jpg").status_code, 409)
        self.assert_cache_empty()

    def test_idle_snapshot_is_not_stored_by_browser(self):
        self.systemctl.return_value = self.unit_state("inactive")
        with patch("app.camera._capture_now", return_value=(b"raw", None)):
            response = self.client.get("/api/camera/snapshot.jpg")
        self.assertEqual(response.content, b"raw")
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_systemd_failure_fails_closed(self):
        self.systemctl.return_value = subprocess.CompletedProcess([], 1, "", "D-Bus unavailable")
        self.seed_cache()
        self.assertEqual(self.client.get("/api/camera/snapshot.jpg").status_code, 503)
        self.assert_cache_empty()
        status = self.client.get("/api/run/status").json()
        self.assertTrue(status["camera_blocked"])
        self.assertEqual(status["unit"]["error"], "D-Bus unavailable")
        self.assertEqual(self.client.post("/api/run/stop").json()["detail"], "D-Bus unavailable")

    def test_cross_origin_post_is_denied(self):
        for verb in ("start", "stop"):
            response = self.client.post(f"/api/run/{verb}", headers={"Origin": "https://other.invalid"})
            self.assertEqual(response.status_code, 403)
        self.systemctl.assert_not_called()
