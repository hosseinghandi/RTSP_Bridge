import logging
import math
import re
import time

import stapipy as st

from bridge_common import BridgeError, message
from ffmpeg_manager import start_ffmpeg, stop_ffmpeg, write_frame
from performance import PerformanceMetrics


LOGGER = logging.getLogger("rtsp_bridge")
BUFFER_TIMEOUT_MS = 1000
FRAME_STALL_TIMEOUT_SECONDS = 5
DEFAULT_RTSP_BASE_URL = "rtsp://127.0.0.1:8554"


def publish_url(device, override):
    if override is not None:
        return override
    serial = device.info.serial_number
    if not serial or serial in (".", "..") or not re.fullmatch(r"[A-Za-z0-9_.~-]+", serial):
        raise BridgeError(message("camera", "invalid_serial", serial=serial))
    return f"{DEFAULT_RTSP_BASE_URL}/{serial}"


def read_camera_fps(device, override):
    if override is not None:
        return override

    node = device.remote_port.nodemap.get_node("AcquisitionFrameRate")
    if node is None or not node.is_implemented or not node.is_available or not node.is_readable:
        raise BridgeError(message("camera", "fps_unavailable"))

    interface_type = node.principal_interface_type
    if interface_type == st.EGCInterfaceType.IInteger:
        frame_rate = st.PyIInteger(node).value
    elif interface_type == st.EGCInterfaceType.IFloat:
        frame_rate = st.PyIFloat(node).value
    else:
        raise BridgeError(message("camera", "fps_not_numeric"))

    if not math.isfinite(frame_rate) or frame_rate <= 0:
        raise BridgeError(message("camera", "fps_invalid", fps=frame_rate))
    return frame_rate


def create_camera(system, serial):
    if serial is None:
        return system.create_first_device()

    matches = []
    system.update_interface_list()
    for index in range(system.interface_count):
        interface = system.get_interface(index)
        interface.update_device_list()
        for device_index in range(interface.device_count):
            info = interface.get_device_info(device_index)
            if info.serial_number == serial:
                matches.append((interface, info.device_id))
    if not matches:
        raise BridgeError(message("camera", "serial_not_found", serial=serial))
    if len(matches) != 1:
        raise BridgeError(message("camera", "serial_ambiguous", serial=serial))
    interface, device_id = matches[0]
    return interface.create_device_by_id(device_id)


def run_camera_session(args, status=None):
    system = st.create_system()
    device = None
    stream = None
    process = None
    device_started = False
    stream_started = False

    try:
        device = create_camera(system, args.serial)
        LOGGER.info(
            message("camera", "connected", name=device.info.display_name, model=device.info.model)
        )
        url = publish_url(device, args.url)
        LOGGER.info(message("bridge", "publishing", url=url))
        frame_rate = read_camera_fps(device, args.fps)
        if status is not None:
            status.update(state="connected", configured_fps=frame_rate)
        converter = st.create_converter(st.EStConverterType.PixelFormat)
        converter.destination_pixel_format = st.EStPixelFormatNamingConvention.BGR8
        stream = device.create_datastream()

        stream.start_acquisition()
        stream_started = True
        device.acquisition_start()
        device_started = True

        last_frame_time = time.monotonic()
        metrics = PerformanceMetrics(
            stream, on_report=(lambda sample: status.update(metrics=sample)) if status else None
        )
        width = None
        height = None
        first_frame = True

        while stream.is_grabbing:
            wait_started = time.perf_counter()
            buffer = stream.retrieve_buffer(BUFFER_TIMEOUT_MS, st.EStTimeoutHandling.Return)
            metrics.record_wait(time.perf_counter() - wait_started, buffer is not None)
            now = time.monotonic()
            if buffer is None:
                metrics.report_if_due()
                if now - last_frame_time >= FRAME_STALL_TIMEOUT_SECONDS:
                    raise BridgeError(
                        message("camera", "frame_stall", seconds=FRAME_STALL_TIMEOUT_SECONDS)
                    )
                continue

            with buffer:
                check_started = time.perf_counter()
                info = buffer.info
                image_present = info.is_image_present
                metrics.check_incomplete(info)
                metrics.check_seconds += time.perf_counter() - check_started
                if not image_present:
                    metrics.missing_images += 1
                    metrics.report_if_due()
                    continue

                convert_started = time.perf_counter()
                image = converter.convert(buffer.get_image())
                metrics.convert_seconds += time.perf_counter() - convert_started
                data_started = time.perf_counter()
                current_width = image.width
                current_height = image.height
                frame_data = image.get_image_data()
                metrics.data_seconds += time.perf_counter() - data_started
                check_started = time.perf_counter()
                expected_size = current_width * current_height * 3
                if len(frame_data) != expected_size:
                    raise BridgeError(
                        message(
                            "camera",
                            "frame_size",
                            actual=len(frame_data),
                            expected=expected_size,
                            width=current_width,
                            height=current_height,
                        )
                    )
                metrics.check_seconds += time.perf_counter() - check_started

                if process is None:
                    width = current_width
                    height = current_height
                    process = start_ffmpeg(
                        args.ffmpeg, width, height, frame_rate, args.preset, args.crf, url
                    )
                else:
                    check_started = time.perf_counter()
                    if (current_width, current_height) != (width, height):
                        raise BridgeError(
                            message(
                                "camera",
                                "dimensions_changed",
                                old_width=width,
                                old_height=height,
                                width=current_width,
                                height=current_height,
                            )
                        )
                    metrics.check_seconds += time.perf_counter() - check_started

                pipe_started = time.perf_counter()
                write_frame(process, frame_data, expected_size)
                pipe_duration = time.perf_counter() - pipe_started
                metrics.pipe_seconds += pipe_duration
                metrics.pipe_max = max(metrics.pipe_max, pipe_duration)

            last_frame_time = time.monotonic()
            if first_frame and status is not None:
                status.update(state="streaming", width=width, height=height)
            first_frame = False
            metrics.processed += 1
            metrics.report_if_due()

        raise BridgeError(message("camera", "stopped"))
    finally:
        stop_ffmpeg(process)
        for operation, started, label in (
            (device.acquisition_stop if device is not None else None, device_started, "camera"),
            (stream.stop_acquisition if stream is not None else None, stream_started, "datastream"),
        ):
            if started:
                try:
                    operation()
                except Exception:
                    LOGGER.exception(message("camera", "stop_failed", label=label))

        for resource, label in ((stream, "datastream"), (device, "camera"), (system, "system")):
            if resource is not None:
                try:
                    resource.release()
                except Exception:
                    LOGGER.exception(message("camera", "release_failed", label=label))
