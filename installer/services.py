import logging
import socket
import subprocess
import time
import winreg


LOGGER = logging.getLogger("installer")
MEDIA_SERVICE = "RTSPBridgeMediaMTX"
BRIDGE_SERVICE = "RTSPBridgeCamera"


def run(command, timeout=30):
    LOGGER.debug("Running: %s", subprocess.list2cmdline([str(value) for value in command]))
    try:
        result = subprocess.run(
            [str(value) for value in command], capture_output=True, text=True,
            errors="replace", timeout=timeout, check=True,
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
        for name in (MEDIA_SERVICE, BRIDGE_SERVICE):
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
    created = []
    try:
        for name, executable, arguments, directory in (
            (MEDIA_SERVICE, app / "tools" / "mediamtx" / "mediamtx.exe",
             [app / "tools" / "mediamtx" / "mediamtx.yml"], media_data),
            (BRIDGE_SERVICE, app / "python" / "python.exe",
             ["-B", app / "bridge.py"], app),
        ):
            run([nssm, "install", name, executable,
                 subprocess.list2cmdline([str(argument) for argument in arguments])])
            created.append(name)
            configure_existing(nssm, name, directory, logs)
            if name == BRIDGE_SERVICE:
                run([nssm, "set", name, "AppEnvironmentExtra",
                     *[f"{key}={value}" for key, value in sdk_environment.items()]])
        run([nssm, "set", BRIDGE_SERVICE, "DependOnService", MEDIA_SERVICE])
        for name in (MEDIA_SERVICE, BRIDGE_SERVICE):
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
