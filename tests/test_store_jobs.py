"""Offline App Store queue tests. All package backends and process launches are fakes."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import shutil
import tempfile
from threading import Barrier, Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("store_jobs", ROOT / "agent/store_jobs.py")
jobs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jobs)

EXECUTE = {"op": "execute", "id": "php-83", "verb": "install", "fingerprint": "a" * 64}
STATUS = {"op": "status"}
REFRESH = {"op": "refresh"}
PUBLIC = {"id", "app", "verb", "state", "message", "started", "finished"}


class StoreJobs(unittest.TestCase):
    def setUp(self):
        self.parent = Path(tempfile.gettempdir()).resolve()
        self.base = self.parent / ("ccp-jobs-test-" + uuid.uuid4().hex)
        self.base.mkdir(mode=0o755)
        self.addCleanup(self.cleanup)
        self.backend = Mock(return_value={"message": "Applied."})
        self.start = Mock(return_value=12345)
        self.alive = Mock(return_value=True)
        self.clock = Mock(return_value=1000)
        for mock in (patch.object(jobs, "time", SimpleNamespace(time=self.clock)),
                     patch.object(jobs.os, "getpid", return_value=12345),
                     patch("socket.create_connection", side_effect=AssertionError("Network disabled")),
                     patch("subprocess.Popen", side_effect=AssertionError("Process launch disabled"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.queue = self.new_queue()

    def new_queue(self):
        # Simulate Windows storage policy even under unprivileged Linux CI.
        # Keep native file operations and locks for all actual queue requests.
        with patch.object(jobs, "os", SimpleNamespace(name="nt", path=os.path)):
            return jobs.StoreQueue(self.base, self.backend, self.start, self.alive)

    def cleanup(self):
        self.assertEqual(self.base.resolve(), self.base)
        self.assertEqual(self.base.parent, self.parent)
        self.assertRegex(self.base.name, r"^ccp-jobs-test-[a-f0-9]{32}$")
        shutil.rmtree(self.base)

    def poll(self, key):
        result = self.queue.request({"op": "job", "id": key})["job"]
        self.assertEqual(set(result), PUBLIC)
        return result

    def test_status_plan_and_execution(self):
        self.backend.return_value = {"ready": True, "items": [{"id": "php-83"}]}
        self.assertEqual(self.queue.request(STATUS), {**self.backend.return_value, "job": None})
        plan = {"op": "plan", "id": "php-83", "verb": "install"}
        self.backend.return_value = {"fingerprint": EXECUTE["fingerprint"]}
        self.assertEqual(self.queue.request(plan), self.backend.return_value)
        self.backend.assert_called_with(plan)
        self.start.assert_not_called()
        self.assertIsNone(self.queue.read())

        self.backend.reset_mock()
        pending = self.queue.request(EXECUTE)["job"]
        key = pending["id"]
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        self.assertEqual(pending, self.poll(key))
        self.assertEqual((pending["app"], pending["verb"], pending["state"]), ("php-83", "install", "running"))
        self.start.assert_called_once_with(key)
        status = self.queue.request(STATUS)
        self.assertFalse(status["ready"])
        self.assertEqual(status["items"], [])
        self.assertEqual(status["job"], pending)
        for request in (plan, EXECUTE, REFRESH):
            with self.assertRaises(jobs.QueueError):
                self.queue.request(request)
        self.backend.assert_not_called()

        self.clock.return_value = 1002
        self.backend.return_value = {"message": "Installed."}
        self.assertTrue(self.queue.work(key))
        self.backend.assert_called_once_with(EXECUTE)
        completed = self.poll(key)
        self.assertEqual(completed["state"], "success")
        self.assertEqual(completed["message"], "Installed.")
        self.assertEqual((completed["started"], completed["finished"]), (1000, 1002))
        self.assertNotIn("request", self.queue.read())
        self.backend.return_value = {"ready": True, "items": []}
        self.assertEqual(self.queue.request(STATUS)["job"], completed)
        next_job = self.queue.request(REFRESH)["job"]
        self.assertEqual(next_job["verb"], "refresh")
        with self.assertRaises(jobs.QueueError):
            self.poll(key)

    def test_invalid_requests_do_not_reach_backend(self):
        invalid = [None, [], {}, {"op": "remove"}, dict(STATUS, id="php-83"),
                   dict(REFRESH, command="test"), dict(EXECUTE, extra=True),
                   {"op": "plan", "id": "php-83"}, {"op": "job", "id": "unknown"},
                   {"op": "execute", "id": "php-83", "verb": "remove"}]
        for field, values in (("verb", ("refresh", "delete", None)),
                              ("id", ("", "../outside", "A", "x" * 49, 123)),
                              ("fingerprint", (None, "A" * 64, "g" * 64, "a" * 63, "b" * 65))):
            invalid.extend(dict(EXECUTE, **{field: value}) for value in values)
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(jobs.QueueError):
                self.queue.request(payload)
        self.assertIsNone(self.queue.read())
        self.start.assert_not_called()
        self.backend.assert_not_called()

    def test_two_clients_cannot_queue_concurrent_jobs(self):
        gate = Barrier(2, timeout=5)

        def submit(queue):
            gate.wait()
            try:
                return queue.request(REFRESH)["job"]["id"]
            except jobs.QueueError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(submit, (self.queue, self.new_queue())))
        key = self.queue.read()["id"]
        self.assertCountEqual(results, [key, None])
        self.start.assert_called_once_with(key)
        self.backend.assert_not_called()

    def test_worker_can_claim_only_once_and_status_remains_available(self):
        entered, release = Event(), Event()

        def wait_for_test(payload):
            entered.set()
            if not release.wait(timeout=8):
                raise TimeoutError()
            return {"message": "Refreshed."}

        second = self.new_queue()
        self.backend.side_effect = wait_for_test
        with self.assertRaises(jobs.QueueError):
            second.work("0" * 32)
        key = self.queue.request(REFRESH)["job"]["id"]
        with self.assertRaises(jobs.QueueError):
            second.work("spoofed")
        self.backend.assert_not_called()
        with ThreadPoolExecutor(max_workers=1) as pool:
            worker = pool.submit(self.queue.work, key)
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertTrue(second.read()["claimed"])
                self.assertEqual(second.request(STATUS)["job"]["state"], "running")
                with self.assertRaises(jobs.QueueError):
                    second.work(key)
            finally:
                release.set()
            self.assertTrue(worker.result(timeout=5))
        with self.assertRaises(jobs.QueueError):
            second.work(key)
        self.backend.assert_called_once_with(REFRESH)

    def test_only_launched_process_can_claim_a_job_with_pid(self):
        key = self.queue.request(EXECUTE)["job"]["id"]
        with patch.object(jobs.os, "getpid", return_value=54321), self.assertRaises(jobs.QueueError):
            self.queue.work(key)
        self.backend.assert_not_called()
        self.assertFalse(self.queue.read()["claimed"])
        self.assertTrue(self.queue.work(key))
        self.backend.assert_called_once_with(EXECUTE)

    def test_systemd_worker_records_its_pid_at_claim(self):
        self.start.return_value = None
        key = self.queue.request(REFRESH)["job"]["id"]
        self.assertIsNone(self.queue.read()["pid"])
        self.assertTrue(self.queue.work(key))
        self.assertEqual(self.queue.read()["pid"], 12345)
        self.backend.assert_called_once_with(REFRESH)

    def test_worker_revalidates_stored_request(self):
        key = self.queue.request(EXECUTE)["job"]["id"]
        job = self.queue.read()
        job["request"]["verb"] = "unknown"
        jobs.atomic_json(self.queue.file, job)
        self.assertFalse(self.queue.work(key))
        self.assertEqual(self.poll(key)["state"], "failed")
        self.backend.assert_not_called()

    def test_failed_worker_launch_allows_retry(self):
        self.start.side_effect = OSError("private details")
        with self.assertRaises(jobs.QueueError) as caught:
            self.queue.request(EXECUTE)
        self.assertNotIn("private details", str(caught.exception))
        failed = self.queue.read()
        self.assertEqual(self.poll(failed["id"])["state"], "failed")
        with self.assertRaises(jobs.QueueError):
            self.queue.work(failed["id"])
        self.start.side_effect = None
        self.assertEqual(self.queue.request(REFRESH)["job"]["state"], "running")

    def test_expected_and_unexpected_backend_failures(self):
        for error in (jobs.QueueError("Plan expired."), RuntimeError("private details")):
            with self.subTest(error=error):
                self.backend.side_effect = error
                key = self.queue.request(EXECUTE)["job"]["id"]
                self.assertFalse(self.queue.work(key))
                result = self.poll(key)
                self.assertEqual(result["state"], "failed")
                self.assertIsNotNone(result["finished"])
                self.assertNotIn("private details", result["message"])
                if isinstance(error, jobs.QueueError):
                    self.assertEqual(result["message"], "Plan expired.")
                self.assertNotIn("request", self.queue.read())

    def test_stale_worker_is_checked_after_grace_period(self):
        key = self.queue.request(EXECUTE)["job"]["id"]
        self.clock.return_value = 1045
        self.assertEqual(self.poll(key)["state"], "running")
        self.alive.assert_not_called()
        self.clock.return_value = 1046
        self.assertEqual(self.poll(key)["state"], "running")
        self.alive.assert_called_once()
        self.alive.return_value = False
        self.assertEqual(self.poll(key)["state"], "failed")
        with self.assertRaises(jobs.QueueError):
            self.queue.work(key)
        self.backend.assert_not_called()
        self.assertEqual(self.queue.request(REFRESH)["job"]["state"], "running")

    def test_systemd_query_failure_preserves_job_and_retries(self):
        key = self.queue.request(REFRESH)["job"]["id"]
        before = self.queue.read()
        self.queue.alive = lambda job: jobs.systemd_alive(job, {})
        self.clock.return_value = 1046
        failures = (
            SimpleNamespace(returncode=1, stdout=""),
            SimpleNamespace(returncode=1, stdout="ActiveState=inactive\n"),
            SimpleNamespace(returncode=4, stdout=""),
            SimpleNamespace(returncode=0, stdout="ActiveState=unknown\n"),
            OSError("fixture"),
            jobs.subprocess.TimeoutExpired("fixture", 6),
        )
        for failure in failures:
            with self.subTest(failure=failure), patch.object(jobs.subprocess, "run", side_effect=[failure, failure]):
                self.assertEqual(self.poll(key)["state"], "running")
                with self.assertRaises(jobs.QueueError):
                    self.queue.request(EXECUTE)
                self.assertEqual(self.queue.read(), before)
        active = SimpleNamespace(returncode=0, stdout="LoadState=loaded\nActiveState=active\n")
        with patch.object(jobs.subprocess, "run", return_value=active) as run:
            self.assertEqual(self.poll(key)["message"], before["message"])
            self.assertEqual(run.call_args.args[0][-1], "ccp-store-" + key + ".service")
        self.start.assert_called_once_with(key)
        self.assertTrue(self.queue.work(key))

    def test_systemd_inactive_failed_and_collected_units(self):
        self.queue.alive = lambda job: jobs.systemd_alive(job, {})
        for code, load, state in ((0, "loaded", "inactive"), (0, "loaded", "failed"),
                                  (0, "not-found", "inactive"), (4, "not-found", "inactive")):
            with self.subTest(code=code, load=load, state=state):
                key = self.queue.request(REFRESH)["job"]["id"]
                self.clock.return_value += 46
                reply = SimpleNamespace(returncode=code, stdout=f"ActiveState={state}\nLoadState={load}\n")
                with patch.object(jobs.subprocess, "run", return_value=reply):
                    self.assertEqual(self.poll(key)["state"], "failed")
        self.backend.assert_not_called()

    def test_late_worker_cannot_overwrite_final_state(self):
        key = self.queue.request(REFRESH)["job"]["id"]

        def finish_after_timeout(payload):
            self.clock.return_value += 46
            self.alive.return_value = False
            self.poll(key)
            return {"message": "Late result"}

        self.backend.side_effect = finish_after_timeout
        with self.assertRaisesRegex(jobs.QueueError, "Job state changed"):
            self.queue.work(key)
        self.assertEqual(self.poll(key)["state"], "failed")

    def test_portable_queue_wires_isolated_worker_and_backend(self):
        class StoreError(Exception):
            pass

        module = {"manage": self.backend, "StoreError": StoreError}
        launch = Mock(return_value=SimpleNamespace(pid=12345))
        with patch.object(jobs, "sys", SimpleNamespace(platform="win32", executable="fixture-python")), \
                patch.object(jobs, "runpy", SimpleNamespace(run_path=Mock(return_value=module))), \
                patch.object(jobs, "subprocess", SimpleNamespace(Popen=launch, DEVNULL=-3, CREATE_NO_WINDOW=1)):
            with patch.object(jobs, "os", SimpleNamespace(name="nt", path=os.path)):
                queue = jobs.portable_queue(self.base)
            key = queue.request(REFRESH)["job"]["id"]
        command = launch.call_args.args[0]
        self.assertEqual(command, ["fixture-python", "-I", "-B", str(Path(jobs.__file__).resolve()),
                                   "--worker", key, str(self.base)])
        self.assertEqual(launch.call_args.kwargs["cwd"], str(self.base / "portable-apps"))
        self.assertEqual(queue.read()["pid"], 12345)
        self.backend.side_effect = StoreError("Feed unavailable.")
        self.assertFalse(queue.work(key))
        self.backend.assert_called_once_with(self.base / "portable-apps", REFRESH)
        self.assertEqual(queue.read()["message"], "Feed unavailable.")


if __name__ == "__main__":
    unittest.main()
