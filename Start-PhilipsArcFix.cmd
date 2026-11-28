@echo off
setlocal
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0Philips-ArcDownmixFix.ps1" -Menu
set "patch_exit=%ERRORLEVEL%"
echo.
pause
exit /b %patch_exit%
