# The Bit That Ruined the Beat

The Samsung system reported Dolby Digital 5.1, yet `Center_only.ac3` was audible through the front left and right speakers as well as the center. On one Philips TV, changing the live APROC value at `0x28A` from `0x100` to `0x0` removed that bleed. Restoring `0x100` brought it back. A separate listening check used a rear-heavy Apple Music mix.

## Home Assistant

The Home Assistant integration connects directly to the TV over ADB by default. For installation through HACS and server-mode alternatives, see [TPM171E Audio Fix for Home Assistant](HOME_ASSISTANT.md).

## Downloads

- [Download the patch ZIP](https://github.com/uccae/tpm171e-audio-fix/archive/refs/heads/main.zip)
- **Windows** · [ADB ZIP](https://dl.google.com/android/repository/platform-tools-latest-windows.zip)
- **macOS** · [ADB ZIP](https://dl.google.com/android/repository/platform-tools-latest-darwin.zip) · PowerShell 7.6.6 installers for [Apple silicon](https://github.com/PowerShell/PowerShell/releases/download/v7.6.6/powershell-7.6.6-osx-arm64.pkg) and [Intel](https://github.com/PowerShell/PowerShell/releases/download/v7.6.6/powershell-7.6.6-osx-x64.pkg)

## Quick start

Check the TV model and firmware against [Tested setup](#tested-setup), and select HDMI ARC.

### Windows

1. Extract the patch ZIP.
2. Double-click **Start-PhilipsArcFix.cmd**. It uses Windows PowerShell 5.1. If Windows marked the script as downloaded, the launcher asks once before unblocking that file. For a copy you trust, press **y** to continue. If ADB is missing, [download Platform-Tools for Windows](https://dl.google.com/android/repository/platform-tools-latest-windows.zip), extract it, and put the whole `platform-tools` folder next to the launcher. The launcher also checks for ADB on `PATH` and in `C:\platform-tools`.
3. Press **Enter** to check. If you need to change the TV's state, reopen the launcher, choose **2** to apply or **3** to roll back, then confirm with **y**.

The launcher uses the only authorized ADB device it finds. If several devices are connected, disconnect the others or use the commands below to choose the TV explicitly.

> **Warning.** Apply and Rollback write to an undocumented DSP register while the TV is running. Audio loss or a TV hang is possible. Other engineering commands triggered a watchdog restart during this investigation. If the TV stops responding, stop issuing commands, perform a full restart, and check the register again once the TV is reachable.

### macOS and direct PowerShell commands

On macOS, install PowerShell 7.2 or later. The direct commands also work with Windows PowerShell 5.1. Open PowerShell in the extracted patch folder. Select the line for the ADB executable you have, or set `$adb` to its full path.

- **macOS** · `$adb = './platform-tools/adb'`
- **Windows** · `$adb = './platform-tools/adb.exe'`

```powershell
& $adb devices
$tv = Read-Host 'Enter the TV identifier from the first column of the row marked device'
./Philips-ArcDownmixFix.ps1 -Serial $tv -AdbPath $adb -Action Check
```

If the TV is already configured to accept network ADB on port 5555, reconnect with `& $adb connect 'TV_IP:5555'` using the TV's address. If the row says `unauthorized`, accept the debugging prompt on the TV. Continue when it says `device`. [ADB connection guide](https://developer.android.com/tools/adb#Enabling)

### Apply the workaround

If Check reports `0x00000000` with `outsel = 0`, the workaround is already active. If it reports `0x00000100` with `outsel = 0`, use option **2** in the launcher or run the command below in the same PowerShell window. Close any other TV audio CLI sessions and keep the source and format steady during the run.

```powershell
./Philips-ArcDownmixFix.ps1 -Serial $tv -AdbPath $adb -Action Apply
```

A successful write reports `Verified 0x28A 0x00000100 -> 0x0 with outsel = 0. Supervisor mode 2 confirmed.` The patch stays active when you close the window. A full TV reboot reset it on the tested unit.

## Roll back manually

Choose **3** in the Windows launcher or run the command below in the same PowerShell window. It takes the same fresh readings and writes `0x100` only from `0x0` with `outsel = 0`. If the register already reads `0x100` with `outsel = 0`, there is nothing to write.

```powershell
./Philips-ArcDownmixFix.ps1 -Serial $tv -AdbPath $adb -Action Rollback
```

If the script reports an unconfirmed supervisor restore, reconnect to the same TV and run `& $adb -s $tv shell cli_shell b.scm 2`. Verify `Set system cli mode : 2` in fresh `MTK_KL` output. If the script reports that a write was attempted, run the check before deciding whether to roll back. A full TV reboot also restored `0x100` in the recorded test.

For a direct CLI rollback, start a live `MTK_KL` view in a separate terminal and wait for it to attach. Use only the fresh lines produced by the commands below.

```text
& $adb -s $tv logcat -T 1 -v threadtime -s MTK_KL
```

1. Run `& $adb -s $tv shell cli_shell b.scm 0` and confirm mode `0`.
2. Run `& $adb -s $tv shell cli_shell aud.aproc.rr 0x28a 3` and `& $adb -s $tv shell cli_shell aud.uop.ms12.outsel`. Check the first eight-digit word on the `(0x028a)` row and the fresh `current u4Sel` line.
3. Only for register `0x00000000` and selector `0`, run `& $adb -s $tv shell cli_shell aud.aproc.rw 0x28a 0x100`. For any missing or unexpected reading, skip the write.
4. If you wrote the value, repeat both queries and verify `0x00000100` with selector `0`.
5. On success or failure, run `& $adb -s $tv shell cli_shell b.scm 2` and confirm mode `2` in the log.

On this firmware the argument-free `outsel` command prints usage followed by the current selector. The CLI's logged return value `(-1)` accompanies the query in the experiment. The current selector line is the reading used for verification.

## Tested setup

| Component | Tested configuration |
| --- | --- |
| TV | Philips 50PUS7303/60 |
| Firmware | `TPM171E_R.107.001.143.000` |
| SoC | MediaTek MT5891 |
| Audio system | Samsung HT-J5530(F), connected over HDMI ARC |
| Playback at the Samsung | Dolby Digital 5.1 during the reported listening test |

The tested `/60` unit identifies itself internally as `50PUS7303/RU`. See the [compatibility record](COMPATIBILITY.md) for the scope of the observations and the [research notes](RESEARCH.md) for the ADSP and mixer investigation.

## What the A/B/A experiment showed

All three phases used `Center_only.ac3`. The local stimulus decodes as six-channel AC-3 at 48 kHz, with signal above the measurement floor only in the center channel.

| Phase | Fresh `rr` at `0x28A` | Fresh `outsel` | Listening observation |
| --- | --- | --- | --- |
| A — baseline | `0x00000100` | `0` | The center signal was also audible in front left and right. |
| B — changed value | `0x00000000` | `0` | The audible bleed into front left and right disappeared. |
| A — restored value | `0x00000100` | `0` | The bleed returned. |

The sanitized excerpt records the register, selector and CLI mode. Speaker observations are qualitative. The source-file check above measures the test input only. In a separate listening check with a rear-heavy Apple Music mix, the front speakers became noticeably quieter after applying the change. [A/B/A log excerpt](evidence/aba.txt)

`outsel` reported `0` (labelled `dmx`) throughout. The two tested register values differ only at bit 8. The restored ADSP code shows that the primary mixer gate tests all of `0x28A`, so `0x100` passes the gate and `0x0` bypasses it. A missing bit mask is one explanation for the difference between this gate and the other mixer paths. The intended meaning of bit 8 remains unknown. [Research notes](RESEARCH.md#register-initialization-and-mixer-gates)

## What survived

- The workaround stayed active through the source changes and audio-format changes tried on the tested setup. The available monitor history shows repeated `0x0` readbacks. It does not identify each transition, so there is no per-source or per-format compatibility matrix.
- Ordinary standby and wake also preserved the change in the reported test.
- A full TV reboot restored `0x100`. The monitor recorded `0x100` after the reboot and `0x0` after reapplying the workaround. The register write is a runtime change.

## How verification works

The default action checks the audio register without writing it. `Apply` writes `0x0` only when two `rr` and argument-free `outsel` sample pairs agree on `0x100` and selector `0`. The same checks after the write must agree on `0x0` and selector `0`. The script stops on unexpected values, ambiguous or missing replies, command errors, and failed verification. It attempts `b.scm 2` once entry has been attempted and requires a matching mode confirmation before reporting success.

Each pair uses a fresh logcat marker. One-word and three-word replies give the script a way to catch some delayed or duplicate output from the MediaTek CLI. The CLI provides no request IDs, so a marker and matching replies cannot prove that every line is tied to a particular command. Keep other CLI sessions closed during the run.

The script tolerates the known `/proc/sys/kernel/printk` permission warning only for `cli_shell` calls with an ADB exit code of zero. It still requires the expected log responses and rejects other stderr diagnostics. Logcat is read in memory.

The updated script completed a live Check → Rollback → Apply → Check cycle on the tested TV. The remote run verified the CLI and register values. Use a center-only channel test to verify the audible effect on your setup. [Live-test details](COMPATIBILITY.md#observations-on-this-setup)

## License

The original script and documentation are dedicated under [CC0 1.0 Universal](LICENSE) to the extent permitted by law. This applies to the original material in this repository. Third-party firmware, proprietary code, and trademarks remain subject to their respective rights.
