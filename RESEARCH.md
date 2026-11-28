# Research notes

The investigation followed the center-only AC-3 test signal from playback to the TV's audio processor. The Samsung system reported Dolby Digital 5.1, and the center signal was also audible from front left and right. This test isolated routing from the channel content of the input. A separate Apple Music check used a rear-heavy mix.

## Trace the audio path

The HDMI and USB captures showed decoder activity in the TV. One HDMI capture contains both `Dec0` and `Dec1` activity, and a USB capture contains `Dec1`. The recorded streams include examples with the same reported values for sample rate (48 kHz), `acmod` (7), LFE (1), and channel mask (`0x3f`). This identifies multichannel decoder input in those captures. It does not trace each channel from the decoder to ARC, and the decoder ID alone does not identify the mixer instance.

## ADSP image and ARM reconstruction

A local Philips update package labelled for the 65OLED903/12 declares the same product ID and software version as the tested build. Its manifest identifies an `adsp.bin.zip` payload and directs the updater to write its extracted image to the ADSP partition. A standard ZIP reader could not open that payload. The version match makes the package useful for locating the ADSP component. Byte-for-byte equivalence with the live 50PUS7303/60 image was not established.

The firmware investigation treated the audio DSP image and the host-side driver as separate sources. Driver diagnostics distinguish ADSP from DDSP and describe a separate ADSP load buffer with virtual address, physical address, and size. Those strings establish that the driver treats ADSP as a distinct image. They do not define its on-disk format or identify the boundaries of the executable sections.

The earlier investigation described two static-analysis steps: decoding the ADSP image into a form suitable for inspection, then reconstructing the ordering of an ARM code region before disassembly. The useful check for a proposed ordering is whether branch targets, literal references, and function boundaries become consistent across the region. Image offsets and loaded addresses need to be kept separate until the mapping is established. The materials available for this write-up do not establish the container layout, the decoding or reordering scheme, or the load-address mapping well enough to reproduce those steps.

## Amixer0, Amixer1, and the mixing routine

Host-driver strings name `Amixer0` and `Amixer1` as separate main mixer selections and expose separate diagnostics for their buffers and decoder side information. The driver also distinguishes its mixer selector from the output selector. The argument-free `outsel` used in the runtime test reports `0`, labelled `dmx` in its own usage output. That reading cannot identify either Amixer instance.

### What the earlier disassembly reported

The original investigation identified `0x16508` as a mixing routine. It reported different branch conditions for `Amixer0` and `Amixer1`, and identified `SMULL` and `QADD` on the mixing path. `SMULL` produces a signed 64-bit product from 32-bit operands. `QADD` performs a signed 32-bit addition with saturation. These operations are consistent with fixed-point weighting and mixing. To derive the coefficients, the full data flow would also have to show which operands were loaded and how the product was shifted before addition. [Arm instruction reference](https://developer.arm.com/cfs-file/__key/communityserver-blogs-components-weblogfiles/00-00-00-21-42/7563.ARM-white-paper-_2D00_-DSP-capabilities-of-Cortex_2D00_M4-and-Cortex_2D00_M7.pdf)

The reported interpretation was that the routine stored the mixed samples back into the PCM buffer in place, then passed all six channels downstream. If that interpretation holds, the stream can still carry six channels while sharing signal between them. Rechecking the claim requires matching the load and store addresses, tracing the downstream channel count and stride, and comparing the branch operands in each mixer path. The recovered listing and image mapping were unavailable during this review. The exact predicates, affected PCM lanes, and coefficients remain unverified.

### RiscEnc buffers

The host driver exposes two RiscEnc buffer descriptors. Its diagnostic strings identify a base address, block size, end field, current position and channel count for each direction. The up descriptor also has a separate pointer for side information. The driver exposes read- and write-position update functions in both directions, and the HDMI trace logs a paired down-buffer read/write position after encoder initialization.

| Descriptor | Fields visible in driver diagnostics | Pointer updates visible in driver symbols |
| --- | --- | --- |
| RiscEnc up | Base, block size, end, current position, channel count and side-information buffer | Write position on the host side, read position on the APROC side |
| RiscEnc down | Base, block size, end, current position and channel count | Read position on the host side, write position on the APROC side |

These fields support a bidirectional ring-buffer interpretation. The available evidence gives the logical fields and update directions. Field offsets, wrap rules, sample layout, and the connection from the candidate mixer's stores to a specific RiscEnc buffer still need a recovered listing or matched runtime trace.

## APROC initialization and the bit-mask hypothesis

The earlier static analysis identified `0x240DC` as the candidate initialization routine for `0x28A–0x28C`. A three-word APROC read starting at `0x28A` returned `0x100 0x100 0x100` at baseline and `0x0 0x100 0x100` after the write. A full TV reboot restored `0x100` at `0x28A`. The live readings establish the observed values. Verifying the candidate routine requires tracing its stores to the APROC addresses with the recovered image mapping.

The initial, changed, and restored values were `0x100 → 0x0 → 0x100`. The center signal's bleed into front left and right disappeared in the middle phase and returned in the final phase, while `outsel` reported `0` throughout. In the two observed register states, the only changed bit was bit 8. A missing or incorrect bit mask in one mixer path is a candidate explanation. Establishing it would require a verified link between a specific instruction, this APROC word, and the resulting audio routing. The bit's documented meaning, the responsible routine, and the precise mechanism remain unknown. [Sanitized A/B/A capture](evidence/aba.txt)

## Similar report from 2022

An independent owner reported surround content appearing in the front channels with a 2019 NVIDIA Shield TV connected to a Philips 43PUS6412, with ARC to an LG LHB655. They reported that a PS5 on the same TV gave correct surround. The report establishes a similar symptom on a different setup. It provides no APROC readback or patch test, so the cause and compatibility are unknown. [Original ShieldAndroidTV thread](https://www.reddit.com/r/ShieldAndroidTV/comments/v5kycj/)
