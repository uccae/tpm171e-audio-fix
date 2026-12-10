# TPM171E Audio Fix for Home Assistant

Automatically checks APROC register `0x28A` after Home Assistant starts, the TV wakes or its ADB transport reconnects, and every 30 minutes by default while the TV is awake. Automatic **writing** starts off. Enable it after verifying the installation. The switch can be turned off at any time.

Supported TV: Philips **50PUS7303/60** (internal set type `50PUS7303/RU`), MT5891, firmware **`TPM171E_R.107.001.143.000`**. The reported sound fix was verified with the Samsung HT-J5530(F) over HDMI ARC. The integration checks the original firmware properties and `outsel` before writing. Choose it only for an ARC setup you have verified. ADB does not identify the receiver or the current Dolby stream. [Compatibility](COMPATIBILITY.md)

## Install with HACS

1. In HACS, open **⋮ → Custom repositories**. Add **`https://github.com/uccae/tpm171e-audio-fix`** as an **Integration**.
2. Download **TPM171E Audio Fix**, then restart Home Assistant.
3. Keep the TV on and enable its existing network ADB setting. In **Settings → Devices & services → Add integration → TPM171E Audio Fix**, choose **Connect directly to the TV** and enter its IP address and ADB port (default **5555**).
4. If the TV displays an RSA debugging prompt, select **Always allow from this computer** and confirm. Leave the setup open until the compatibility check finishes.

Minimum Home Assistant version is **2025.10**. Direct mode uses the Python runtime and the cryptography package shipped with Home Assistant. It uses classic network ADB with `shell,v2` and an RSA prompt. The newer Wireless Debugging pairing-code mode is a different protocol. Keep network ADB on a trusted LAN. [HACS custom repository guide](https://www.hacs.xyz/docs/faq/custom_repositories/)

## Choose the connection

- **Connect directly to the TV (recommended).** Home Assistant stores one RSA identity for this integration in the private file `.storage/tpm171e_audio_fix.adbkey` inside the HA configuration directory. The private key persists across reconnects, reloads and updates. Keep the file when moving your Home Assistant installation. If the TV revokes the key, turn it on and approve the same key on the next attempt.
- **Use Android Debug Bridge’s ADB server.** Select an existing Android Debug Bridge media player configured with an ADB server. Audio Fix reuses that server and transport. A separately selected TV power entity can improve standby detection. [Android Debug Bridge setup](https://www.home-assistant.io/integrations/androidtv/)
- **Use a separate ADB server.** Enter the server address and port (typically **5037**), the TV address and port, and a TV power entity. Audio Fix asks the server to attach the TV when there is no transport. Keep the server on a trusted network because its client endpoint has no authentication.

Existing configurations retain their connection mode, entities, settings and counters on update. To move one to direct mode, open that entry’s **⋮ → Reconfigure**, select **Connect directly to the TV** and enter the same TV’s IP address and port. The TV can require one confirmation for this installation’s direct-mode RSA identity.

The Android Debug Bridge service does not expose a transaction with a live logcat stream, separate stdout and stderr, and a command exit status. Direct mode uses multiplexed `shell,v2,raw` streams on one socket. Server mode pins each transaction to an ADB transport ID. A socket disconnect invalidates its direct transaction. Completion on a new socket always starts with fresh device and DSP checks. [ADB server protocol](https://android.googlesource.com/platform/packages/modules/adb/+/refs/heads/main/docs/dev/services.md)

### Power and reconnection

Direct mode polls Android’s power service using `dumpsys power`. It waits for both awake wakefulness and a display state of `ON` before entering the vendor CLI. If needed, use **Reconfigure** to set a separate TV power entity. Power is checked again before a DSP write. The **ADB connection** sensor distinguishes waiting, connecting, RSA authorization, connected, offline and protocol errors.

The integration checks after startup, wake and reconnection, and on the configured **5–180 minute** interval. Direct reconnect attempts are spaced out after failures. A pending CLI recovery after transport loss is attempted without a DSP write. If guest mode is confirmed, a separate check can restore the fix from fresh readings. If cleanup cannot be confirmed on a live connection, run **Check** manually.

In server mode, a binary sensor with an explicit **on/off** TV state is useful. If the Android Debug Bridge media player supplies the power state, Audio Fix treats its `idle` state as ambiguous because it also represents standby. Audio Fix listens for server-side transport events and retries the subscription with bounded backoff.

Other ADB clients can remain connected if the TV firmware accepts multiple sessions. Use a shared ADB server if the firmware allows one client at a time. Close competing vendor `cli_shell` sessions and Windows/macOS tools when Audio Fix is operating. MediaTek’s log has no request IDs, so concurrent vendor commands can make an otherwise valid-looking reply ambiguous.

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

> **Warning:** Applying or rolling back changes an undocumented DSP register. Audio loss or a television hang is possible. If the TV stops responding, restart it and allow ADB to reconnect. An unconfirmed return to guest CLI mode blocks DSP writes. When recovery is reported, keep the TV awake and use **Check** to verify guest mode if automatic recovery after a direct disconnect does not complete.

A fresh marker separates each sample from buffered logcat output. Two samples request one and three words, each followed by an argument-free `outsel` query. Both register values and selectors must agree. Any ambiguity, unknown value, mismatched firmware, lost transport or unexpected stderr stops the write. Guest mode restoration is attempted and awaited even if the operation is cancelled. No root, firmware modification or other vendor diagnostics are used.

## Validation on hardware

1. Keep automatic writes off during setup. Confirm RSA once with **Always allow**, then restart Home Assistant and reload the integration to check that approval persists. Revoke authorization on the TV and verify that the same identity can be approved again.
2. On the supported TV, run **Check → Roll back → Apply → Check** with other vendor CLI sessions closed. Use a center-only channel test to verify the audio effect.
3. Check standby, wake, a full reboot, temporary network loss and wake while there is no playback. Confirm that a register already at the target value is left alone. Check that rollback disables automatic restoration across a reload.
4. Test reading normal device properties from a second ADB client while Audio Fix runs. If using the server mode, test ADB server restart and the existing Android Debug Bridge controls.

The automated tests use simulated peers and exercise an interrupted write both before and after the TV-side change. They cannot establish Philips firmware behavior, real power reporting, multi-client support or audible output.

## Development tests

Run from the repository with Python 3.13 or a Python version supported by the Home Assistant release under test.

```sh
python -m pip install homeassistant==2025.10.4 "pycares<5" pytest pytest-asyncio
python -m pytest -q -o asyncio_default_fixture_loop_scope=function
```
