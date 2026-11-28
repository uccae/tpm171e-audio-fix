# The Bit That Ruined the Beat

The Samsung system reported Dolby Digital 5.1, yet a rear-channel test was audible from the front speakers too. On one Philips TV, changing the live APROC value at `0x28A` from `0x100` to `0x0` removed the audible rear-to-front bleed. Restoring `0x100` brought it back. In a follow-up with a rear-heavy Apple Music mix, the front speakers also became noticeably quieter after applying the change.

## Downloads for Windows

- **Patch** → [Download ZIP](https://github.com/uccae/tpm171e-audio-fix/archive/refs/heads/main.zip)
- **PowerShell 7.6.6** → [Download x64 installer (.msi)](https://github.com/PowerShell/PowerShell/releases/download/v7.6.6/PowerShell-7.6.6-win-x64.msi) · [Download ARM64 installer (.msi)](https://github.com/PowerShell/PowerShell/releases/download/v7.6.6/PowerShell-7.6.6-win-arm64.msi)
- **ADB (Android SDK Platform-Tools)** → [Download Windows ZIP](https://dl.google.com/android/repository/platform-tools-latest-windows.zip)

Extract both ZIP files. Keep `adb.exe` in its extracted Platform-Tools folder. Open PowerShell 7 (`pwsh`) to run the patch. You can skip the installer if you already have PowerShell 7.2 or later.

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

| Phase | Fresh `rr` at `0x28A` | Fresh `outsel` | Listening observation |
| --- | --- | --- | --- |
| A — baseline | `0x00000100` | `0` | Rear test signal was audible up front. |
| B — changed value | `0x00000000` | `0` | The audible rear-to-front bleed disappeared. |
| A — restored value | `0x00000100` | `0` | The bleed returned. |

The [sanitized excerpt](evidence/aba.txt) records the register, selector and CLI mode. The listening notes are qualitative observations from the experiment, with no channel-level measurements. The follow-up Apple Music test was a separate listening observation.

`outsel` continued to report `0` (labelled `dmx` in its usage output) throughout. The two tested register values differ by `0x100`, so bit 8 (counting from zero) is the single changed bit. One hypothesis is that `0x28A` contains flags and that this bit affects a downmix or channel-routing path. The bit's firmware-defined purpose and the processing stage it controls remain unknown. Other register values and bits were outside this experiment.

## What survived

- The workaround stayed active through the source changes and audio-format changes tried on the tested setup. The available monitor history shows repeated `0x0` readbacks. It does not identify each transition, so there is no per-source or per-format compatibility matrix.
- Ordinary standby and wake also preserved the change in the reported test.
- A full TV reboot restored `0x100`. The monitor recorded `0x100` after the reboot and `0x0` after reapplying the workaround. The register write is a runtime change.

## Check or apply

Start with an already authorized ADB session to your own TV. Confirm the model, firmware and receiver above, select HDMI ARC, and start the Dolby Digital 5.1 test material. Run one session at a time and close any other audio CLI monitors before starting. Keep the source and playback format steady during each run.

Run from the extracted patch folder in PowerShell 7. Replace `TV_SERIAL` with the matching identifier from `adb devices`. If `adb` is outside your `PATH`, run `adb.exe` from the extracted Platform-Tools folder to list devices. Pass its full path with `-AdbPath` when you run the script.

```powershell
adb devices
./Philips-ArcDownmixFix.ps1 -Serial 'TV_SERIAL'
./Philips-ArcDownmixFix.ps1 -Serial 'TV_SERIAL' -Action Apply
```

The default action checks the audio register without writing it. `Apply` writes `0x0` only when two `rr` and argument-free `outsel` sample pairs agree on `0x100` and selector `0`. The same checks after the write must agree on `0x0` and selector `0`. The script stops on unexpected values, ambiguous or missing replies, command errors, and failed verification. It attempts `b.scm 2` once entry has been attempted and requires a matching mode confirmation before reporting success.

Each pair uses a fresh logcat marker. One-word and three-word replies give the script a way to catch some delayed or duplicate output from the MediaTek CLI. The CLI provides no request IDs, so a marker and matching replies cannot prove that every line is tied to a particular command. Keep other CLI sessions closed during the run.

The script tolerates the known `/proc/sys/kernel/printk` permission warning only for `cli_shell` calls with an ADB exit code of zero. It still requires the expected log responses and rejects other stderr diagnostics. Logcat is read in memory.

The updated script completed a live Check → Rollback → Apply → Check cycle on the tested TV. The remote run verified the CLI and register values. Use the rear-channel test to verify the audible effect on your setup. [Live-test details](COMPATIBILITY.md#observations-on-this-setup)

## Roll back manually

With the TV reachable and the same ARC setup active, run the guarded rollback yourself. It takes the same fresh readings and writes `0x100` only from `0x0` with `outsel = 0`. If the register already reads `0x100` with `outsel = 0`, there is nothing to write.

```powershell
./Philips-ArcDownmixFix.ps1 -Serial 'TV_SERIAL' -Action Rollback
```

If the script reports an unconfirmed supervisor restore, reconnect to the same TV and run `adb -s TV_SERIAL shell cli_shell b.scm 2`. Verify `Set system cli mode : 2` in fresh `MTK_KL` output. If the script reports that a write was attempted, run the check before deciding whether to roll back. A full TV reboot also restored `0x100` in the recorded test.

For a direct CLI rollback, start a live `MTK_KL` view in a separate terminal and wait for it to attach. Use only the fresh lines produced by the commands below.

```text
adb -s TV_SERIAL logcat -T 1 -v threadtime -s MTK_KL
```

1. Run `adb -s TV_SERIAL shell cli_shell b.scm 0` and confirm mode `0`.
2. Run `adb -s TV_SERIAL shell cli_shell aud.aproc.rr 0x28a 3` and `adb -s TV_SERIAL shell cli_shell aud.uop.ms12.outsel`. Check the first eight-digit word on the `(0x028a)` row and the fresh `current u4Sel` line.
3. Only for register `0x00000000` and selector `0`, run `adb -s TV_SERIAL shell cli_shell aud.aproc.rw 0x28a 0x100`. For any missing or unexpected reading, skip the write.
4. If you wrote the value, repeat both queries and verify `0x00000100` with selector `0`.
5. On success or failure, run `adb -s TV_SERIAL shell cli_shell b.scm 2` and confirm mode `2` in the log.

On this firmware the argument-free `outsel` command prints usage followed by the current selector. The CLI's logged return value `(-1)` accompanies the query in the experiment. The current selector line is the reading used for verification.

## License

The original script and documentation are dedicated under [CC0 1.0 Universal](LICENSE) to the extent permitted by law. This applies to the original material in this repository. Third-party firmware, proprietary code, and trademarks remain subject to their respective rights.
