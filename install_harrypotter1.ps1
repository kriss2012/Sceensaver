# Harrypotter1 Video Screensaver Automatic Installer
# Run this script in PowerShell to configure the screensaver with a 2-minute timeout.

$scrPath = Join-Path -Path $PSScriptRoot -ChildPath "Harrypotter1Screensaver.scr"
$timeoutSeconds = 120

if (Test-Path $scrPath) {
    Write-Host "Configuring Windows Screensaver registry settings for Harrypotter1..."

    # 1. Enable screensaver
    Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name 'ScreenSaveActive' -Value '1' -Force

    # 2. Set screensaver path directly to our compiled file
    Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name 'SCRNSAVE.EXE' -Value $scrPath -Force

    # 3. Set the idle timeout (120 seconds = 2 minutes)
    Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name 'ScreenSaveTimeOut' -Value "$timeoutSeconds" -Force

    # 4. Turn off screen saver password requirement (optional, set to '1' if you want password lock)
    Set-ItemProperty -Path 'HKCU:\Control Panel\Desktop' -Name 'ScreenSaverIsSecure' -Value '0' -Force

    # Apply live Windows parameters via SystemParametersInfo
    Add-Type @"
using System;
using System.Runtime.InteropServices;
public class ScreenSaverApi {
    [DllImport("user32.dll", SetLastError = true)]
    public static extern bool SystemParametersInfo(uint uiAction, uint uiParam, IntPtr pvParam, uint fWinIni);
}
"@
    $SPI_SETSCREENSAVETIMEOUT = 0x000F
    $SPI_SETSCREENSAVEACTIVE = 0x0011
    $SPIF_UPDATE_AND_SEND = 0x03

    [void][ScreenSaverApi]::SystemParametersInfo($SPI_SETSCREENSAVEACTIVE, 1, [IntPtr]::Zero, $SPIF_UPDATE_AND_SEND)
    [void][ScreenSaverApi]::SystemParametersInfo($SPI_SETSCREENSAVETIMEOUT, [uint32]$timeoutSeconds, [IntPtr]::Zero, $SPIF_UPDATE_AND_SEND)
    rundll32.exe user32.dll,UpdatePerUserSystemParameters 1 True

    Write-Host ""
    Write-Host "SUCCESS! Harrypotter1 Video Screensaver has been configured and activated."
    Write-Host "Path: $scrPath"
    Write-Host "Idle Timeout: 2 minutes ($timeoutSeconds seconds)"
    Write-Host "Note: You can test the screensaver immediately by running: .\Harrypotter1Screensaver.scr /s"
} else {
    Write-Error "Error: Harrypotter1Screensaver.scr was not found in: $PSScriptRoot. Please run compilation first."
    exit 1
}
