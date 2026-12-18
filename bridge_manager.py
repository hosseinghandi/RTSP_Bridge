import argparse
from contextlib import contextmanager, nullcontext
import json
import logging
import msvcrt
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from bridge_common import message
from discovery_state import read_state, write_state
from worker_job import WorkerJob


LOGGER = logging.getLogger("rtsp_manager")
STATE_MAX_AGE_SECONDS = 20
MISSING_SCANS = 3
MAX_RESTART_DELAY_SECONDS = 30
HEALTHY_WORKER_SECONDS = 60
STOP_TIMEOUT_SECONDS = 8
STATUS_INTERVAL_SECONDS = 5
WORKER_PATH = Path(__file__).resolve().with_name("managed_worker.py")


@dataclass
class CameraWorker:
    job: WorkerJob | None = None
    missing: int = 0
    failures: int = 0
    retry_at: float = 0
    started_at: float = 0
    instance: str | None = None


@contextmanager
def manager_lock(state_file):
    lock_file = Path(f"{state_file}.lock")
    with lock_file.open("a+b") as file:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError(message("manager", "already_running", path=lock_file)) from exc
        try:
            yield
        finally:
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)


class BridgeManager:
    def __init__(self, state_file, status_dir=None):
        self.state_file = state_file
        self.status_dir = status_dir
        self.worker_status_path = None
        if status_dir is not None:
            from telemetry import worker_status_path
            self.worker_status_path = worker_status_path
        self.workers = {}
        self.last_snapshot = None
        self.last_state_problem = None
        self.visible = set()
        self.observed_at = None

    def update_discovery(self):
        try:
            state = read_state(self.state_file, STATE_MAX_AGE_SECONDS)
            if not state["ok"]:
                raise ValueError(message("manager", "discovery_failed", error=state["error"]))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            problem = str(exc)
            if problem != self.last_state_problem:
                LOGGER.warning(message("manager", "state_unavailable", error=problem))
                self.last_state_problem = problem
            return
        if self.last_state_problem is not None:
            LOGGER.info(message("manager", "discovery_restored"))
            self.last_state_problem = None
        self.visible = set(state["serials"])
        self.observed_at = state["observed_at"]
        snapshot = (state["instance"], state["sequence"])
        if snapshot == self.last_snapshot:
            return
        self.last_snapshot = snapshot
        visible = self.visible
        for serial in visible:
            if serial not in self.workers:
                self.workers[serial] = CameraWorker()
                LOGGER.info(message("manager", "camera_added", serial=serial))
            self.workers[serial].missing = 0
        for serial in list(self.workers):
            if serial not in visible:
                worker = self.workers[serial]
                worker.missing += 1
                if worker.missing >= MISSING_SCANS:
                    LOGGER.info(message("manager", "camera_removed", serial=serial))
                    self.stop_worker(worker)
                    del self.workers[serial]
                    if self.worker_status_path is not None:
                        path = self.worker_status_path(self.status_dir, serial)
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            LOGGER.exception(message("status", "remove_failed", path=path))

    def supervise(self):
        now = time.monotonic()
        for serial, worker in self.workers.items():
            if worker.job is not None:
                code = worker.job.process.poll()
                if code is None:
                    continue
                worker.job.close()
                worker.job = None
                worker.instance = None
                if now - worker.started_at >= HEALTHY_WORKER_SECONDS:
                    worker.failures = 0
                worker.failures += 1
                delay = min(2 ** min(worker.failures - 1, 5), MAX_RESTART_DELAY_SECONDS)
                worker.retry_at = now + delay
                LOGGER.error(message("manager", "worker_exited", serial=serial, code=code, delay=delay))
            if now < worker.retry_at:
                continue
            try:
                command = [sys.executable, "-B", str(WORKER_PATH), "--serial", serial]
                instance = uuid.uuid4().hex
                if self.worker_status_path is not None:
                    command.extend([
                        "--status-file", str(self.worker_status_path(self.status_dir, serial)),
                        "--status-instance", instance,
                    ])
                worker.job = WorkerJob(command)
                worker.instance = instance
            except (OSError, subprocess.SubprocessError) as exc:
                worker.failures += 1
                delay = min(2 ** min(worker.failures - 1, 5), MAX_RESTART_DELAY_SECONDS)
                worker.retry_at = now + delay
                LOGGER.error(message("manager", "worker_failed", serial=serial, error=exc, delay=delay))
                continue
            worker.started_at = now
            LOGGER.info(message("manager", "worker_started", serial=serial, pid=worker.job.process.pid))

    def publish_status(self, running=True):
        if self.status_dir is None:
            return
        path = self.status_dir / "manager.json"
        data = {
            "version": 1,
            "updated_at": time.time(),
            "running": running,
            "discovery_available": self.last_state_problem is None and self.observed_at is not None,
            "observed_at": self.observed_at,
            "visible": sorted(self.visible),
            "workers": {
                serial: {
                    "running": worker.job is not None and worker.job.process.poll() is None,
                    "instance": worker.instance,
                }
                for serial, worker in self.workers.items()
            },
        }
        try:
            write_state(path, data)
        except OSError:
            LOGGER.exception(message("status", "write_failed", path=path))

    def finish_worker(self, worker, timeout):
        if worker.job is None:
            return
        try:
            try:
                worker.job.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                LOGGER.warning(message("manager", "worker_stop_timeout", pid=worker.job.process.pid))
        finally:
            worker.job.close()
            worker.job.process.wait(timeout=5)
            worker.job = None

    def stop_worker(self, worker):
        if worker.job is None:
            return
        try:
            worker.job.request_stop()
        except OSError:
            LOGGER.exception(message("manager", "worker_signal_failed", pid=worker.job.process.pid))
        finally:
            self.finish_worker(worker, STOP_TIMEOUT_SECONDS)

    def shutdown(self):
        for serial, worker in self.workers.items():
            try:
                if worker.job is not None:
                    worker.job.request_stop()
            except OSError:
                LOGGER.exception(message("manager", "worker_stop_failed", serial=serial))
        deadline = time.monotonic() + STOP_TIMEOUT_SECONDS
        for serial, worker in self.workers.items():
            try:
                self.finish_worker(worker, max(0, deadline - time.monotonic()))
            except (OSError, subprocess.SubprocessError):
                LOGGER.exception(message("manager", "worker_stop_failed", serial=serial))


def main():
    parser = argparse.ArgumentParser(description=message("manager_cli", "description"))
    parser.add_argument("--state-file", type=Path, required=True, help=message("manager_cli", "state"))
    parser.add_argument("--status-dir", type=Path, help=message("manager_cli", "status_dir"))
    args = parser.parse_args()
    if args.status_dir is not None and not args.status_dir.is_dir():
        parser.error(message("status", "directory_missing", path=args.status_dir))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    status_lock = manager_lock(args.status_dir / "manager.json") if args.status_dir else nullcontext()
    with manager_lock(args.state_file), status_lock:
        manager = BridgeManager(args.state_file, args.status_dir)
        next_status = 0
        try:
            while True:
                manager.update_discovery()
                manager.supervise()
                if time.monotonic() >= next_status:
                    manager.publish_status()
                    next_status = time.monotonic() + STATUS_INTERVAL_SECONDS
                time.sleep(1)
        except KeyboardInterrupt:
            LOGGER.info(message("manager", "shutdown"))
        finally:
            manager.shutdown()
            manager.publish_status(running=False)


if __name__ == "__main__":
    main()
