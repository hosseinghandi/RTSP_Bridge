import _thread
import logging
import sys
import threading

import bridge
from bridge_common import message


def watch_parent():
    sys.stdin.buffer.read(1)
    _thread.interrupt_main()


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s [pid=%(process)d]: %(message)s",
    )
    if sys.stdin.buffer.read(1) != b"1":
        raise RuntimeError(message("manager", "worker_start_failed"))
    threading.Thread(target=watch_parent, daemon=True).start()
    return bridge.main()


if __name__ == "__main__":
    raise SystemExit(main())
