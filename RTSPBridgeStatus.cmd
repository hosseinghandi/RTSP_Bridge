@echo off
"%~dp0python\python.exe" -B "%~dp0camera_status.py" --status-dir "%ProgramData%\RTSP Bridge\status" %*
