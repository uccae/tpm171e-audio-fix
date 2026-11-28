@echo off
setlocal DisableDelayedExpansion
set "PHILIPS_ARC_PATCH_SCRIPT=%~dp0Philips-ArcDownmixFix.ps1"

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -Command ^
    "$ErrorActionPreference = 'Stop';" ^
    "$script = $env:PHILIPS_ARC_PATCH_SCRIPT;" ^
    "if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw 'Extract the whole ZIP before starting the launcher.' };" ^
    "if (Get-Item -LiteralPath $script -Stream Zone.Identifier -ErrorAction SilentlyContinue) {" ^
    "    Write-Host 'Windows marked the PowerShell script as downloaded.';" ^
    "    if ((Read-Host 'If you trust this copy, unblock this one file? [y/N]') -ne 'y') { exit 1 };" ^
    "    Unblock-File -LiteralPath $script;" ^
    "};" ^
    "& $script -Menu"

set "patch_exit=%ERRORLEVEL%"
echo.
pause
exit /b %patch_exit%
