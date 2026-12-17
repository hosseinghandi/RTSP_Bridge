import hashlib
import os
from pathlib import Path
import subprocess
import sys
import urllib.request
import zipfile


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
BUILD = ROOT / ".build"
DOWNLOADS = BUILD / "downloads"
ASSETS = BUILD / "assets"
DOWNLOADS_INFO = {
    "python-3.12.10-embed-amd64.zip": (
        "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    ),
    "nssm-2.24-101.zip": (
        "https://nssm.cc/ci/nssm-2.24-101-g897c7ad.zip",
        "99f5045fffbffb745d67fe3a065a953c4a3d9c253b868892d9b685b0ee7d07b8",
    ),
}


def download_checked(name, url, expected_hash):
    destination = DOWNLOADS / name
    if not destination.exists():
        print(f"Downloading {name}...", flush=True)
        with urllib.request.urlopen(url, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != expected_hash:
            raise RuntimeError(f"Checksum mismatch: {name}")
        destination.write_bytes(data)
    with destination.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != expected_hash:
            raise RuntimeError(f"Checksum mismatch: {destination}")
    return destination


def main():
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("Building requires 64-bit Python 3.12.")
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in DOWNLOADS_INFO.items():
        download_checked(name, url, digest)

    subprocess.run(
        [
            sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
            "--dest", str(DOWNLOADS), "numpy==2.5.5", "pip==26.3.1",
        ],
        check=True,
    )
    with zipfile.ZipFile(DOWNLOADS / "nssm-2.24-101.zip") as archive:
        for member, output in (
            ("nssm-2.24-101-g897c7ad/win64/nssm.exe", "nssm.exe"),
            ("nssm-2.24-101-g897c7ad/README.txt", "nssm-README.txt"),
        ):
            (ASSETS / output).write_bytes(archive.read(member))

    data = [
        (DOWNLOADS / "python-3.12.10-embed-amd64.zip", "assets"),
        (DOWNLOADS / "numpy-2.5.5-cp312-cp312-win_amd64.whl", "assets"),
        (DOWNLOADS / "pip-26.3.1-py3-none-any.whl", "assets"),
        (ASSETS / "nssm.exe", "assets"),
        (ASSETS / "nssm-README.txt", "assets"),
    ]
    for name in ("bridge.py", "bridge_common.py", "camera.py", "ffmpeg_manager.py",
                 "performance.py", "messages.json"):
        data.append((PROJECT / name, "app"))
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile",
        "--console", "--uac-admin", "--name", "RTSPBridgeInstaller",
        "--distpath", str(ROOT / "dist"), "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
    ]
    for source, target in data:
        command.extend(("--add-data", f"{source}{os.pathsep}{target}"))
    command.append(str(ROOT / "install.py"))
    subprocess.run(command, cwd=PROJECT, check=True)
    print(f"Installer created: {ROOT / 'dist' / 'RTSPBridgeInstaller.exe'}")
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--console",
            "--uac-admin", "--name", "RTSPBridgeUninstaller",
            "--distpath", str(ROOT / "dist"), "--workpath", str(BUILD / "work"),
            "--specpath", str(BUILD), str(ROOT / "uninstall.py"),
        ],
        cwd=PROJECT, check=True,
    )
    print(f"Uninstaller created: {ROOT / 'dist' / 'RTSPBridgeUninstaller.exe'}")


if __name__ == "__main__":
    main()
