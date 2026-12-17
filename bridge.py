import argparse
import logging
import math
import time
from pathlib import Path

import stapipy as st

from bridge_common import BridgeError, message
from camera import run_camera_session


LOGGER = logging.getLogger("rtsp_bridge")
DEFAULT_FFMPEG = Path(__file__).resolve().parent / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
DEFAULT_RTSP_URL = "rtsp://127.0.0.1:8554/camera-middle-point"
MAX_RECONNECT_DELAY_SECONDS = 30


def parse_args():
    parser = argparse.ArgumentParser(description=message("cli", "description"))
    parser.add_argument("--url", default=DEFAULT_RTSP_URL, help=message("cli", "url"))
    parser.add_argument(
        "--ffmpeg", type=Path, default=DEFAULT_FFMPEG, help=message("cli", "ffmpeg")
    )
    parser.add_argument("--fps", type=float, help=message("cli", "fps"))
    parser.add_argument(
        "--preset",
        choices=("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"),
        default="veryfast",
        help=message("cli", "preset"),
    )
    parser.add_argument("--crf", type=int, default=18, help=message("cli", "crf"))
    return parser.parse_args()


def validate_args(args):
    if not args.ffmpeg.is_file():
        raise FileNotFoundError(message("validation", "ffmpeg_not_found", path=args.ffmpeg))
    if not args.url.startswith("rtsp://"):
        raise ValueError(message("validation", "invalid_url"))
    if not 0 <= args.crf <= 51:
        raise ValueError(message("validation", "invalid_crf"))
    if args.fps is not None and (not math.isfinite(args.fps) or args.fps <= 0):
        raise ValueError(message("validation", "invalid_fps"))


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = parse_args()
    validate_args(args)
    reconnect_delay = 1

    st.initialize()
    LOGGER.info(message("bridge", "publishing", url=args.url))
    try:
        while True:
            try:
                run_camera_session(args)
                raise BridgeError(message("bridge", "session_ended"))
            except KeyboardInterrupt:
                raise
            except Exception:
                LOGGER.exception(message("bridge", "retry", delay=reconnect_delay))
                time.sleep(reconnect_delay)
                reconnect_delay = min(reconnect_delay * 2, MAX_RECONNECT_DELAY_SECONDS)
    except KeyboardInterrupt:
        LOGGER.info(message("bridge", "shutdown"))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
