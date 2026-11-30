# TPM171E Audio Fix for Home Assistant

Automatically checks APROC register `0x28A` after Home Assistant starts, the TV wakes or its ADB transport reconnects, and every 30 minutes by default while the TV is awake. Automatic **writing** starts off. Enable it after verifying the installation. The switch can be turned off at any time.

Supported TV: Philips **50PUS7303/60** (internal set type `50PUS7303/RU`), MT5891, firmware **`TPM171E_R.107.001.143.000`**. The reported sound fix was verified with the Samsung HT-J5530(F) over HDMI ARC. The integration checks the original firmware properties and `outsel` before writing. Choose it only for an ARC setup you have verified. ADB does not identify the receiver or the current Dolby stream. [Compatibility](COMPATIBILITY.md)

## Install with HACS

1. In HACS, open **⋮ → Custom repositories**. Add **`https://github.com/uccae/tpm171e-audio-fix`** as an **Integration**.
2. Download **TPM171E Audio Fix**, then restart Home Assistant.
3. Open **Settings → Devices & services → Add integration → TPM171E Audio Fix**. Keep the TV on and approve its ADB debugging prompt if one appears.

Minimum Home Assistant version: **2025.10**. The integration has no additional Python packages. It needs an Android Platform-Tools ADB server reachable from Home Assistant, typically on port **5037**. The TV must already allow network ADB (typically port **5555**). Keep the ADB server local to your trusted network; the server endpoint itself is not authenticated. [HACS custom repository guide](https://www.hacs.xyz/docs/faq/custom_repositories/)

## Choose the connection

- **Use Android Debug Bridge’s ADB server:** Select the existing Android Debug Bridge media player. If it uses its built-in direct ADB client, reconfigure it to use an ADB server first. The integration reuses the server and the existing TV transport. It does not disconnect it, replace its keys or ask it to reconnect. [Android Debug Bridge setup](https://www.home-assistant.io/integrations/androidtv/)
- **Use a separate ADB server:** If Android Debug Bridge does not manage this TV, enter the server address and the TV address, and select a TV power entity. This integration asks the server to attach the TV when no transport exists at setup or during an eligible check. It leaves offline and unauthorized transports to the server and TV to resolve.

The Android Debug Bridge action returns a single command response via the media player. It does not expose a transaction with a separate logcat stream, command stderr and exit status. This integration opens client sockets to the **same** server, pins every command in one transaction to a single ADB transport ID, and uses Android’s `shell,v2` protocol. Older servers or TV daemons that do not expose transport IDs and shell v2 fail before any write. [ADB server protocol](https://android.googlesource.com/platform/packages/modules/adb/+/refs/heads/main/docs/dev/services.md)

### Power and reconnection

A binary sensor with an explicit **on/off** television state is useful. A suitable media player can also be used. Android Debug Bridge maps both idle and standby to `idle`. If it provides your power state, the integration waits for `on` or playback activity (playing, paused or buffering) instead of treating `idle` as on. A separate power entity enables checks on wake even when there is no playback.

Home Assistant listens for server-side device changes and power transitions. It coalesces startup, wake and reconnect events, waits briefly for the audio path to settle, and limits intervals to **5–180 minutes**. If the ADB server stops responding, the integration makes up to three bounded attempts to resubscribe at increasing delays. A later power or interval event can start a new subscription after those attempts are exhausted. The integration does not poll the TV while the power state is off, sleeping or unknown. Keep the Windows/macOS tool and custom vendor CLI automations closed during Home Assistant operations.

## Use the controls

| Entity | What it does |
| --- | --- |
| Patch status | Active, factory value, another audio selector, unknown, unavailable or recovery required |
| APROC register 0x28A | Last value confirmed by both samples, cleared when the reading is no longer current |
| Automatic restoration | Enables automatic writes from `0x100` to `0x0` on eligible checks |
| Check interval | Minutes between periodic checks |
| Check | Reads without writing the register, or rechecks guest mode after a recovery error |
| Apply fix | Applies the guarded write and reads it back |
| Roll back | Disables and saves the auto-restore setting first, then attempts the guarded write back to `0x100` |
| Last successful fix | Timestamp of the last verified manual or automatic repair |
| Automatic restorations | Count of verified automatic writes |

The interval and auto-restore setting are also available under **Configure**. The timestamp and counter persist across restarts.

> **Warning:** Applying or rolling back changes an undocumented DSP register. Audio loss or a television hang is possible. If the TV stops responding, restart it and allow ADB to reconnect. An unconfirmed return to guest CLI mode blocks automatic checks and writes. With the TV awake, press **Check** manually to attempt recovery before enabling further writes.

A fresh marker separates each sample from buffered logcat output. Two samples request one and three words, each followed by an argument-free `outsel` query. Both register values and selectors must agree. Any ambiguity, unknown value, mismatched firmware, lost transport or unexpected stderr stops the write. Guest mode restoration is attempted and awaited even if the operation is cancelled. No root, firmware modification or other vendor diagnostics are used.

## Validation on hardware

Automatic writes should stay off until the Home Assistant installation has completed **Check → Roll back → Apply → Check** on the verified TV, with no other tool running. Then validate wake, standby, ADB-server restart, TV reboot, a register reset during ordinary playback, and a lost connection during a read. Check that rollback leaves automatic restoration off after reload, and that normal Android Debug Bridge controls continue to work. If using Android Debug Bridge as the power entity, verify that idle and standby handling matches your setup.

## Development tests

Run from the repository with Python 3.13. The simulated ADB server does not require a TV.

```sh
python -m pip install homeassistant==2025.10.4 "pycares<5" pytest pytest-asyncio
python -m pytest -q -o asyncio_default_fixture_loop_scope=function
```
