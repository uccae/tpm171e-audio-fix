# Research notes

The center-only AC-3 test signal was audible through the front left and right speakers as well as the center, even though the Samsung system reported Dolby Digital 5.1. The controlled A/B/A changed a single APROC value to isolate its effect. A separate Apple Music listening check used a rear-heavy mix.

## ADSP image and address convention

The verification used the Philips ADSP payload from a 65OLED903/12 update package declaring `TPM171E_R.107.001.143.000`, the same version string as the tested 50PUS7303/60. Byte-for-byte equivalence with the ADSP image loaded on the tested TV remains unverified.

After extraction, the `adspbin` container held six components. The `ms12b_aarm_full_ROM_EXEC.bin` component was 244,736 bytes. The host driver's `u4AudAprocLoadCode` showed that the loader restores the executable using one of two word orders for each 64-byte block. The regenerated listing was produced from the restored little-endian ARM image with a base of zero. All code offsets below refer to that restored ROM. Mixer names are analytical labels for paths in the stripped image.

Separately, HDMI and USB runtime captures showed decoder activity with a 48 kHz sample rate, `acmod = 7`, LFE present, and channel mask `0x3f`. Both `Dec0` and `Dec1` appeared in the HDMI captures, and `Dec1` appeared in a USB capture. Those observations establish multichannel decoder input. The decoder IDs alone do not identify the mixer instance.

## Register initialization and mixer gates

The read helper at `0x438C` and write helper at `0x43F4` use the same 32-bit register window with a four-byte stride. Beginning at `0x240DC`, three calls to the write helper initialize `0x28A`, `0x28B`, and `0x28C` to `0x100`. A live three-word read returned `0x100 0x100 0x100` at baseline and `0x0 0x100 0x100` after the workaround. A full reboot restored `0x100` at `0x28A`.

| Path and test offset | Gate leading toward the mix call | Result with the initialized value |
| --- | --- | --- |
| Amixer0 primary, `0x20644` | The full word at `0x28A` is nonzero. | `0x100` passes. |
| Amixer1, `0x2142C` | The low byte of `0x28B` is nonzero, and the low format nibble is `7`. | `0x100 & 0xFF` is zero, so the format check is skipped. |
| Third mixer, `0x229A8` | Bit 0 of `0x28C` is set, and the low format nibble is `7`. | `0x100 & 1` is zero, so the format check is skipped. |

Amixer0 also has a separate gate at `0x2066C` that reads `0x41` and requires a nonzero word and a low format nibble of `7`. Clearing `0x28A` bypasses the primary gate. The separate `0x41` path remains conditional on its own inputs.

The driver exposes separate main-mixer selections and diagnostics for Amixer0 and Amixer1. The argument-free `outsel` used in the A/B/A is a different selector. It reported `0`, labelled `dmx`, in every phase.

## Fixed-point mixing and in-place PCM writes

When the Amixer0 primary gate passes, it calls coefficient setup at `0x160A0` with arguments `0, 1`, then calls the mixer at `0x16508` with the same pointer for input and output. The mixer returns early when the context's input count is at most two or the sample count is zero.

The mixer reads planar PCM and computes two weighted sums for each sample position. It uses `SMULL` for signed 64-bit products, shifts and combines the product halves, then uses `QADD` for saturating 32-bit accumulation. The stores at `0x165D4` and `0x165D8` write `out[i]` and `out[N + i]`, where `N` is the number of samples per plane. With the equal input and output pointers at the Amixer0 call site, those stores overwrite the first two PCM planes.

The mixer can also write another plane. If the configured plane index `p` is different from the sentinel `0xFF`, the load/store pair at `0x1657C–0x16580` copies each sample from input plane `p` into plane `p + 1` through the input pointer. Which remaining planes retain their original samples therefore depends on the mode and context.

For coefficient selector `1`, the ROM table at `0x3BB38` contains two rows of five 32-bit words. The raw rows are `(11582, 16383, 0, 11582, 0)` and `(11582, 0, 16383, 0, 11582)`. The setup helper remaps the coefficients according to context fields and shifts them left by 16 before storage. The table shows the relative weights in this case. Physical speaker order and the coefficients active during the listening test were unmeasured.

## Six-plane handoff and RiscEnc

At `0x208D8–0x208E8`, the Amixer0 path passes the same PCM buffer to `0x12A24` with the count argument set to six and a size argument of four times the sample count. This supports a six-plane handoff after the mixing stage. A downstream stream can therefore retain its 5.1 channel count while containing duplicated signal. The complete route from that call to RiscEnc and HDMI ARC remains unresolved.

The host driver exposes two RiscEnc buffer descriptors. The HDMI trace also logs paired down-buffer read and write positions after encoder initialization.

| Descriptor | Fields visible in driver diagnostics | Position updates visible in driver symbols |
| --- | --- | --- |
| RiscEnc up | Base, block size, end, current position, channel count and side-information buffer | Host-side write position and APROC-side read position |
| RiscEnc down | Base, block size, end, current position and channel count | Host-side read position and APROC-side write position |

The descriptors and complementary positions support a bidirectional ring-buffer interpretation. Field offsets, wrap rules, sample layout and the mapping from `0x12A24` to a specific RiscEnc descriptor remain open.

## What the experiment establishes

The `Center_only.ac3` test changed `0x28A` from `0x100` to `0x0` and back with `outsel = 0` throughout. The audible center-channel bleed into front left and right disappeared and returned. The two measured register states differ only at bit 8. The A/B/A ties that bit to the symptom on the tested setup. [Sanitized A/B/A capture](evidence/aba.txt)

The restored code confirms the gate asymmetry, fixed-point mixing and PCM writes. A missing or incorrect mask in the primary gate would explain why the default `0x100` triggers that path while the other gates reject their defaults. The intended interpretation of bit 8 is undocumented, so a missing mask remains a hypothesis.

## Similar report from 2022

An independent owner reported surround content appearing in the front channels with a 2019 NVIDIA Shield TV connected to a Philips 43PUS6412, with ARC to an LG LHB655. They reported that a PS5 on the same TV gave correct surround. The report establishes a similar symptom on a different setup. It supplies no APROC readback or patch test, so the cause and compatibility are unknown. [Original ShieldAndroidTV thread](https://www.reddit.com/r/ShieldAndroidTV/comments/v5kycj/)
