# GPON O2 downstream investigation — evidence and safe scope

This is an offline comparison for [issue #3](https://github.com/realldz/econet-42x6-openwrt/issues/3). It adds no device-side instrumentation. vGP-42X6V1 has been reported at O1→O2 with downstream unresolved; O3–O5 are not established on that board. GW040-NS O5/OMCI/PPPoE was reported on its own hardware and OLT. Neither board's outcome proves the other board's behavior.

## Evidence and hypotheses

| Area | Source | Evidence and boundary | Risk |
| --- | --- | --- | --- |
| Reset, SCU, clock and PHY | vGP `openwrt/pon/patches-6.18/950-01-*` and `docs/pon-port.md` sections 18–19 | Existing reset and PHY-ready observations are board evidence. GW040-NS `v1.2.0-gw040ns` patches `950-09` and `950-21` describe PMA, SCU, IOMUX, crystal and K-band changes. Register sequence, clock source and firmware prerequisites need comparison against the pinned kernel and each board's schematic. | High. Wrong writes can stall the SoC or alter the optical path. No initialization patch is proposed here. |
| Extended preamble `0x0408` | vGP guard `950-02` and `docs/pon-port.md` section 18; GW040-NS `v1.2.0-gw040ns` `950-22` | vGP reports a bus stall on access. GW040-NS includes a default-off runtime gate with prerequisites. The latter is a separate experiment, not evidence that vGP can access the register. | High. Retain the vGP guard and do not read or write this register. |
| PHY ready / LOS | vGP `950-08`, `docs/pon-port.md` section 19 | vGP reports PHY ready with fibre and O2 after guarding the LOS path. Ready is not proof that the MAC receives valid downstream frames. | Board-observed status; no new reads are added. |
| GTC receive counter `0x1fb64308` | vGP `docs/roadmap.md` M4 and `docs/pon-port.md` section 19 | The counter is a proposed discriminator. Its address and safe access have not been verified on vGP; a zero, inaccessible or wrapped value cannot by itself establish the cause. | Unknown. Do not read it as part of this PR. |
| GPON MAC IRQ and PLOAM | vGP `docs/pon-port.md` section 19 | Quiet reported MAC IRQs and zero OMCI counters are observations, not proof of an IRQ routing fault or an unarmed RX block. OLT state, optical input and driver configuration are additional variables. | No IRQ mask, PLOAM or state-machine changes are proposed. |

## Maintainer-led observation

1. Record the board and revision, source commit, running firmware version, kernel build and OLT/vendor profile. Keep serial numbers, MACs, passwords, calibration and raw partition data private.
2. With the existing safety configuration unchanged, record already exposed, sanitized boot and driver status from an authorized setup. Compare existing reports for fibre absent and present only if the maintainer's normal operating procedure permits it. Record timestamps and whether logs, carrier and console remain responsive.
3. Treat the following as hypotheses for a later test, not diagnoses: no downstream input or PHY lock; PHY ready but RX not receiving; RX receiving with interrupt or PLOAM handling missing. A quiet interrupt alone cannot distinguish them.
4. Before any counter access, establish its register mapping, access width, clock/reset state, read side effects and failure behavior from reliable board-specific evidence. Agree a recovery plan and test conditions with the maintainer. If safety is uncertain, do not perform the access.
5. Report only sanitized observations and the exact source revision. O3/O4/O5 or OMCI success requires evidence from this vGP device against the relevant OLT. Do not copy identity, calibration, flash layout or proprietary files from another board.

## Regression scope

`python3 tools/test_gpon_evidence.py` checks the existing extended-preamble and LOS guards, the opt-in stop-before-PLOAM default, and negative fixtures that remove each safety property. It is an offline source check; it does not compile the kernel, access hardware or prove register safety. The first PR changes documentation and tests only. A PHY/O2→O5 patch requires a separately reviewed change and board-specific evidence.
