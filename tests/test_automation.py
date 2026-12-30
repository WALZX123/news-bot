from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from threading import Event
import json
import subprocess
import sys
import time
import unittest

from src.automation import request_stop, run_scheduler, scheduler_status
from src.config import AppConfig


class AutomationTest(unittest.TestCase):
    def test_killed_run_is_unconfirmed_once_across_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            code = """
import os, sys
from src.config import AppConfig
from src.automation import run_scheduler
cfg = AppConfig(config_path=sys.argv[1])
run_scheduler(cfg, lambda: cfg, lambda collect: os._exit(17))
"""
            child = subprocess.run([sys.executable, "-B", "-c", code, path],
                                   cwd=Path(__file__).resolve().parents[1], timeout=20)
            self.assertEqual(child.returncode, 17)
            history = scheduler_status(path)["recent_runs"]
            self.assertEqual([row["status"] for row in history], ["unconfirmed"])
            self.assertNotIn("sent", history[0])
            self.assertNotIn("finished_at", history[0])
            cfg = AppConfig(config_path=path)
            for _ in range(2):
                run_scheduler(cfg, lambda: cfg, self.fail, interrupted=lambda: True)
                self.assertEqual(scheduler_status(path)["recent_runs"], history)

    def test_completed_result_saved_before_interval_reload(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            cfg = AppConfig(config_path=path)
            observed = []
            finished = False

            def execute(collect_only):
                nonlocal finished
                finished = True
                return {"status": "succeeded", "sent": 2}

            def reload():
                if finished:
                    history = scheduler_status(path)["recent_runs"]
                    observed.extend((r["status"], r["sent"]) for r in history)
                return cfg

            run_scheduler(cfg, reload, execute, interrupted=lambda: finished)
            self.assertEqual(observed, [("succeeded", 2)])

    def test_exit_reason_distinguishes_signal_error_and_unfinished_state(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            config = AppConfig(config_path=path)
            self.assertIsNone(scheduler_status(path)["stop_reason"])
            run_scheduler(config, lambda: config, self.fail, interrupted=lambda: True)
            self.assertEqual(scheduler_status(path)["stop_reason"], "signal")

            def fail(collect_only):
                self.assertIsNone(scheduler_status(path)["stop_reason"])
                raise RuntimeError("private-detail")

            with self.assertRaises(RuntimeError):
                run_scheduler(config, lambda: config, fail, collect_only=True)
            self.assertEqual(scheduler_status(path)["stop_reason"], "error")
            state = Path(directory) / "runtime" / "automation.json"
            self.assertNotIn("private-detail", state.read_text(encoding="utf-8"))
            state.write_text('{"state":"waiting"}', encoding="utf-8")
            self.assertEqual(scheduler_status(path)["stop_reason"], "unconfirmed")
            state.write_text('{"state":"stopped","stop_reason":"private"}', encoding="utf-8")
            self.assertIsNone(scheduler_status(path)["stop_reason"])

    def test_damaged_history_does_not_block_restart(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            config = AppConfig(config_path=path)
            state = Path(directory) / "runtime" / "automation.json"
            state.parent.mkdir()
            for history in (None, 1, {}, "invalid"):
                state.write_text(json.dumps({"recent_runs": history}), encoding="utf-8")
                self.assertEqual(scheduler_status(path)["recent_runs"], [])
            valid = {"status": "failed", "started_at": "2026-12-01T12:00:00+00:00"}
            history = [None, dict(valid, message={}), dict(valid, started_at="bad"),
                       dict(valid, stages=[None]), dict(valid, stages=[{"failures": [None]}]), valid]
            state.write_text(json.dumps({"recent_runs": history}), encoding="utf-8")
            self.assertEqual(scheduler_status(path)["recent_runs"], [valid])

            def execute(collect_only):
                self.assertTrue(request_stop(path))
                return {"status": "succeeded"}

            self.assertTrue(run_scheduler(config, lambda: config, execute, collect_only=True))
            self.assertEqual([r["status"] for r in scheduler_status(path)["recent_runs"]], ["succeeded", "failed"])

    def test_records_a_run_and_keeps_status_after_stopping(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            config = AppConfig(config_path=path)

            def execute(collect_only):
                self.assertTrue(collect_only)
                self.assertEqual(scheduler_status(path)["recent_runs"], [])
                self.assertEqual(scheduler_status(path)["state"], "running")
                state = Path(directory) / "runtime" / "automation.json"
                snapshot = json.loads(state.read_text(encoding="utf-8"))
                for heartbeat in (None, "2099-01-01T00:00:00+00:00"):
                    state.write_text(json.dumps({**snapshot, "heartbeat_at": heartbeat}), encoding="utf-8")
                    self.assertEqual(scheduler_status(path)["state"], "invalid_clock")
                for key in ("heartbeat_at", "attention_after"):
                    state.write_text(json.dumps({**snapshot, key: "invalid"}), encoding="utf-8")
                    result = scheduler_status(path)
                    self.assertEqual("invalid_clock", result["state"])
                    self.assertEqual(result["heartbeat_at"], None if key == "heartbeat_at" else snapshot["heartbeat_at"])
                state.write_text(json.dumps(snapshot), encoding="utf-8")
                self.assertTrue(request_stop(path))
                return {"status": "succeeded", "inserted": 4, "fetched": 5, "sent": 0}

            self.assertTrue(run_scheduler(config, lambda: config, execute, collect_only=True))
            status = scheduler_status(path)
            self.assertFalse(status["active"])
            self.assertEqual("stopped", status["state"])
            self.assertEqual("requested", status["stop_reason"])
            self.assertEqual(4, status["recent_runs"][0]["inserted"])
            self.assertEqual("collect", status["recent_runs"][0]["mode"])

    def test_waiting_worker_excludes_second_worker_and_can_stop(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            config = AppConfig(config_path=path)
            runs = []
            worker = Thread(target=run_scheduler, args=(config, lambda: config, lambda _mode: runs.append(1)),
                            kwargs={"wait_first": True}, daemon=True)
            worker.start()
            deadline = time.monotonic() + 5
            try:
                while not scheduler_status(path)["next_run_at"] and time.monotonic() < deadline:
                    time.sleep(.04)
                self.assertEqual("waiting", scheduler_status(path)["state"])
                self.assertFalse(run_scheduler(config, lambda: config, lambda: runs.append(2)))
            finally:
                request_stop(path)
                worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual([], runs)

    def test_actual_stop_command_reports_stopped_without_loading_config(self):
        with TemporaryDirectory() as directory:
            command = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "main.py"),
                       "--config", str(Path(directory) / "config.yaml"), "--scheduler-stop"]
            result = subprocess.run(command, capture_output=True, check=True, timeout=10)
            self.assertEqual({"stop_requested": False}, json.loads(result.stdout))

    def test_mode_switch_during_cycle_keeps_the_same_worker(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "config.yaml")
            config = AppConfig(config_path=path)
            entered, release = Event(), Event()
            modes = []

            def execute(collect_only):
                modes.append(collect_only)
                if collect_only:
                    entered.set()
                    release.wait(5)
                else:
                    request_stop(path)
                return {"status": "succeeded"}

            worker = Thread(target=run_scheduler, args=(config, lambda: config, execute),
                            kwargs={"collect_only": True}, daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(5))
                original = scheduler_status(path)["instance"]
                command = [sys.executable, "-B", str(Path(__file__).resolve().parents[1] / "main.py"),
                           "--config", path, "--scheduler-mode", "full"]
                result = subprocess.run(command, capture_output=True, check=True, timeout=10)
                self.assertTrue(json.loads(result.stdout)["mode_requested"])
                self.assertEqual("full", scheduler_status(path)["requested_mode"])
                self.assertEqual(original, scheduler_status(path)["instance"])
            finally:
                release.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertEqual([True, False], modes)
