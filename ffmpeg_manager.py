import logging
import subprocess

from bridge_common import BridgeError, message


LOGGER = logging.getLogger("rtsp_bridge")


def start_ffmpeg(ffmpeg_path, width, height, frame_rate, preset, crf, rtsp_url):
    keyframe_interval = max(1, round(frame_rate * 2))
    command = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "warning",
        "-nostats",
        "-f",
        "rawvideo",
        "-pixel_format",
        "bgr24",
        "-video_size",
        f"{width}x{height}",
        "-framerate",
        f"{frame_rate:.6f}",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-tune",
        "zerolatency",
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-bf",
        "0",
        "-g",
        str(keyframe_interval),
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        rtsp_url,
    ]
    LOGGER.info(
        message(
            "ffmpeg",
            "starting",
            width=width,
            height=height,
            fps=frame_rate,
            preset=preset,
            crf=crf,
        )
    )
    return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)


def write_frame(process, frame_data, expected_size):
    if process.poll() is not None:
        raise BridgeError(message("ffmpeg", "exited", code=process.returncode))
    if process.stdin is None:
        raise BridgeError(message("ffmpeg", "no_pipe"))
    try:
        written = process.stdin.write(frame_data)
        process.stdin.flush()
    except (BrokenPipeError, OSError) as exc:
        raise BridgeError(message("ffmpeg", "write_failed", code=process.poll())) from exc
    if written != expected_size:
        raise BridgeError(
            message("ffmpeg", "short_write", written=written, expected=expected_size)
        )


def stop_ffmpeg(process):
    if process is None:
        return

    if process.stdin is not None:
        try:
            process.stdin.close()
        except OSError as exc:
            LOGGER.warning(message("ffmpeg", "pipe_close_failed", error=exc))

    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        LOGGER.warning(message("ffmpeg", "terminate"))
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            LOGGER.error(message("ffmpeg", "kill"))
            process.kill()
            process.wait()
