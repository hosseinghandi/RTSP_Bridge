RTSP Bridge command-line installer

The installer is a work in progress. The three-service version was installed
and streamed from four cameras on the development PC. Do not distribute it
until reboot, service recovery, uninstall, longer stability, clean-PC
installation and component licensing have been verified. This version does not
support upgrades.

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

The installer creates RTSPBridgeMediaMTX, RTSPBridgeDiscovery and
RTSPBridgeManager services using the LocalService account. Each discovered
camera gets a separate bridge worker, FFmpeg process and serial-number RTSP
endpoint. It checks port 8554, starts the services and uses ffprobe to check
each discovered H.264 stream. A missing camera or ffprobe means the streams
cannot be verified; it does not mean streaming succeeded.

The services start independently so discovery or MediaMTX can restart without
Windows stopping the manager. The manager keeps existing workers when discovery
fails or its state becomes stale. Discovery state and its manager lock are under
%ProgramData%\RTSP Bridge\state, accessible to LocalService and administrators.
An existing discovery state folder blocks installation rather than being
overwritten. The previous RTSPBridgeCamera service also blocks installation;
remove an older version with its original uninstaller before installing.

Camera monitoring
-----------------
From CMD or PowerShell, use the installed launcher:

  pushd "C:\Program Files\RTSP Bridge"
  .\RTSPBridgeStatus.cmd --serial-cam
  .\RTSPBridgeStatus.cmd --performance
  .\RTSPBridgeStatus.cmd --open

For a custom installation folder, use that folder instead. Performance
asks for a serial or all, and optionally refreshes until Ctrl+C; stopping the
display does not stop camera streams. Open uses Chrome and the local MediaMTX
browser page; opening a page does not verify playback. Specify a different
base URL with --browser-base-url or --rtsp-base-url when needed.

The manager and camera workers write a separate monitoring summary under
%ProgramData%\RTSP Bridge\status. Authenticated Windows users can read it;
LocalService can write it. The protected discovery control state is unchanged.
The summary includes camera serials and performance, not credentials. It can
show stale or unavailable data; samples are approximately five seconds apart,
and lost-frame totals can reset on reconnect. An existing status folder blocks
installation rather than being overwritten.

Installation logs are under %LOCALAPPDATA%\RTSP Bridge\installer-logs.
Service logs are under %ProgramData%\RTSP Bridge\service-logs.
If installation fails, consult the log and inspect service status before
cleaning up any partial installation. Never delete an existing installation
or service without checking it first.

To uninstall, run RTSPBridgeUninstaller.exe as administrator. It verifies all
service paths, shows the folders to remove, and requires typing UNINSTALL.
It removes the services, installed app folder, ProgramData app data and current
user's local installer logs. It leaves the original tools folder and Sentech SDK
untouched. An uninstall log is retained in the current user's temporary folder.
If any service is missing or ownership cannot be verified, it stops without
deleting files; recovery may require manual inspection.

The supplied MediaMTX configuration is copied unchanged. Its authentication,
network exposure and any external file references remain the supplier's
responsibility. Only the files listed above are copied; private keys and other
files in the tools folder are not automatically copied. MediaMTX runs from a
writable directory under the service logs; relative configuration file paths
must be valid from that directory.

FFmpeg and other supplied components have their own licensing and source-code
distribution requirements. Verify those obligations before sharing the tools.
