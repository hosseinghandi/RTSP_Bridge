import argparse
import logging
import math
import time
import uuid
from pathlib import Path

import stapipy as st

from bridge_common import BridgeError, message
from camera import run_camera_session


LOGGER = logging.getLogger("rtsp_bridge")
DEFAULT_FFMPEG = Path(__file__).resolve().parent / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
DEFAULT_PRESET = "veryfast"
DEFAULT_CRF = 18
MAX_RECONNECT_DELAY_SECONDS = 30

# Command-line options:
# --serial	Selects a camera by serial. Without it, the first available camera is used.
# --url	Sets the RTSP publishing URL. Default: rtsp://127.0.0.1:8889/<camera-serial>.
# --ffmpeg	Selects a different FFmpeg executable.
# --fps	Tells FFmpeg the input frame rate. It does not change the camera’s frame rate.
# --preset	Changes encoding speed versus compression. Default: veryfast.
# --crf	Changes H.264 quality: lower generally means better quality and larger files. Default: 18.
# --help	Shows the options without starting a stream.


def parse_args():
    parser = argparse.ArgumentParser(description=message("cli", "description"))
    parser.add_argument("--url", help=message("cli", "url"))
    parser.add_argument("--serial", help=message("cli", "serial"))
    parser.add_argument(
        "--ffmpeg", type=Path, default=DEFAULT_FFMPEG, help=message("cli", "ffmpeg")
    )
    parser.add_argument("--fps", type=float, help=message("cli", "fps"))
    parser.add_argument(
        "--preset",
        choices=("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"),
        default=DEFAULT_PRESET,
        help=message("cli", "preset"),
    )
    parser.add_argument("--crf", type=int, default=DEFAULT_CRF, help=message("cli", "crf"))
    parser.add_argument("--status-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--status-instance", help=argparse.SUPPRESS)
    return parser.parse_args()


def validate_args(args):
    if not args.ffmpeg.is_file():
        raise FileNotFoundError(message("validation", "ffmpeg_not_found", path=args.ffmpeg))
    if args.url is not None and not args.url.startswith("rtsp://"):
        raise ValueError(message("validation", "invalid_url"))
    if not 0 <= args.crf <= 51:
        raise ValueError(message("validation", "invalid_crf"))
    if args.fps is not None and (not math.isfinite(args.fps) or args.fps <= 0):
        raise ValueError(message("validation", "invalid_fps"))
    if bool(args.status_file) != bool(args.status_instance) or (args.status_file and not args.serial):
        raise ValueError(message("status", "invalid_worker_options"))


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    args = parse_args()
    validate_args(args)
    reconnect_delay = 1

    status = None
    if args.status_file:
        from telemetry import StatusWriter
        status = StatusWriter(args.status_file, args.status_instance, args.serial)
    try:
        st.initialize()
        try:
            while True:
                try:
                    if status:
                        status.update(
                            state="connecting", session=uuid.uuid4().hex,
                            metrics=None, width=None, height=None, configured_fps=None,
                        )
                    run_camera_session(args, status)
                    raise BridgeError(message("bridge", "session_ended"))
                except KeyboardInterrupt:
                    raise
                except Exception as exc:
                    if status:
                        status.update(state="retrying", last_error=type(exc).__name__, error_at=time.time())
                    LOGGER.exception(message("bridge", "retry", delay=reconnect_delay))
                    time.sleep(reconnect_delay)
                    reconnect_delay = min(reconnect_delay * 2, MAX_RECONNECT_DELAY_SECONDS)
        except KeyboardInterrupt:
            LOGGER.info(message("bridge", "shutdown"))
            return 0
    finally:
        if status:
            status.update(state="stopped")
            status.close()


if __name__ == "__main__":
    raise SystemExit(main())
