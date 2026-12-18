import ctypes
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import winreg

import services


LOGGER = logging.getLogger("installer")
SERVICE_ROOT = r"SYSTEM\CurrentControlSet\Services"


def service_values(name):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{SERVICE_ROOT}\\{name}") as key:
            image, _ = winreg.QueryValueEx(key, "ImagePath")
            with winreg.OpenKey(key, "Parameters") as parameters:
                application, _ = winreg.QueryValueEx(parameters, "Application")
                arguments, _ = winreg.QueryValueEx(parameters, "AppParameters")
    except FileNotFoundError as exc:
        raise RuntimeError(f"Cannot verify service {name}; uninstall stopped.") from exc
    return os.path.expandvars(image), os.path.expandvars(application), arguments


def same_path(left, right):
    return os.path.normcase(os.path.normpath(str(left))) == os.path.normcase(os.path.normpath(str(right)))


def check_no_reparse(path):
    for current in (path, *path.parents):
        if current.exists() and current.lstat().st_file_attributes & 0x400:
            raise RuntimeError(f"Refusing to remove a path containing a junction or link: {current}")


def installation_paths():
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Run the uninstaller as administrator.")

    manager_image, manager_app, manager_args = service_values(services.MANAGER_SERVICE)
    discovery_image, discovery_app, discovery_args = service_values(services.DISCOVERY_SERVICE)
    media_image, media_app, media_args = service_values(services.MEDIA_SERVICE)
    target = Path(manager_app).parent.parent
    program_data = Path(os.environ["ProgramData"]) / "RTSP Bridge"
    local_data = Path(os.environ["LOCALAPPDATA"]) / "RTSP Bridge"
    expected = (
        (manager_image.strip('"'), target / "nssm.exe"),
        (discovery_image.strip('"'), target / "nssm.exe"),
        (media_image.strip('"'), target / "nssm.exe"),
        (manager_app, target / "python" / "python.exe"),
        (discovery_app, target / "python" / "python.exe"),
        (media_app, target / "tools" / "mediamtx" / "mediamtx.exe"),
    )
    if any(not same_path(actual, wanted) for actual, wanted in expected):
        raise RuntimeError("Service paths do not match an RTSP Bridge installation.")
    manager_command = [
        "-B", str(target / "bridge_manager.py"), "--state-file", str(services.state_file())
    ]
    valid_manager_args = (
        subprocess.list2cmdline(manager_command),
        subprocess.list2cmdline([*manager_command, "--status-dir", str(services.status_directory())]),
    )
    if manager_args not in valid_manager_args:
        raise RuntimeError("Manager service arguments do not match the installation.")
    if discovery_args != subprocess.list2cmdline([
        "-B", str(target / "discovery.py"), "--state-file", str(services.state_file())
    ]):
        raise RuntimeError("Discovery service arguments do not match the installation.")
    if media_args != subprocess.list2cmdline([str(target / "tools" / "mediamtx" / "mediamtx.yml")]):
        raise RuntimeError("MediaMTX service arguments do not match the installation.")
    if not target.is_absolute() or len(target.parts) < 3 or not (target / "nssm.exe").is_file():
        raise RuntimeError("Installation folder is missing or unsafe to remove.")

    protected = [Path(os.environ["WINDIR"]), Path(os.environ["ProgramFiles"]),
                 Path(os.environ["ProgramData"]), Path(os.environ["USERPROFILE"])]
    for path in protected:
        if target == path or target in path.parents:
            raise RuntimeError(f"Refusing to remove a protected system or user folder: {target}")
    for path in (target, program_data, local_data):
        check_no_reparse(path)
    return target, program_data, local_data


def uninstall(target, program_data, local_data):
    nssm = target / "nssm.exe"
    for name in reversed(services.SERVICE_NAMES):
        LOGGER.info("Stopping service: %s", name)
        status = services.run([nssm, "status", name]).stdout.strip()
        if status != "SERVICE_STOPPED":
            services.run(["sc.exe", "stop", name])
            services.wait_for_status(nssm, name, "SERVICE_STOPPED")
    for name in reversed(services.SERVICE_NAMES):
        LOGGER.info("Removing service: %s", name)
        services.run([nssm, "remove", name, "confirm"])
    services.ensure_absent()
    for path in (target, program_data, local_data):
        check_no_reparse(path)
        if path.exists():
            LOGGER.info("Removing folder: %s", path)
            shutil.rmtree(path)


def main():
    log = Path(tempfile.gettempdir()) / f"rtsp-bridge-uninstall-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    file = logging.FileHandler(log, encoding="utf-8")
    file.setLevel(logging.DEBUG)
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[console, file])
    LOGGER.info("Uninstall log: %s", log)
    try:
        LOGGER.info("STARTED: Checking installation")
        target, program_data, local_data = installation_paths()
        LOGGER.info("OK: Checking installation")
        print("\nThis will stop three services and delete:")
        for path in (target, program_data, local_data):
            print(f"  {path}")
        print("The supplied tools folder and Sentech SDK will not be removed.")
        if input("Type UNINSTALL to continue: ").strip() != "UNINSTALL":
            LOGGER.info("Uninstall cancelled. No changes were made.")
            return 0
        LOGGER.info("STARTED: Removing services and files")
        uninstall(target, program_data, local_data)
        LOGGER.info("OK: Removing services and files")
        LOGGER.info("Uninstall completed.")
        return 0
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        LOGGER.exception("FAILED: Uninstall")
        LOGGER.error("Uninstall incomplete: %s. See %s", exc, log)
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        if sys.stdin.isatty():
            input("Press Enter to close this window...")
