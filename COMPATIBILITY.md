# Compatibility

## Tested configuration

| Component | Configuration |
| --- | --- |
| TV | Philips 50PUS7303/60, internal set type `50PUS7303/RU` |
| Firmware | `TPM171E_R.107.001.143.000` |
| SoC | MediaTek MT5891 |
| Audio system | Samsung HT-J5530(F) over HDMI ARC |
| Script host | Windows with PowerShell 7 and ADB for the live hardware test. macOS instructions use the same script and ADB commands. A live run from macOS is pending. |

The script checks the TV's identity and firmware before entering the audio CLI. Its device checks do not identify the receiver or playback format. Verify both before applying the change.

## Observations on this setup

| Test | Result |
| --- | --- |
| Controlled Dolby Digital 5.1 test (`Center_only.ac3`) | Center-channel bleed into front left and right was audible with `0x100`, disappeared at `0x0`, and returned after rollback. |
| Rear-heavy Apple Music mix | The front speakers were noticeably quieter after application in a separate listening test. |
| Source and audio-format changes | The workaround stayed active through the transitions tried. The available record does not identify each transition. |
| Ordinary standby and wake | The workaround stayed active in the reported test. |
| Full TV reboot | `0x28A` returned to `0x100`. The workaround was reapplied successfully. |
| Updated PowerShell script, live ADB test | On 2026-11-28, Check, Rollback, Apply and final Check verified `0x0 → 0x100 → 0x0`. Both writes were independently read back, `outsel` was `0`, and mode `2` was confirmed for each invocation. The remote test checked the CLI and register behaviour. The listening results above come from the earlier experiment. |

## Unverified configurations

Other models and firmware builds, including other TPM171E variants, have no compatibility result here. The Philips 43PUS6412 report describes similar symptoms. It contains no test of this workaround. [Research notes](RESEARCH.md#similar-report-from-2022)
