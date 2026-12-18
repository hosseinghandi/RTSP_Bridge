import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit

from bridge_common import message
from discovery_state import valid_serial
from telemetry import worker_status_path


MANAGER_MAX_AGE = 20
DISCOVERY_MAX_AGE = 20
WORKER_MAX_AGE = 20
SAMPLE_MAX_AGE = 20


def finite_number(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def stale(timestamp, max_age):
    return not finite_number(timestamp) or not -5 <= time.time() - timestamp <= max_age


def read_json(path):
    with path.open(encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, dict) or value.get("version") != 1:
        raise ValueError(message("status", "invalid_data", path=path))
    return value


def read_manager(directory):
    path = directory / "manager.json"
    data = read_json(path)
    workers = data.get("workers")
    visible = data.get("visible")
    if (
        not finite_number(data.get("updated_at"))
        or type(data.get("running")) is not bool
        or type(data.get("discovery_available")) is not bool
        or (data.get("observed_at") is not None and not finite_number(data["observed_at"]))
        or not isinstance(visible, list)
        or any(not valid_serial(serial) for serial in visible)
        or len(visible) != len(set(visible))
        or not isinstance(workers, dict)
        or any(
            not valid_serial(serial)
            or not isinstance(worker, dict)
            or type(worker.get("running")) is not bool
            or (worker.get("instance") is not None and not isinstance(worker["instance"], str))
            or (worker["running"] and not worker.get("instance"))
            for serial, worker in workers.items()
        )
    ):
        raise ValueError(message("status", "invalid_data", path=path))
    return data


def read_worker(directory, serial, instance):
    path = worker_status_path(directory, serial)
    data = read_json(path)
    if data.get("serial") != serial or data.get("instance") != instance:
        raise ValueError(message("status", "wrong_worker"))
    if (
        not finite_number(data.get("updated_at"))
        or not isinstance(data.get("state"), str)
        or data["state"] not in {"starting", "connecting", "connected", "streaming", "retrying", "stopped"}
        or (data.get("configured_fps") is not None and not finite_number(data["configured_fps"]))
        or any(data.get(key) is not None and (type(data[key]) is not int or data[key] <= 0)
               for key in ("width", "height"))
        or (data.get("last_error") is not None and not isinstance(data["last_error"], str))
        or (data.get("error_at") is not None and not finite_number(data["error_at"]))
    ):
        raise ValueError(message("status", "invalid_data", path=path))
    sample = data.get("metrics")
    if sample is not None:
        if not isinstance(sample, dict) or not finite_number(sample.get("sampled_at")):
            raise ValueError(message("status", "invalid_data", path=path))
        for key in ("retrieved_fps", "processed_fps", "conversion_ms", "ffmpeg_write_ms"):
            if sample.get(key) is not None and not finite_number(sample[key]):
                raise ValueError(message("status", "invalid_data", path=path))
        for key in ("lost_total", "delivered_total", "incomplete", "missing_images", "timeouts"):
            if sample.get(key) is not None and (type(sample[key]) is not int or sample[key] < 0):
                raise ValueError(message("status", "invalid_data", path=path))
    return data


def discovery_label(manager, serial):
    if (
        stale(manager["updated_at"], MANAGER_MAX_AGE)
        or not manager["running"]
        or not manager["discovery_available"]
        or stale(manager["observed_at"], DISCOVERY_MAX_AGE)
    ):
        return message("status", "unknown")
    return message("status", "visible" if serial in manager["visible"] else "missing")


def worker_info(directory, manager, serial):
    worker = manager["workers"][serial]
    if not worker["running"]:
        return message("status", "worker_stopped"), None
    try:
        data = read_worker(directory, serial, worker["instance"])
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return message("status", "worker_unavailable", error=exc), None
    if stale(manager["updated_at"], MANAGER_MAX_AGE) or not manager["running"] or stale(data["updated_at"], WORKER_MAX_AGE):
        return message("status", "worker_stale", state=data["state"]), data
    return message("status", "worker_running", state=data["state"]), data


def print_warnings(manager):
    if stale(manager["updated_at"], MANAGER_MAX_AGE):
        print(message("status", "manager_stale"))
    if not manager["running"]:
        print(message("status", "manager_stopped"))
    if not manager["discovery_available"] or stale(manager["observed_at"], DISCOVERY_MAX_AGE):
        print(message("status", "discovery_unavailable"))


def list_cameras(directory, manager):
    print_warnings(manager)
    if not manager["workers"]:
        print(message("status", "empty"))
    for serial in sorted(manager["workers"]):
        worker, _ = worker_info(directory, manager, serial)
        print(message("status", "serial_line", serial=serial, discovery=discovery_label(manager, serial), worker=worker))


def choose_serials(manager):
    serials = sorted(manager["workers"])
    if not serials:
        return []
    while True:
        choice = input(message("status", "choose")).strip()
        if choice.lower() == "all":
            return serials
        if choice in manager["workers"]:
            return [choice]
        print(message("status", "invalid_choice"))


def ask_yes_no(prompt):
    while True:
        answer = input(prompt).strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("n", "no"):
            return False
        print(message("status", "yes_no"))


def ask_interval():
    while True:
        try:
            value = float(input(message("status", "interval")).strip())
            if math.isfinite(value) and value >= 1:
                return value
        except ValueError:
            pass
        print(message("status", "invalid_interval"))


def formatted_time(value):
    if not finite_number(value):
        return "unavailable"
    try:
        return datetime.fromtimestamp(value).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except (OverflowError, OSError, ValueError):
        return "invalid timestamp"


def display_number(value):
    if value is None:
        return "unavailable"
    return f"{value:.2f}" if isinstance(value, float) else str(value)


def display_performance(directory, manager, serials, rtsp_base):
    print_warnings(manager)
    for serial in serials:
        if serial not in manager["workers"]:
            print(message("status", "no_longer_present", serial=serial))
            continue
        worker, data = worker_info(directory, manager, serial)
        data = data or {}
        sample = data.get("metrics") or {}
        sampled_at = sample.get("sampled_at")
        sample_time = formatted_time(sampled_at)
        if sampled_at is not None:
            sample_time = message("status", "sample_stale" if stale(sampled_at, SAMPLE_MAX_AGE) else "sample_current", time=sample_time)
        width, height = data.get("width"), data.get("height")
        error = "unavailable"
        if data.get("last_error"):
            error = message("status", "error_detail", error=data["last_error"], time=formatted_time(data.get("error_at")))
        print(message(
            "status", "details",
            serial=serial, discovery=discovery_label(manager, serial), worker=worker,
            url=f"{rtsp_base}/{quote(serial, safe='')}",
            configured_fps=display_number(data.get("configured_fps")),
            resolution=f"{width}x{height}" if width and height else "unavailable",
            sample_time=sample_time,
            retrieved_fps=display_number(sample.get("retrieved_fps")),
            processed_fps=display_number(sample.get("processed_fps")),
            lost=display_number(sample.get("lost_total")),
            delivered=display_number(sample.get("delivered_total")),
            incomplete=display_number(sample.get("incomplete")),
            missing_images=display_number(sample.get("missing_images")),
            timeouts=display_number(sample.get("timeouts")),
            conversion=display_number(sample.get("conversion_ms")),
            pipe=display_number(sample.get("ffmpeg_write_ms")),
            error=error,
        ))
    print(message("status", "counter_note"))


def chrome_path():
    executable = shutil.which("chrome.exe")
    if executable:
        return executable
    for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        root = os.environ.get(name)
        if root:
            path = Path(root) / "Google" / "Chrome" / "Application" / "chrome.exe"
            if path.is_file():
                return str(path)
    raise FileNotFoundError(message("status", "chrome_missing"))


def base_url(value, schemes, kind):
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme in schemes and parsed.hostname is not None and parsed.port != 0
            and parsed.username is None and parsed.password is None
            and not parsed.query and not parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(message("status", "invalid_url", kind=kind, url=value))
    return value.rstrip("/")


def parse_args():
    parser = argparse.ArgumentParser(description=message("status", "description"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--serial-cam", action="store_true", help=message("status", "serial_mode"))
    mode.add_argument("--performance", action="store_true", help=message("status", "performance_mode"))
    mode.add_argument("--open", action="store_true", help=message("status", "open_mode"))
    parser.add_argument("--status-dir", type=Path, required=True, help=message("status", "directory"))
    parser.add_argument("--rtsp-base-url", default="rtsp://127.0.0.1:8554", help=message("status", "rtsp_base"))
    parser.add_argument("--browser-base-url", default="http://127.0.0.1:8889", help=message("status", "browser_base"))
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        rtsp_base = base_url(args.rtsp_base_url, ("rtsp",), "RTSP")
        browser_base = base_url(args.browser_base_url, ("http", "https"), "browser")
        manager = read_manager(args.status_dir)
        list_cameras(args.status_dir, manager)
        if args.serial_cam:
            return 0
        serials = choose_serials(manager)
        if not serials:
            return 0
        if args.open:
            if len(serials) > 1 and not ask_yes_no(message("status", "confirm_tabs", count=len(serials))):
                print(message("status", "cancelled"))
                return 0
            urls = [f"{browser_base}/{quote(serial, safe='')}/" for serial in serials]
            subprocess.Popen([chrome_path(), *urls])
            print(message("status", "opened", urls=", ".join(urls)))
            print(message("status", "open_note"))
            return 0
        refresh = ask_yes_no(message("status", "refresh"))
        interval = ask_interval() if refresh else None
        while True:
            display_performance(args.status_dir, manager, serials, rtsp_base)
            if interval is None:
                return 0
            time.sleep(interval)
            manager = read_manager(args.status_dir)
    except KeyboardInterrupt:
        print(message("status", "interrupted"))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(message("status", "unavailable", error=exc), file=sys.stderr)
        if isinstance(exc, FileNotFoundError) and not args.status_dir.joinpath("manager.json").exists():
            print(message("status", "not_installed"), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
