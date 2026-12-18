import logging
import time

import stapipy as st

from bridge_common import message


LOGGER = logging.getLogger("rtsp_bridge")
REPORT_INTERVAL_SECONDS = 5


def mean_milliseconds(seconds, count):
    return f"{1000 * seconds / count:.2f}" if count else "unavailable"


class PerformanceMetrics:
    def __init__(self, stream, on_report=None):
        self.stream = stream
        self.on_report = on_report
        self.started = time.monotonic()
        self.incomplete_available = True
        self.counter_names = ("StreamDeliveredFrameCount", "StreamLostFrameCount")
        self.unavailable_counters = set()
        self.reset()

    def reset(self):
        self.buffers = 0
        self.timeouts = 0
        self.missing_images = 0
        self.incomplete = 0
        self.processed = 0
        self.wait_seconds = 0.0
        self.wait_max = 0.0
        self.check_seconds = 0.0
        self.convert_seconds = 0.0
        self.data_seconds = 0.0
        self.pipe_seconds = 0.0
        self.pipe_max = 0.0

    def record_wait(self, duration, received):
        self.wait_seconds += duration
        self.wait_max = max(self.wait_max, duration)
        if received:
            self.buffers += 1
        else:
            self.timeouts += 1

    def check_incomplete(self, info):
        if not self.incomplete_available:
            return
        try:
            if info.is_incomplete:
                self.incomplete += 1
        except (st.PyStError, AttributeError) as exc:
            self.incomplete_available = False
            LOGGER.warning(message("performance", "incomplete_unavailable", error=exc))

    def stream_counter(self, name):
        if name in self.unavailable_counters:
            return "unavailable"
        try:
            node = self.stream.port.nodemap.get_node(name)
            if node is None or not node.is_available or not node.is_readable:
                self.unavailable_counters.add(name)
                return "unavailable"
            return str(int(node.value))
        except (st.PyStError, AttributeError, TypeError, ValueError) as exc:
            self.unavailable_counters.add(name)
            LOGGER.warning(message("performance", "counter_unavailable", name=name, error=exc))
            return "unavailable"

    def report_if_due(self):
        now = time.monotonic()
        elapsed = now - self.started
        if elapsed < REPORT_INTERVAL_SECONDS:
            return

        waits = self.buffers + self.timeouts
        delivered_total = self.stream_counter(self.counter_names[0])
        lost_total = self.stream_counter(self.counter_names[1])
        LOGGER.info(
            message(
                "performance",
                "summary",
                elapsed=elapsed,
                buffers=self.buffers,
                retrieved_fps=self.buffers / elapsed,
                processed=self.processed,
                processed_fps=self.processed / elapsed,
                missing=self.missing_images,
                incomplete=str(self.incomplete) if self.incomplete_available else "unavailable",
                timeouts=self.timeouts,
                wait_ms=mean_milliseconds(self.wait_seconds, waits),
                wait_max_ms=1000 * self.wait_max,
                check_ms=mean_milliseconds(self.check_seconds, self.buffers),
                convert_ms=mean_milliseconds(self.convert_seconds, self.processed),
                data_ms=mean_milliseconds(self.data_seconds, self.processed),
                pipe_ms=mean_milliseconds(self.pipe_seconds, self.processed),
                pipe_max_ms=1000 * self.pipe_max,
                delivered_total=delivered_total,
                lost_total=lost_total,
            )
        )
        if self.on_report is not None:
            self.on_report({
                "sampled_at": time.time(),
                "elapsed": elapsed,
                "retrieved_fps": self.buffers / elapsed,
                "processed_fps": self.processed / elapsed,
                "missing_images": self.missing_images,
                "incomplete": self.incomplete if self.incomplete_available else None,
                "timeouts": self.timeouts,
                "delivered_total": None if delivered_total == "unavailable" else int(delivered_total),
                "lost_total": None if lost_total == "unavailable" else int(lost_total),
                "conversion_ms": 1000 * self.convert_seconds / self.processed if self.processed else None,
                "ffmpeg_write_ms": 1000 * self.pipe_seconds / self.processed if self.processed else None,
            })
        self.reset()
        self.started = time.monotonic()
