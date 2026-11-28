# Research notes

The investigation followed the surround signal from playback to the TV's audio processor. A rear-only channel test was audible up front even though the Samsung system reported Dolby Digital 5.1. The aim was to find where the channels were being mixed and then test one variable at a time.

## Trace the audio path

The HDMI and USB captures showed decoder activity in the TV. One HDMI capture contains both `Dec0` and `Dec1` activity, and a USB capture contains `Dec1`. The recorded streams include examples with the same reported values for sample rate (48 kHz), `acmod` (7), LFE (1), and channel mask (`0x3f`). This identifies multichannel decoder input in those captures. It does not trace each channel from the decoder to ARC, and the decoder ID alone does not identify the mixer instance.

## ADSP image and ARM reconstruction

A local Philips update package labelled for the 65OLED903/12 declares the same product ID and software version as the tested build. Its manifest identifies an `adsp.bin.zip` payload and directs the updater to write its extracted image to the ADSP partition. A standard ZIP reader could not open that payload. The version match makes the package useful for locating the ADSP component. Byte-for-byte equivalence with the live 50PUS7303/60 image was not established.

The firmware investigation treated the audio DSP image and the host-side driver as separate sources. Driver diagnostics distinguish ADSP from DDSP and describe a separate ADSP load buffer with virtual address, physical address, and size. Those strings establish that the driver treats ADSP as a distinct image. They do not define its on-disk format or identify the boundaries of the executable sections.

The earlier investigation described two static-analysis steps: decoding the ADSP image into a form suitable for inspection, then reconstructing the ordering of an ARM code region before disassembly. The useful check for a proposed ordering is whether branch targets, literal references, and function boundaries become consistent across the region. Image offsets and loaded addresses need to be kept separate until the mapping is established. The materials available for this write-up do not establish the container layout, the decoding or reordering scheme, or the load-address mapping well enough to reproduce those steps.

## Amixer0, Amixer1, and the mixing routine

Host-driver strings name `Amixer0` and `Amixer1` as separate main mixer selections and expose separate diagnostics for their buffers and decoder side information. The driver also distinguishes its mixer selector from the output selector. The argument-free `outsel` used in the runtime test reports `0`, labelled `dmx` in its own usage output. That reading cannot identify either Amixer instance.

The earlier static analysis flagged a candidate mixing function at `0x16508` and focused on the `Amixer0` path. Treat the address as a reference within the earlier analysis. The recovered instruction listing and its image mapping were unavailable for this write-up, so the function's exact input channels, coefficients, and relationship to `Amixer1` could not be checked. The driver labels and the runtime experiment are separate evidence.

## APROC initialization and the bit-mask hypothesis

A three-word APROC read starting at `0x28A` returned `0x100 0x100 0x100` at baseline. After the write it returned `0x0 0x100 0x100`. That records the initial values observed at `0x28A–0x28C` and shows that the neighbouring words retained their readings during the intervention. A full TV reboot restored the observed baseline at `0x28A`. The captured readings leave open which initialization routine set these words and whether all three share one initialization path.

The initial, changed, and restored values were `0x100 → 0x0 → 0x100`. The rear-to-front bleed disappeared in the middle phase and returned in the final phase, while `outsel` reported `0` throughout. In the two observed register states, the only changed bit was bit 8. A missing or incorrect bit mask in one mixer path is a candidate explanation. Establishing it would require a verified link between a specific instruction, this APROC word, and the resulting audio routing. The bit's documented meaning, the responsible routine, and the precise mechanism remain unknown. [Sanitized A/B/A capture](evidence/aba.txt)

## Similar report from 2022

An independent owner reported surround content appearing in the front channels with a 2019 NVIDIA Shield TV connected to a Philips 43PUS6412, with ARC to an LG LHB655. They reported that a PS5 on the same TV gave correct surround. The report establishes a similar symptom on a different setup. It provides no APROC readback or patch test, so the cause and compatibility are unknown. [Original ShieldAndroidTV thread](https://www.reddit.com/r/ShieldAndroidTV/comments/v5kycj/)
