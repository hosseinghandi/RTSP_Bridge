import hashlib
import logging
import threading
import time
from pathlib import Path

from bridge_common import message
from discovery_state import write_state


LOGGER = logging.getLogger("rtsp_status")


def worker_status_path(directory, serial):
    name = hashlib.sha256(serial.encode("utf-8")).hexdigest()
    return Path(directory) / f"worker-{name}.json"


class StatusWriter:
    def __init__(self, path, instance, serial):
        self.path = path
        self.lock = threading.Lock()
        self.changed = threading.Event()
        self.stopping = False
        self.data = {"version": 1, "instance": instance, "serial": serial}
        self.thread = threading.Thread(target=self._write_loop, daemon=True)
        self.thread.start()
        self.update(state="starting")

    def update(self, **values):
        with self.lock:
            self.data.update(values)
            self.data["updated_at"] = time.time()
        self.changed.set()

    def _write_loop(self):
        while True:
            self.changed.wait()
            self.changed.clear()
            with self.lock:
                data = self.data.copy()
                stopping = self.stopping
            try:
                write_state(self.path, data)
            except OSError:
                LOGGER.exception(message("status", "write_failed", path=self.path))
            if stopping:
                return

    def close(self):
        with self.lock:
            self.stopping = True
        self.changed.set()
        self.thread.join(timeout=1)
        if self.thread.is_alive():
            LOGGER.warning(message("status", "writer_busy", path=self.path))
