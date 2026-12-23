# GPON O2 downstream investigation — evidence and safe scope

This is an offline comparison for [issue #3](https://github.com/realldz/econet-42x6-openwrt/issues/3). It adds no device-side instrumentation and makes **no** kernel or DTS changes. vGP-42X6V1 has been reported at O1->O2 with downstream unresolved; O3-O5 are not established on physical vGP hardware. GW040-NS O5/OMCI/PPPoE was reported on its own hardware and OLT. Neither board's outcome proves the other board's behavior.

## Three strictly separated baselines

Official releases, clean upstream rebuilds, and local experimental builds are never mixed:

| Baseline | Source / Tag | Initramfs SHA-256 | Modules / GPON Stack | `gdm2` / `pcs@1fa60000` (DTB) | `xpon_stop_before_ploam` | QEMU-SIM Result (`NOT silicon`) |
| --- | --- | --- | --- | --- | --- | --- |
| Official `v0.1.2-m2` (2026-10-20) | `481f46d` | `5f567fcd840384dfc1ed00bbf8e8fb250f0a06894bd751c5cf0439f877009336` | 57 kmods; no `xpon` class | `2500base-x` + `pcs-handle` / `okay` | N/A | Boots to `eth0`/`eth1`/`lan1..4`; `xpon_class=false` |
| Clean upstream rebuild | `aab0cc2` (OpenWrt `9b95be9`) | `7995f3d96296d91b340f10044309aa81c8d7bffa1f4a7eb897d575301548d40a` | 57 kmods (`57/57` byte-identical to `v0.1.2-m2`) | Identical (`426/426` DTB props) | N/A | Boots to shell; `eth0`/`eth1`/`lan1..4`; `xpon_class=false` |
| Local Dec 19 experimental | `aab0cc2` + uncommitted local edits | `f5250f128dd69b955f94d360bc1dc83cd054f2dc8be3f70a83b608c077e13a05` | 64 kmods (+7 PON/OMCI kmods + `omci-agent`) | `internal`, no `pcs-handle` / `disabled`; adds `airoha,chip-scu` | **Flipped to `false` locally** *(disclosure below)* | Guard-on (`=1`): stays `O1`, `omci_acks=0`. Guard-off (`=0`): dark fiber `O2`, light-on `O2->O5` + `8/8` OMCI *(QEMU-SIM only)* |

Official `v0.1.2-m2` sysupgrade SHA-256: `498f0f27b0a1335f12f262dc9cb3c73f8af4e23f69baedc2bce73a745295d6f3`.
Clean upstream `aab0cc2` sysupgrade rebuild SHA-256: `1ae5b934279173c74a8878c47909ccfed14241c171b9593451c212815beef585` (manifest `8bdf3860265bd959f3d53f450ffb6370e2162658fd83017a1815300bb9c7360c`).
Between clean `aab0cc2` and official `v0.1.2-m2`, `1069/1073` rootfs files are identical; the 4 differing files are packaging metadata (`etc/apk/keys/public-key.pem`, `lib/apk/db/installed`, `lib/apk/db/scripts.tar.gz`, `usr/share/ucode/luci/version.uc`).

**Provenance disclosure (`950-05`):** An earlier comment stated all existing guards were unchanged in the local Dec 19 tree. On inspection, the local uncommitted copy of `950-05` had changed `xpon_stop_before_ploam` from `true` to `false`. The exact historical build-time diff of `f5250f12...` was not retained, so it is treated strictly as an experimental reference, not an official or reproducible release. This PR keeps `xpon_stop_before_ploam = true`.

## Evidence and hypotheses

| Area | Source | Evidence and boundary | Risk |
| --- | --- | --- | --- |
| Reset, SCU `SSR3`, and `GDM2` PCS | Upstream `950-01`, `930-47` (`pcs-en7523.c`), `en7523-vgp42x6v1-pon.dtsi` | **SOURCE-VERIFIED:** `origin/main` `950-01` pulses `RST_CTRL2 = 0x1` (`XPON_PHY_RST`) inside `gpon_prepare_hardware()` (after `phy-airoha-xpon` starts) and sets `SSR3[14:13] = 0x2 (PON_SGMII)`. `en7523-vgp42x6v1-pon.dtsi` also attaches `pcs-handle = <&pon_pcs>` (`2500base-x`). By contrast, `GW040-NS` sets `SSR3[14:13] = 0x0 (PON_GPON)` and uses `gdm2 phy-mode = "internal"` with no `pcs-handle`. Whether this is the sole cause of vGP staying in O2 on silicon is a **hypothesis only**. | High. Wrong writes can stall the SoC or alter the optical path. No driver patch is included in this PR. |
| Extended preamble `0x0408` | vGP guard `950-02` and `docs/pon-port.md` section 18; GW040-NS `950-22` | vGP reports a bus stall on access. GW040-NS uses a default-off runtime gate. Retain `950-02` unconditionally on vGP; do not read or write `0x0408`. | High. |
| FEC status `0x021c`/`0x040c` | vGP guard `950-03` | `0x040c` sits in the same `0x040x` block as `0x0408`; reading it returns `-EOPNOTSUPP` via `.no_fec_status_reg = true`. Retain `950-03` unconditionally. | High. |
| PHY ready / LOS | vGP `950-08`, `docs/pon-port.md` section 19 | vGP reports PHY ready with fibre and O2 after guarding the LOS path (`!airoha_xpon_phy_ready(priv)`). Ready is not proof that the MAC receives valid downstream frames. | Board-observed status; no new reads are added. |
| Stop-before-PLOAM default | vGP `950-05` | Clean upstream defaults `xpon_stop_before_ploam = true`. Confirmed in QEMU-SIM: `=1` logs `STOPPING before ploam_start` and stays at O1 (`omci_acks=0`). | Safe default retained. |
| GTC receive counter `0x1fb64308` | vGP `docs/roadmap.md` M4 and `docs/pon-port.md` section 19 | Proposed discriminator only. Its address and safe access have not been verified on vGP silicon; do not read it in this PR. | Unknown. |
| GPON MAC IRQ and PLOAM | vGP `docs/pon-port.md` section 19 | Quiet MAC IRQs and zero OMCI counters are observations, not proof of an IRQ routing fault alone. | No IRQ mask, PLOAM, or state-machine changes are proposed here. |

## Maintainer-led hardware confirmation needed from `realldz`

1. Record the board revision, source commit, running firmware hash, kernel build, and sanitized `PDIDR` stepping. Keep serial numbers, MACs, passwords, calibration, and raw partition data private.
2. With `950-02`, `950-03`, `950-05` (`=1` initially), and `950-08` untouched, capture sanitized `950-01` values for `RST_CTRL1 (0x834)`, `RST_CTRL2 (0x830)`, `SSR3 (0x094)`, and `WAN_CONF (0x070)` in O2 (fibre absent vs present).
3. Test the proposed `950-01` / `GDM2` driver series (submitted separately from this PR) incrementally against `vGP-42X6V1` hardware while keeping all four guards enabled.
4. Before any `0x1fb64308` read, confirm register mapping, clock/reset state, and recovery plan.
5. Do not treat QEMU-SIM O5 or GW040-NS O5 as silicon validation for `vGP-42X6V1`.

## Regression scope

`python3 tools/test_gpon_evidence.py` checks all four bring-up guards (`950-02`, `950-03`, `950-05`, `950-08`) plus seven negative controls that remove or weaken each property. It is an offline source check; it does not compile the kernel, access hardware, or prove register safety. Driver patches live in a separate, independently reviewable series.
