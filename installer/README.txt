RTSP Bridge command-line installer

The installer is a work in progress. Installation, service startup and RTSP
stream discovery have been tested on the development PC. Do not distribute it
until camera reconnection, clean-PC installation and component licensing have
been verified. This version does not yet support upgrades.
Uninstall has been tested on the development PC.

Building on 64-bit Windows with Python 3.12:

  .\.venv\Scripts\python.exe -m pip install -r .\installer\requirements-build.txt
  .\.venv\Scripts\python.exe .\installer\build.py

The build downloads the Python embeddable runtime, NSSM, pip and NumPy. Its
outputs are installer\dist\RTSPBridgeInstaller.exe and
installer\dist\RTSPBridgeUninstaller.exe. FFmpeg, MediaMTX and the Sentech
wheel are not included in the installer.

At installation time, supply a tools folder with these files:

  ffmpeg\bin\ffmpeg.exe
  ffmpeg\bin\ffprobe.exe            optional, used to verify streaming
  ffmpeg\LICENSE
  mediamtx\mediamtx.exe             version 1.22.1
  mediamtx\mediamtx.yml
  mediamtx\LICENSE
  stapipy\stapipy-1.2.3-cp312-cp312-win_amd64.whl

The compatible 64-bit Sentech SDK must already be installed machine-wide.
Run the installer as administrator and enter the tools folder when prompted.
The default destination is C:\Program Files\RTSP Bridge. Existing installation
folders and services are never overwritten.

The installer creates RTSPBridgeMediaMTX and RTSPBridgeCamera services using
the LocalService account. It checks port 8554, starts the services and tries to
verify the camera stream with ffprobe. A missing camera or ffprobe means the
stream cannot be verified; it does not mean streaming succeeded.

Installation logs are under %LOCALAPPDATA%\RTSP Bridge\installer-logs.
Service logs are under %ProgramData%\RTSP Bridge\service-logs.
If installation fails, consult the log and inspect service status before
cleaning up any partial installation. Never delete an existing installation
or service without checking it first.

To uninstall, run RTSPBridgeUninstaller.exe as administrator. It verifies both
service paths, shows the folders to remove, and requires typing UNINSTALL.
It removes the services, installed app folder, ProgramData app data and current
user's local installer logs. It leaves the original tools folder and Sentech SDK
untouched. An uninstall log is retained in the current user's temporary folder.
If either service is missing or ownership cannot be verified, it stops without
deleting files; recovery may require manual inspection.

The supplied MediaMTX configuration is copied unchanged. Its authentication,
network exposure and any external file references remain the supplier's
responsibility. Only the files listed above are copied; private keys and other
files in the tools folder are not automatically copied. MediaMTX runs from a
writable directory under the service logs; relative configuration file paths
must be valid from that directory.

FFmpeg and other supplied components have their own licensing and source-code
distribution requirements. Verify those obligations before sharing the tools.
