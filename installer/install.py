import argparse
import ctypes
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import winreg
import zipfile

import services


LOGGER = logging.getLogger("installer")
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent / ".build" / "payload"))
ASSETS = ROOT / "assets"
APP = ROOT / "app"
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from discovery_state import read_state


DEFAULT_TARGET = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "RTSP Bridge"
RUNTIME_ZIP = "python-3.12.10-embed-amd64.zip"
PIP_WHEEL = "pip-26.3.1-py3-none-any.whl"
NUMPY_WHEEL = "numpy-2.5.5-cp312-cp312-win_amd64.whl"
STAPIPY_WHEEL = "stapipy-1.2.3-cp312-cp312-win_amd64.whl"


def setup_logging():
    directory = Path(os.environ["LOCALAPPDATA"]) / "RTSP Bridge" / "installer-logs"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"install-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    file = logging.FileHandler(path, encoding="utf-8")
    file.setLevel(logging.DEBUG)
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[console, file])
    LOGGER.info("Installation log: %s", path)
    return path


def step(name, operation):
    LOGGER.info("STARTED: %s", name)
    try:
        result = operation()
    except Exception:
        LOGGER.exception("FAILED: %s", name)
        raise
    if result is False:
        LOGGER.warning("UNVERIFIED: %s", name)
    else:
        LOGGER.info("OK: %s", name)
    return result


def machine_sdk_environment():
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
    ) as key:
        values = {}
        for name in ("STAPI_BIN_PATH_V1_2", "GENICAM_GENTL64_PATH"):
            try:
                value, _ = winreg.QueryValueEx(key, name)
            except FileNotFoundError as exc:
                raise RuntimeError(f"Required Sentech SDK machine setting is missing: {name}") from exc
            value = os.path.expandvars(value)
            if not value:
                raise RuntimeError(f"Required Sentech SDK machine setting is empty: {name}")
            values[name] = value
        return values


def check_prerequisites(tools, target):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError("Run the installer as administrator.")
    if os.environ.get("PROCESSOR_ARCHITECTURE", "").upper() != "AMD64":
        raise RuntimeError("This installer requires 64-bit x86 Windows.")
    if target.exists():
        raise RuntimeError(f"Installation folder already exists; it will not be overwritten: {target}")
    if services.state_directory().exists():
        raise RuntimeError(
            f"Discovery state folder already exists; inspect it before installing: {services.state_directory()}"
        )
    if services.status_directory().exists():
        raise RuntimeError(
            f"Monitoring status folder already exists; inspect it before installing: {services.status_directory()}"
        )
    required = (
        tools / "ffmpeg" / "bin" / "ffmpeg.exe",
        tools / "ffmpeg" / "LICENSE",
        tools / "mediamtx" / "mediamtx.exe",
        tools / "mediamtx" / "mediamtx.yml",
        tools / "mediamtx" / "LICENSE",
        tools / "stapipy" / STAPIPY_WHEEL,
    )
    for path in required:
        if not path.is_file():
            raise FileNotFoundError(f"Required tool file is missing: {path}")
    for path in (ASSETS / RUNTIME_ZIP, ASSETS / PIP_WHEEL, ASSETS / NUMPY_WHEEL,
                 ASSETS / "nssm.exe", ASSETS / "nssm-README.txt"):
        if not path.is_file():
            raise FileNotFoundError(f"Installer component is missing: {path}")
    for filename in services.APP_FILES:
        if not (APP / filename).is_file():
            raise FileNotFoundError(f"Installer application file is missing: {filename}")
    with zipfile.ZipFile(tools / "stapipy" / STAPIPY_WHEEL) as archive:
        if "stapipy/__init__.py" not in archive.namelist():
            raise RuntimeError("The supplied stapipy wheel does not contain the expected package.")
    services.ensure_absent()
    with socket.socket() as connection:
        connection.settimeout(1)
        if connection.connect_ex(("127.0.0.1", 8554)) == 0:
            raise RuntimeError("RTSP port 8554 is already in use; stop its owner before installing.")
    ffmpeg_version = services.run([required[0], "-version"]).stdout
    if "ffmpeg version" not in ffmpeg_version.lower():
        raise RuntimeError("The supplied FFmpeg executable did not report its version.")
    mediamtx_version = services.run([required[2], "--version"]).stdout.strip()
    if mediamtx_version != "v1.22.1":
        raise RuntimeError(f"MediaMTX v1.22.1 is required; found {mediamtx_version!r}.")
    return machine_sdk_environment()


def copy_files(tools, target):
    target.mkdir(parents=True, exist_ok=False)
    for name in services.APP_FILES:
        shutil.copy2(APP / name, target / name)
    for name in ("nssm.exe", "nssm-README.txt"):
        shutil.copy2(ASSETS / name, target / name)
    for relative in (
        "ffmpeg/bin/ffmpeg.exe", "ffmpeg/LICENSE", "mediamtx/mediamtx.exe",
        "mediamtx/mediamtx.yml", "mediamtx/LICENSE",
    ):
        source = tools / Path(relative)
        destination = target / "tools" / Path(relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    ffprobe = tools / "ffmpeg" / "bin" / "ffprobe.exe"
    if ffprobe.is_file():
        shutil.copy2(ffprobe, target / "tools" / "ffmpeg" / "bin" / ffprobe.name)


def install_python(tools, target, sdk_environment):
    runtime = target / "python"
    runtime.mkdir()
    with zipfile.ZipFile(ASSETS / RUNTIME_ZIP) as archive:
        archive.extractall(runtime)
    pth = runtime / "python312._pth"
    lines = pth.read_text(encoding="utf-8").splitlines()
    lines = [line for line in lines if line.strip() not in ("#import site", "import site")]
    lines.extend(["..", "Lib\\site-packages", "import site"])
    pth.write_text("\n".join(lines) + "\n", encoding="utf-8")
    python = runtime / "python.exe"
    code = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')"
    services.run([
        python, "-B", "-c", code, ASSETS / PIP_WHEEL, "install", "--no-index",
        "--no-deps", "--no-warn-script-location", ASSETS / NUMPY_WHEEL,
        tools / "stapipy" / STAPIPY_WHEEL,
    ], timeout=180)
    environment = os.environ.copy()
    environment.update(sdk_environment)
    result = subprocess.run(
        [str(python), "-B", "-c",
         "import numpy, stapipy; stapipy.initialize(); print('Sentech SDK and Python dependencies loaded')"],
        capture_output=True, text=True, errors="replace", timeout=30, env=environment,
    )
    if result.returncode:
        raise RuntimeError(f"SDK compatibility check failed: {result.stderr.strip() or result.stdout.strip()}")
    LOGGER.info("%s", result.stdout.strip())
    for script in ("bridge.py", "discovery.py", "bridge_manager.py", "camera_status.py"):
        services.run([python, "-B", target / script, "--help"], timeout=30, env=environment)


def verify_stream(target):
    probe = target / "tools" / "ffmpeg" / "bin" / "ffprobe.exe"
    if not probe.is_file():
        LOGGER.warning("ffprobe was not supplied; camera streams are unverified.")
        return False
    deadline = time.monotonic() + 45
    verified = set()
    visible = set()
    while time.monotonic() < deadline:
        try:
            state = read_state(services.state_file(), 20)
            if not state["ok"]:
                raise ValueError(f"Discovery failed: {state['error']}")
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            LOGGER.debug("Discovery state not ready: %s", exc)
        else:
            visible = set(state["serials"])
            verified.intersection_update(visible)
            for serial in sorted(visible - verified):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                url = f"rtsp://127.0.0.1:8554/{serial}"
                try:
                    result = subprocess.run(
                        [str(probe), "-v", "error", "-rtsp_transport", "tcp", "-rw_timeout",
                         "5000000", "-analyzeduration", "1000000", "-probesize", "32768",
                         "-select_streams", "v:0", "-show_entries", "stream=codec_name", "-of",
                         "default=noprint_wrappers=1", url],
                        capture_output=True, text=True, errors="replace", timeout=min(8, remaining),
                    )
                except subprocess.TimeoutExpired:
                    LOGGER.debug("RTSP probe timed out for %s.", url)
                except OSError as exc:
                    LOGGER.warning("Could not run ffprobe; streams are unverified: %s", exc)
                    return False
                else:
                    if result.returncode == 0 and "codec_name=h264" in result.stdout.splitlines():
                        LOGGER.info("RTSP stream verified: %s", url)
                        verified.add(serial)
            if visible and verified == visible:
                return True
        time.sleep(1)
    if visible:
        LOGGER.warning("RTSP streams unverified for cameras: %s", sorted(visible - verified))
    else:
        LOGGER.warning("No camera stream was verified. Check discovery and manager service logs.")
    return False


def main():
    parser = argparse.ArgumentParser(description="Install the RTSP Bridge Windows services.")
    parser.add_argument("--tools", type=Path, help="Folder containing ffmpeg, mediamtx and stapipy.")
    parser.add_argument("--destination", type=Path, default=DEFAULT_TARGET)
    args = parser.parse_args()
    log = setup_logging()
    try:
        tools = args.tools
        if tools is None:
            value = input("Enter the full path to the tools folder: ").strip().strip('"')
            if not value:
                raise ValueError("A tools folder is required.")
            tools = Path(value)
        tools = tools.expanduser().resolve()
        target = args.destination.expanduser().resolve()
        sdk_environment = step("Checking prerequisites", lambda: check_prerequisites(tools, target))
        logs = (Path(os.environ["ProgramData"]) / "RTSP Bridge" / "service-logs"
                / f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}")
        step("Copying application and tools", lambda: copy_files(tools, target))
        step("Setting up Python and checking the SDK", lambda: install_python(tools, target, sdk_environment))
        step("Creating and starting Windows services", lambda: services.install(target, logs, sdk_environment))
        step("Checking camera streams", lambda: verify_stream(target))
        LOGGER.info("Installation completed. Service logs: %s", logs)
        return 0
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        LOGGER.error("Installation failed: %s. See %s", exc, log)
        LOGGER.error("Check the log and service status before cleaning up an incomplete installation.")
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        if sys.stdin.isatty():
            input("Press Enter to close this window...")
