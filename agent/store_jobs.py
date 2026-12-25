"""App Store transport. Serialize requests, detach package work and publish only safe progress."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import stat
import subprocess
import sys
import time


class QueueError(Exception):
    pass


def checked_dir(folder):
    if not folder.is_absolute():
        raise QueueError("Invalid App Store location.")
    if not os.path.lexists(folder):
        folder.mkdir(mode=0o755 if os.name == "nt" else 0o700, exist_ok=True)
    info = folder.lstat()
    if (not stat.S_ISDIR(info.st_mode) or folder.resolve() != folder or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise QueueError("The App Store needs its own private directory.")
    if os.name != "nt" and (info.st_uid or info.st_mode & 0o077):
        raise QueueError("Check App Store directory ownership and permissions.")
    return folder


def atomic_json(path, data):
    new = path.with_name("." + secrets.token_hex(12))
    with new.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=True, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(new, path)
    finally:
        new.unlink(missing_ok=True)


@contextmanager
def locked(path):
    with path.open("a+b") as fp:
        fp.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(fp, fcntl.LOCK_EX)
        except OSError as exc:
            raise QueueError("The App Store is busy. Refresh shortly.") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fp, fcntl.LOCK_UN)


def job_public(job):
    return {k: job[k] for k in ("id", "state", "app", "verb", "message", "started", "finished")} if job else None


def new_request(payload):
    if payload == {"op": "refresh"}:
        return
    if (not isinstance(payload, dict) or set(payload) != {"op", "id", "verb", "fingerprint"}
            or payload.get("op") != "execute" or payload.get("verb") not in ("install", "remove", "update")
            or not isinstance(payload["id"], str) or not re.fullmatch("[a-z0-9-]{1,48}", payload["id"])
            or not isinstance(payload["fingerprint"], str) or not re.fullmatch("[a-f0-9]{64}", payload["fingerprint"])):
        raise QueueError("Invalid package request.")


class StoreQueue:
    def __init__(self, base, backend, start, alive):
        self.base = checked_dir(base)
        folder = checked_dir(base / "jobs")
        self.file = folder / "latest.json"
        self.guard = folder / "queue.lock"
        self.backend = backend
        self.start = start
        self.alive = alive

    def read(self):
        return json.loads(self.file.read_text(encoding="utf8")) if self.file.exists() else None

    def current(self):
        job = self.read()
        if job and job["state"] == "running" and time.time() - job["started"] > 45:
            alive = self.alive(job)
            if alive is False:
                job.update(state="failed", finished=int(time.time()),
                           message="The worker stopped unexpectedly. Check the installed version before retrying.")
                atomic_json(self.file, job)
            elif alive is None:
                # Preserve the running job on disk and check again on the next poll.
                job["message"] = "Waiting for systemd to confirm the worker state."
        return job

    def request(self, payload):
        if not isinstance(payload, dict):
            raise QueueError("Invalid store request.")
        op = payload.get("op")
        with locked(self.guard):
            job = self.current()
            running = job and job["state"] == "running"
            if op == "job" and set(payload) == {"op", "id"}:
                if not job or job["id"] != payload["id"]:
                    raise QueueError("This operation is no longer current. Refresh the App Store.")
                return {"job": job_public(job)}
            if payload == {"op": "status"}:
                if running:
                    return {"items": [], "ready": False, "warning": "A package operation is running.", "job": job_public(job)}
                return {**self.backend(payload), "job": job_public(job)}
            if running:
                raise QueueError("Wait for the current package operation to finish.")
            if op == "plan" and set(payload) == {"op", "id", "verb"}:
                return self.backend(payload)
            new_request(payload)
            job = {"id": secrets.token_hex(16), "verb": payload.get("verb", "refresh"),
                   "app": payload.get("id", ""), "state": "running", "started": int(time.time()),
                   "finished": None, "message": "Preparing the operation.", "request": payload,
                   "claimed": False}
            atomic_json(self.file, job)
            try:
                job["pid"] = self.start(job["id"])
                atomic_json(self.file, job)
            except Exception:
                job.update(state="failed", finished=int(time.time()), message="Could not start the App Store worker.")
                atomic_json(self.file, job)
                raise QueueError(job["message"]) from None
            return {"job": job_public(job)}

    def work(self, key):
        with locked(self.guard):
            job = self.read()
            pid = os.getpid()
            # Windows records the detached child PID. systemd-run returns no PID.
            if (not job or job["id"] != key or job["state"] != "running" or job["claimed"]
                    or (job.get("pid") is not None and job["pid"] != pid)):
                raise QueueError("No matching pending task.")
            job.update(claimed=True, pid=pid, message="Applying changes. You can leave this page.")
            atomic_json(self.file, job)
        try:
            new_request(job["request"])
            result = self.backend(job["request"])
            job.update(state="success", message=result["message"])
        except QueueError as exc:
            job.update(state="failed", message=str(exc))
        except Exception:
            job.update(state="failed", message="Operation interrupted. Verify host state before retrying.")
        with locked(self.guard):
            current = self.read()
            if (not current or current["id"] != key or current["state"] != "running"
                    or not current["claimed"] or current["pid"] != pid):
                raise QueueError("Job state changed.")
            job.update(finished=int(time.time()))
            job.pop("request", None)
            atomic_json(self.file, job)
        return job["state"] == "success"


def systemd_alive(job, env):
    """Only a confirmed stopped unit releases the queue. Unknown state is retried."""
    unit = "ccp-store-" + job["id"] + ".service"
    try:
        result = subprocess.run(["/usr/bin/systemctl", "show", "--property=LoadState,ActiveState", unit],
                                capture_output=True, timeout=6, env=env, cwd="/", text=True)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return None
    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    state = fields.get("ActiveState")
    # --collect can unload a finished transient unit before a poll observes it.
    if result.returncode in (0, 4) and fields.get("LoadState") == "not-found" and state == "inactive":
        return False
    if result.returncode != 0:
        return None
    if state in ("inactive", "failed"):
        return False
    if state in ("activating", "active", "reloading", "deactivating", "refreshing"):
        return True
    return None


def linux_queue(installed, env, trusted_path):
    marker = Path("/etc/cloud-core-store/enabled")
    backend_file = installed.parent / "ccp_store.py"
    trusted_path(marker, file=True)
    trusted_path(backend_file, file=True)
    if marker.stat().st_size > 32 or marker.read_text("ascii").strip() != "enabled":
        raise QueueError("The server administrator has disabled package management.")
    base = Path("/var/lib/cloud-core-store")
    trusted_path(base.parent)

    def manage(payload):
        module = runpy.run_path(str(backend_file))
        try:
            return module["manage"](payload)
        except module["ProvisionError"] as exc:
            raise QueueError(str(exc)) from exc

    def launch(key):
        subprocess.run(["/usr/bin/systemd-run", "--quiet", "--collect", "--unit=ccp-store-"+key,
                        "/usr/bin/python3", "-I", str(installed), "--store-job", key],
                       capture_output=True, stdin=subprocess.DEVNULL, check=True, timeout=12, env=env, cwd="/")

    def alive(job):
        return systemd_alive(job, env)
    return StoreQueue(base, manage, launch, alive)


def portable_queue(root):
    if sys.platform != "win32" or not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise QueueError("Invalid Windows panel storage.")
    base = root / "portable-apps"
    module = runpy.run_path(str(Path(__file__).with_name("store_windows.py")))

    def manage(payload):
        try:
            return module["manage"](base, payload)
        except module["StoreError"] as exc:
            raise QueueError(str(exc)) from exc

    def launch(key):
        child = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", key, str(root)],
                                 cwd=str(base), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return child.pid

    def alive(job):
        # A zero-time wait on a process handle is read-only.
        import ctypes
        from ctypes import wintypes
        lib = ctypes.WinDLL("kernel32", use_last_error=True)
        lib.OpenProcess.restype = wintypes.HANDLE
        lib.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        lib.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = lib.OpenProcess(0x00100000, False, job.get("pid") or 0)
        if not handle:
            return ctypes.get_last_error() == 5
        try:
            return lib.WaitForSingleObject(handle, 0) == 258
        finally:
            lib.CloseHandle(handle)
    return StoreQueue(base, manage, launch, alive)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 4 and sys.argv[1] == "--worker":
            sys.exit(0 if portable_queue(Path(sys.argv[3])).work(sys.argv[2]) else 1)
        data = json.loads(sys.stdin.buffer.read(8192).decode())
        if data.get("action") != "store" or len(sys.argv) != 1:
            raise QueueError("Invalid action.")
        reply = portable_queue(Path(data["storage"])).request(data["payload"])
        print(json.dumps({"ok": True, "data": reply}, ensure_ascii=True))
    except QueueError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
    except Exception:
        print(json.dumps({"ok": False, "error": "App Store unavailable. Check portable storage and Python."}))
