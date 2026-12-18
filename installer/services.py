import logging
import os
from pathlib import Path
import socket
import subprocess
import time
import winreg


LOGGER = logging.getLogger("installer")
MEDIA_SERVICE = "RTSPBridgeMediaMTX"
DISCOVERY_SERVICE = "RTSPBridgeDiscovery"
MANAGER_SERVICE = "RTSPBridgeManager"
LEGACY_SERVICE = "RTSPBridgeCamera"
SERVICE_NAMES = (MEDIA_SERVICE, DISCOVERY_SERVICE, MANAGER_SERVICE)
APP_FILES = (
    "bridge.py", "bridge_common.py", "camera.py", "ffmpeg_manager.py",
    "performance.py", "messages.json", "discovery.py", "discovery_state.py",
    "bridge_manager.py", "managed_worker.py", "worker_job.py", "telemetry.py",
    "camera_status.py", "RTSPBridgeStatus.cmd", "HOW_TO_USE.txt",
)


def state_directory():
    return Path(os.environ["ProgramData"]) / "RTSP Bridge" / "state"


def state_file():
    return state_directory() / "discovery.json"


def status_directory():
    return Path(os.environ["ProgramData"]) / "RTSP Bridge" / "status"


def run(command, timeout=30, env=None):
    LOGGER.debug("Running: %s", subprocess.list2cmdline([str(value) for value in command]))
    try:
        result = subprocess.run(
            [str(value) for value in command], capture_output=True, text=True,
            errors="replace", timeout=timeout, check=True, env=env,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"Command failed ({exc.returncode}): {exc.stderr.strip() or exc.stdout.strip()}"
        ) from exc
    if result.stdout.strip():
        LOGGER.debug("%s", result.stdout.strip())
    return result


def ensure_absent():
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        for name in (*SERVICE_NAMES, LEGACY_SERVICE):
            try:
                key = winreg.OpenKey(root, name)
            except FileNotFoundError:
                continue
            else:
                key.Close()
                raise RuntimeError(f"Service {name} already exists; installation cannot overwrite it.")


def install(app, logs, sdk_environment):
    nssm = app / "nssm.exe"
    logs.mkdir(parents=True, exist_ok=True)
    run(["icacls.exe", logs, "/grant", "*S-1-5-19:(OI)(CI)M"])
    media_data = logs / "mediamtx-data"
    media_data.mkdir()
    state = state_directory()
    state.mkdir(parents=True, exist_ok=False)
    run([
        "icacls.exe", state, "/inheritance:r", "/grant:r",
        "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-19:(OI)(CI)M",
    ])
    status = status_directory()
    status.mkdir(parents=True, exist_ok=False)
    run([
        "icacls.exe", status, "/inheritance:r", "/grant:r",
        "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
        "*S-1-5-19:(OI)(CI)M", "*S-1-5-11:(OI)(CI)RX",
    ])
    created = []
    try:
        for name, executable, arguments, directory in (
            (MEDIA_SERVICE, app / "tools" / "mediamtx" / "mediamtx.exe",
             [app / "tools" / "mediamtx" / "mediamtx.yml"], media_data),
            (DISCOVERY_SERVICE, app / "python" / "python.exe",
             ["-B", app / "discovery.py", "--state-file", state_file()], app),
            (MANAGER_SERVICE, app / "python" / "python.exe",
             ["-B", app / "bridge_manager.py", "--state-file", state_file(),
              "--status-dir", status], app),
        ):
            run([nssm, "install", name, executable,
                 subprocess.list2cmdline([str(argument) for argument in arguments])])
            created.append(name)
            configure_existing(nssm, name, directory, logs)
            if name in (DISCOVERY_SERVICE, MANAGER_SERVICE):
                run([nssm, "set", name, "AppEnvironmentExtra",
                     *[f"{key}={value}" for key, value in sdk_environment.items()]])
            if name == MANAGER_SERVICE:
                run([nssm, "set", name, "AppStopMethodConsole", "12000"])
        for name in SERVICE_NAMES:
            LOGGER.info("Starting service: %s", name)
            run(["sc.exe", "start", name])
            wait_for_status(nssm, name, "SERVICE_RUNNING")
            if name == MEDIA_SERVICE:
                wait_for_rtsp()
    except Exception:
        for name in reversed(created):
            try:
                status = run([nssm, "status", name]).stdout.strip()
                if status != "SERVICE_STOPPED":
                    run(["sc.exe", "stop", name])
                    wait_for_status(nssm, name, "SERVICE_STOPPED")
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                LOGGER.warning("Could not stop %s during rollback: %s", name, exc)
            try:
                run([nssm, "remove", name, "confirm"])
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                LOGGER.error("Could not remove %s during rollback: %s", name, exc)
        raise


def wait_for_status(nssm, name, expected):
    deadline = time.monotonic() + 60
    status = ""
    while time.monotonic() < deadline:
        status = run([nssm, "status", name]).stdout.strip()
        if status == expected:
            return
        if expected == "SERVICE_RUNNING" and status == "SERVICE_STOPPED":
            raise RuntimeError(f"Service {name} stopped during startup.")
        time.sleep(1)
    raise RuntimeError(f"Service {name} did not reach {expected}; last state: {status}.")


def wait_for_rtsp():
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 8554), timeout=1):
                return
        except OSError:
            time.sleep(1)
    raise RuntimeError("MediaMTX did not open RTSP port 8554; check its service logs.")


def configure_existing(nssm, name, directory, logs):
    for setting, values in (
        ("AppDirectory", [directory]),
        ("ObjectName", [r"NT AUTHORITY\LocalService", ""]),
        ("Start", ["SERVICE_AUTO_START"]),
        ("AppExit", ["Default", "Restart"]),
        ("AppRestartDelay", ["5000"]),
        ("AppStdout", [logs / f"{name}-stdout.log"]),
        ("AppStderr", [logs / f"{name}-stderr.log"]),
        ("AppRotateFiles", ["1"]),
        ("AppRotateOnline", ["1"]),
        ("AppRotateBytes", [str(10 * 1024 * 1024)]),
    ):
        run([nssm, "set", name, setting, *values])
