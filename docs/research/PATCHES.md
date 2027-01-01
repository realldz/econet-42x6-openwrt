# Patch inventory

Kernel patches that `--with-pon` applies on Linux 6.18.54, after the default series of this
repository. The numbers give the order, and the series applies **only as a whole**: the groups touch
the same files. The sources they patch are in [`openwrt/pon/files`](../../openwrt/pon/files/README.md),
unchanged from their origin.

**Scope.** Every kernel patch concerns the EN7523 as such, or all boards. None tests for this board:
what is specific to the vGP-42X6V1 is data, in the device tree and in the configuration:

| Board-specific | Where |
|---|---|
| `airoha,pma-ncpo`: program the PMA oscillators (the GW040-NS must not) | `en7523-vgp42x6v1-pon.dtsi` |
| no PCS on GDM2, `phy-mode = "internal"` | same |
| GPIO 16 `TX_DISABLE`, EN7571 on I2C, PON interrupts | same |
| serial number and laser calibration from the `bob` partition (offsets only, no values) | `en7523-vgp42x6v1.dts` |
| packages and kernel symbols | `openwrt/pon/buildroot-patches`, `scripts/packages.append` |
| image check and slot B in sysupgrade | `openwrt/overlay/.../lib/upgrade/platform.sh` |

**Licence.** The patches change files under GPL-2.0-only or GPL-2.0-or-later and carry the licence of
the file. New files have an SPDX line. AlphaWRT is
[idiazraz/gn630v-alphawrt](https://github.com/idiazraz/gn630v-alphawrt), GPL-2.0; the author of each
patch used is named in the patch here.

**Provenance gap (six `950-*` patches + `970-47` without `Signed-off-by:`):** `950-01`, `950-04`,
`950-05`, `950-40`, `950-45` (ported from Cristian Papa, `Sirherobrine23/airoha_kernel` `cb9d93420`),
`950-90`, and `970-47` carry explicit `Origin:`, `License:`, and `Provenance-Note:` headers instead
of a fabricated `Signed-off-by:`. Author sign-off must be added directly by each author before
upstream submission.

**Earlier versions of some of these patches** are in the `gw040ns-openwrt` repository under made-up
author names, some of them with a `Signed-off-by` that names the OpenWrt mailing list. OpenWrt never
saw or signed them. The headers here name the real author and the AlphaWRT patches they come from.

**Left out:** `950-43`, `950-47`, `950-52` and `950-53` of the GW040-NS series (Wi-Fi offload with WED
and NPU). This board does not use them. `950-46` and `950-90` therefore have other context lines.

The last column uses the words of [EVIDENCE.md](EVIDENCE.md). "Ran on silicon" refers to the run of
2026-10 on a real vGP-42X6V1 that stayed in O2.

## Kernel patches

### PHY, clock and reset

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `930-59` | Kconfig and Makefile entries of the PHY driver | this repository, `main` | part of that run |
| `950-01` | net: airoha: en7523: release GPON MAC reset in GPON mode (not SGMII) | this repository, `main`, changed | an earlier revision ran on silicon (O1 to O2) |
| `950-02` | do not touch the register behind the extended preamble (`0x1faf0408`) | this repository, `main` | ran on silicon (O1 to O2) |
| `950-03` | do not read the FEC status register (`0x1faf040c`) | this repository, `main` | ran on silicon (O1 to O2) |
| `950-08` | do not read the transceiver status for LOS | this repository, `main` | ran on silicon (O1 to O2) |
| `950-09` | phy: airoha-xpon: complete EN7523 SCU, GPON PMA/NCPO, and K-band init | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-20` | phy/net: airoha: silence M13/M7 dmesg flood and log PHY wait diagnostics | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-21` | phy/net: airoha: match stock GW040-NS EN7523 PMA init and fix SYNCING recovery | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-22` | phy: airoha-xpon: hardened runtime-gated EN7523 GPON ext-preamble (0x0408) | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-23` | phy: airoha-xpon: diagnostic EN7523 SCU CTRL0/CTRL1 readback logging | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-25` | phy: airoha-xpon: handle EN7523 unimplemented 0x1fb00860 sentinel (0xdeadbeef) and enforce IOMUX_CTRL_3 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-32` | net: airoha: xpon: initialize GPON S1 sleep window on EN7523 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-01` | phy: airoha: xpon: EN7523: program the PMA oscillators where a board needs it | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-02` | phy: airoha: xpon: EN7523: start and read the downstream counters | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-03` | phy: airoha: xpon: EN7523: use the PHY interrupt | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-27` | phy: airoha: xpon: leave 0x021c alone on EN7523 in the status dump too | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-39` | phy: airoha: xpon: restart a receiver that hangs in state 0 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-40` | phy: airoha: xpon: keep the transmitter off when the system goes down | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-41` | phy: airoha: xpon: lock the transmitter and its pin in one step; off in a panic and an emergency restart | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-43` | phy: airoha: xpon: count how often the receiver came and went; downstream counters on request | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-46` | phy: airoha: xpon: touch 0x0408 only while the receiver is locked | Trương Phạm Gia Nguyên | MODEL-TESTED; the register itself: seen working on a GW040-NS only |
| `970-47` | phy: airoha: xpon: re-check PHY_READY/FW_READY immediately before 0x0408 and correct 0x021c/0x040c/0x05e0 comments | independent audit (no fabricated `Signed-off-by:`) | MODEL-TESTED (Preview 5) |
| `970-48` | net: optical: en7571: program the chip again when it lost its settings | Trương Phạm Gia Nguyên | MODEL-TESTED; not known to happen on a board |

### Optical frontend

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `930-53` | Kconfig hook for `drivers/net/optical` | this repository, `main` | part of that run |
| `930-54` | Makefile hook for `drivers/net/optical` | this repository, `main` | part of that run |
| `950-15` | net: optical: airoha: EN7571 TX safety gate, checked I2C, rogue limit, shutdown, alarm lock | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-16` | net: optical: airoha: survive I2C errors | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-17` | net: optical: airoha: en7571: report the safety latches | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-18` | net: optical: airoha: en7571: optional software loop in O5 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-29` | net: optical: en7571: do not trust a failed transfer | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-32` | net: optical: en7571: do not believe an impossible temperature | Trương Phạm Gia Nguyên | MODEL-TESTED |

### GPON MAC and PLOAM

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `930-57` | Kconfig entry of the MAC driver | this repository, `main` | part of that run |
| `930-58` | Makefile entry of the MAC driver | this repository, `main` | part of that run |
| `950-05` | `xpon_stop_before_ploam` (default changed to off here; replaced by `gpon_listen_only` in 970-30) | this repository, `main`, changed | an earlier revision ran on silicon (O1 to O2) |
| `950-06` | do not cancel the restart work from itself | this repository, `main` | ran on silicon (O1 to O2) |
| `950-07` | breadcrumbs around disabling GPON | this repository, `main` | ran on silicon (O1 to O2) |
| `950-10` | net: airoha: en7523: add GPON_DBG_RX_GTC_CNT diag and IRQ poll fallback | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-13` | net: xpon: R2 O3/O4/O5 PLOAM timing, bit-delay clear, recovery watchdog, and OMCC encryption | Trương Phạm Gia Nguyên, after AlphaWRT 0016, 0017, 0021, 0024 | MODEL-TESTED |
| `950-16` | net: airoha: xPON centralized TX gate, shutdown, and optical alarm kill | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-18` | net: airoha: xPON R10 GPON laser-safety and FSM/HW consistency | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-19` | net: airoha: promote GPON SN event (phy_tx_bursts) + DDMI/O7/EqD/GEM/PLOAM fixes | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-24` | net: airoha-xpon: diagnostic O3 Assign_ONU-ID, Ranging_Time, and FIFO IRQ counters | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-26` | net: airoha: fix OMCI service table -ENOSPC (-28) and silence M7-m trace UART stalls | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-27` | airoha-xpon/omci: exempt active OMCC from encryption and add O5 PLOAM/OMCI deactivation diagnostics | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-28` | airoha-xpon/phy: restore encrypted non-zero OMCC, lock PLOAM TX FIFO, enable EN7523 BIP | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-45` | net: airoha: xpon: ploam: forget duplicates when entering O6 | Cristian Papa, [community kernel tree](https://github.com/Sirherobrine23/airoha_kernel) `cb9d93420` | MODEL-TESTED |
| `950-51` | net: airoha: xpon: start a session with an empty PLOAM FIFO | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-04` | net: airoha: gpon: go back to O1 when the light is lost before O5 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-05` | net: airoha: gpon: follow the link events of the PHY | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-06` | net: airoha: gpon: answer every Request_Password | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-08` | net: airoha: gpon: EN7523: stop the MPI around a MAC reset | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-09` | net: airoha: gpon: keep the burst overhead within 128 bytes | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-10` | net: airoha: gpon: add a switch for the vendor burst parameters | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-11` | net: airoha: xpon: drop the traces of the first bring-up | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-12` | net: airoha: gpon: check the address of Ranging_Time and Disable_SN | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-14` | net: airoha: gpon: do not shift a negative delay | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-15` | net: airoha: gpon: clear the ONU-ID in one place | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-26` | net: airoha: xpon: keep downstream PLOAM messages whole | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-31` | net: airoha: gpon: say less while waiting for the OLT | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-42` | net: airoha: gpon: show what the OLT asks of new ONUs | Trương Phạm Gia Nguyên | MODEL-TESTED |

### OMCI, GEM and T-CONT

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `930-55` | Kconfig hook for `net/xpon` | this repository, `main` | part of that run |
| `930-56` | Makefile hook for `net/xpon` | this repository, `main` | part of that run |
| `930-60` | `MODULE_LICENSE` for `net/xpon/oam` | this repository, `main` | builds |
| `950-04` | trace OMCI hardware operations | this repository, `main`, changed | an earlier revision ran on silicon (O1 to O2) |
| `950-17` | net: xpon: omci: disable default fake success for unsupported MEs | Trương Phạm Gia Nguyên, after AlphaWRT 0011, 0012 | MODEL-TESTED |
| `950-29` | airoha-eth/omci: GPON data plane ethtool counters, EN7523 QDMA1 HW GRO default-off, Class 171/84 fixes, remove fake Nokia HGU seed | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-30` | net/xpon/omci: prevent shared VEIP Class 171 rules from leaking VLANs across GEM ports | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `950-50` | net: xpon: omci: give a new device the lowest free number | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-19` | net: xpon: omci: count MIB changes as G.988 says | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-20` | net: xpon: omci: describe entities by attribute and answer per attribute | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-21` | net: xpon: omci: start with the values of the standard | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-22` | net: xpon: omci: report alarms, signal quality and performance counters | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-23` | net: xpon: omci: send untagged frames through the 802.1p mapper | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-24` | net: xpon: omci: test the agent with the messages of an OLT | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-28` | net: xpon: omci: do not transmit with a blank or random serial number | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-33` | net: xpon: omci: keep both parts of allowed preview groups | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-34` | net: xpon: omci: do not send on multicast GEM ports | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-35` | net: xpon: omci: open all GEM ports again after a reset of the MAC | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-36` | net: xpon: omci: change only the attributes that were named | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-37` | net: xpon: omci: carry out what the OLT asks for beyond the services | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-38` | net: xpon: omci: let an IP host take part | Trương Phạm Gia Nguyên | MODEL-TESTED |

### Recovery and safety

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `950-12` | net: xpon: fail-closed O7 optical gate and rapid Deactivate_ONU-ID holdoff | Trương Phạm Gia Nguyên, after AlphaWRT 0005 | MODEL-TESTED |
| `970-07` | net: airoha: gpon: let the emergency stop survive a reboot | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-13` | net: airoha: gpon: hold a Popup until the link is usable | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-25` | net: airoha: xpon: acknowledge the dying gasp interrupt of EN7523 | Trương Phạm Gia Nguyên | MODEL-TESTED |
| `970-30` | net: airoha: gpon: take the stored emergency stop when the module loads | Trương Phạm Gia Nguyên | MODEL-TESTED |

### Ethernet data path and PPE

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `950-11` | net: airoha: hooks to retire the channels of the xPON port | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-14` | net: airoha: R5 grow RX rings 0/4, EN7523 PPE offload mask, and OMCI ONU2-G space padding | Trương Phạm Gia Nguyên, after AlphaWRT 0002, 0004, 0006 | MODEL-TESTED (image) |
| `950-31` | airoha-eth/xpon: reject HW flowtable offload on xPON GDM2 (prevent nft deadlock) and quiet service install log | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-33` | net: airoha: eth: fix EN7523 WAN egress trTCM token bucket shift | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-34` | net: airoha: eth: expose EN7523 WAN QDMA congestion diagnostics | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-35` | net: airoha: eth: set EN7523 GPON WAN BQL min_limit and add TX diagnostics | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-36` | net: airoha: eth: batch per-subqueue BQL TX completions and shorten q->lock hold time | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-37` | net: airoha: eth: RCU-protected O(1) indexed GPON service lookup | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-38` | net: airoha: eth: move xPON hot-path dataplane counters to per-CPU u64_stats | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-39` | net: airoha: eth: sync only received packet length on QDMA RX | Trương Phạm Gia Nguyên, after AlphaWRT 0025 | MODEL-TESTED (image) |
| `950-40` | airoha-ppe: EN7523 host-programmed PPE offload with GPON GEM/T-CONT metadata (default off) | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-41` | net: airoha: ppe: en7523: move to another FOE table on every wipe | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-42` | net: airoha: ppe: en7523: bind to learned slots, requeue lost flows | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-44` | net: airoha: ppe: en7523: MTU limits that hold for both readings | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-46` | net: airoha: ppe: en7523: fixes from a review of the table ring | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-48` | net: airoha: ppe: look up flows under the RCU read lock | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `950-49` | net: airoha: xpon: locking between the GPON driver and the network core | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |
| `950-90` | net: airoha: ppe: EN7523: use the SRAM port with the engine on, give the registers back | Trương Phạm Gia Nguyên | BUILD-TESTED; off unless `en7523_hw_offload=1` |
| `970-44` | net: airoha: refill an RX ring that ran out of descriptors | Trương Phạm Gia Nguyên, after an upstream change by Vitaliy Sochnev | BUILD-TESTED here, tested in a model on the GW040-NS tree |
| `970-45` | net: airoha: ring the doorbell without a read, and for every ring | Trương Phạm Gia Nguyên | same |

### Flash

| Patch | What | Origin | State on vGP-42X6V1 |
|---|---|---|---|
| `963` | mtd: nand: bbt: clear the old status of entries that cross a word | Trương Phạm Gia Nguyên | SOURCE-VERIFIED |

## Other patches

| Patch | What | Origin | State |
|---|---|---|---|
| `openwrt/pon/buildroot-patches/0006`, `0007` | kernel symbols and kmod packages | this repository; `0007` changed: the MAC driver is not loaded by itself | MODEL-TESTED (image) |
| `openwrt/overlay/package/system/fstools/patches/900`, `901` | RAM overlay instead of a read-only root when the flash volume cannot be mounted; never erase to recover | Trương Phạm Gia Nguyên | MODEL-TESTED (image) |

These two fstools patches are in the default series, so they also change images without `--with-pon`.

## Sources that are not patches

| Path | Origin | Licence |
|---|---|---|
| `openwrt/pon/files` (66 files) | [Sirherobrine23/airoha_kernel](https://github.com/Sirherobrine23/airoha_kernel), branch `airoha_en7523_all`, commit `be17661b677f029f89ffe0e2d950c6400b64490e`; Matheus Sampaio Queiroga, Benjamin Larsson and others named in the files; compared byte for byte | GPL-2.0, SPDX in every C file |
| `openwrt/omci/packages/omci-agent`, `luci-app-omci` | [Sirherobrine23/openwrt](https://github.com/Sirherobrine23/openwrt) `1b46c9c8`, changed here | GPL-2.0-only |
| `openwrt/pon/base-files`, `omci-iphost`, `tools/ponsim`, `tools/twin`, `tools/test_*.py` | Trương Phạm Gia Nguyên | GPL-2.0-only |

No vendor code and no vendor binary is in this branch. The vendor firmware was run in an emulator to
learn which register gets which value; those values are written down in
[pon-port.md](../pon-port.md) section 22.
