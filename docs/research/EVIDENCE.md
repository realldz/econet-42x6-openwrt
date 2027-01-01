# Evidence

What is known about GPON on the vGP-42X6V1, how it is known, and what is not known.

| Label | Meaning |
|---|---|
| **VERIFIED-SILICON** | seen on a real vGP-42X6V1 |
| **SOURCE-VERIFIED** | read in, or executed from, source code or the vendor firmware; the comparison is exact, the conclusion for the hardware is not |
| **MODEL-TESTED** | the software did the right thing against simulated hardware |
| **HYPOTHESIS** | fits what was seen, not confirmed |
| **UNKNOWN** | nobody has looked, or nobody could |

**The GW040-NS is another board.** What it does on hardware is never listed here as a result for the
vGP-42X6V1.

## GPON

| Claim | Label | Basis |
|---|---|---|
| Ethernet, Wi-Fi, persistence, probe of the EN7571 | VERIFIED-SILICON | [status.md](../status.md), with images of `main`, not with this one |
| An older xPON stack goes from O1 to O2 with fibre and receives nothing | VERIFIED-SILICON | [pon-port.md](../pon-port.md) sections 15 to 21 |
| Access to `0x1faf0408` and `0x1faf040c` hung the SoC | VERIFIED-SILICON | same, with an older driver and at an unknown moment. Both stock vGP (`b-phy.c`) and GW040-NS (`g-phy.c`) decode `0x021c`, `0x0408`, `0x040c`, and `0x05e0` (12 references each), so the hang is state-dependent. Preview 5 re-checks `PHY_READY` and `FW_READY` immediately before `0x0408` (`970-47`); no hardware WDT is enabled on vGP-42X6V1 |
| `0x1faf0408` can be used after PHY_READY on this board | UNKNOWN | `gpon-test register`. The GW040-NS does it and needs it for O5 |
| With an OLT that sends Extended_Burst_Length, an ONU without that register stays in O3 | HYPOTHESIS for this board | seen on a GW040-NS; ponsim `test_extended_bursts` has both ways |
| Research preview 1 boots from RAM and its PHY driver runs, without a fibre | VERIFIED-SILICON | a user's board with U-Boot 2026.01, `PHY wait` lines in [issue #3](https://github.com/realldz/econet-42x6-openwrt/issues/3); this version of the image has not been there yet |
| Without a fibre `PHYSTA1` (`0x1faf0130`) bits 20:18 go back and forth between 0 and 2; `PMA_INT` is `0x18`, `CTRL0` `0x70000000`, `SERDES_CTRL0` `0x00100381` | VERIFIED-SILICON | same log, 67 s |
| Bits 20:18 are one field, 6 is "ready"; bit 19 alone has no meaning | SOURCE-VERIFIED | vendor firmware and public vendor source; state 0 has no name anywhere |
| The change between 0 and 2 is the receiver looking for a signal | HYPOTHESIS | it does not follow the restarts of the driver |
| Bits 25:24 of `PHYSTA1`, bits 2 to 4 of `PMA_INT` | UNKNOWN | in no source; seen in different values with and without lock |
| A receiver that hangs in state 0 is restarted, and the log stays at one line a minute | MODEL-TESTED | ponsim `test_receiver_stuck`, `test_vgp_dark` (the recorded times as input), `test_sta1_high` |
| The board stayed in O2 because of `SSR3`, the late PHY reset, the PMA setup or the pads | HYPOTHESIS | the four differences from the vendor bring-up |
| PHY bring-up, VCO band search and lock handler write what the vendor firmware writes, in the same order, for 25 and 40 MHz | SOURCE-VERIFIED | vendor function in an emulator against this driver: [phy-order](logs/phy-order.txt) |
| PLOAM state machine agrees with the vendor handlers: 2478 cases, 48 differences, all explained | SOURCE-VERIFIED | [ploam-matrix](logs/ploam-matrix.txt) |
| Clock and reset: crystal strap, `SSR3` in GPON mode, no PHY reset after the setup | SOURCE-VERIFIED, MODEL-TESTED | same, and the model withholds the signal if one is wrong |
| 25 MHz crystal, NCPO `0x63886595`; `SSR3` goes from `0xe0002820` to `0xe0000820`; `FW_READY`, `CTRL0`, `SERDES0`, `TDCSET2` as in the tables | SILICON-VERIFIED | preview 2 on a board without a fibre |
| `0x1fb00860` reads `0xdeadbeef`: nothing there | SILICON-VERIFIED | same, and the GW040-NS |
| Alarm `0x0015` with the laser off and no light: three thresholds, no fault | SOURCE-VERIFIED | thresholds in the EN7571 driver |
| The transmitter cannot come on again while the system goes down | MODEL-TESTED | ponsim `test_shutdown`; it fails without 970-40 |
| The transmitter does not even pulse after that | MODEL-TESTED | `test_shutdown` counts the changes of the pin; needs 970-41 |
| It goes off in a panic and in an emergency restart | MODEL-TESTED | `test_panic`; a CPU that hangs with interrupts off is not covered |
| `TX_DISABLE` from power-on until the driver loads (about 34 s) | UNKNOWN | power meter from power-on, `gpon-test meter` |
| **M4, downstream**: the receiver locks and PLOAM messages arrive: `sta1=0x02180000`, ready, no loss, -23.87 dBm, 36 messages in 60 s, 204 in total, none dropped | **VERIFIED-SILICON** | preview 3 on **one** unit: Winbond 128 MiB, EN7571 revision 2, 25 MHz, listening only; [issue #3](https://github.com/realldz/econet-42x6-openwrt/issues/3#issuecomment-8217580370). The OLT is a ZTE. Two runs, similar results. Other revisions and long runs: UNKNOWN |
| That OLT sends Upstream_Overhead and Extended_Burst_Length, three of each every ten seconds | VERIFIED-SILICON | same: `types=0x100002` is a bit for each type, bits 1 and 20 |
| Quality of the reception, FEC | UNKNOWN | bit errors are only counted in O5; `rx_counters` of the PHY is new in preview 4 |
| O1 to O5, ranging, password, keys, OMCI channel | MODEL-TESTED | ponsim, QEMU `service` |
| O6 Popup, loss of signal, 100 and more fibre pulls, reconnect | MODEL-TESTED | ponsim `test_popup`, `test_fibre_pulls`, `test_flapping`, `test_chaos`; QEMU `service` |
| O7 and its persistence over restart, power cut and sysupgrade | MODEL-TESTED | ponsim `test_emergency_stop`; QEMU `stop`, `keep` |
| OMCI, GEM, T-CONT, VLAN, PPPoE with traffic | MODEL-TESTED | KUnit `omci`, QEMU `service` |
| Multicast, rate limits, filters, IP host | MODEL-TESTED | QEMU `tv`, `limit`, `host` |
| An operator's OLT accepts this ONU | UNKNOWN | step S10 |
| Burst timing, guard time, preamble on the line | UNKNOWN | no model covers it |
| Throughput, CPU load, HW NAT on this board | UNKNOWN | not measured; HW NAT is off |

## Laser safety

| Claim | Label | Basis |
|---|---|---|
| Nothing is sent by default, by the service or by the bare module | MODEL-TESTED | ponsim `test_listen_only`; QEMU `listen`, `ram` |
| Nothing is sent without a serial number or a calibration | MODEL-TESTED | ponsim `test_uncalibrated`; QEMU `nocal`, `noserial` |
| `TX_DISABLE` is asserted outside an activation, after removal and after faults | MODEL-TESTED | checked at the end of every ponsim test |
| EN7571 latches, I2C faults, dead ADC, rogue burst | MODEL-TESTED | ponsim `en7571.*`, QEMU `deadadc` |
| `TX_DISABLE` is GPIO 16, active high | SOURCE-VERIFIED | vendor firmware; confirmed by S6 only |
| Light level, extinction, eye safety | UNKNOWN | needs a power meter |

## Flash

| Claim | Label | Basis |
|---|---|---|
| The RAM image can read the whole chip, twice with the same result, and cannot write it; a page the ECC cannot repair shows up in the counter | MODEL-TESTED | QEMU `backup` |
| A session from RAM writes nothing on a unit without UBI in `data` | MODEL-TESTED | QEMU `ram`; every page write is logged by the model |
| On a unit with OpenWrt's UBI in `data`, only UBI writes, only there | MODEL-TESTED | same; one block in the first run: it was already erased and got its erase counter |
| `bob`, boot loader and slot A stay as they are over sysupgrade and way back | MODEL-TESTED | QEMU `keep`, `wipe`, `update`, `rollback` |
| Preview 3 runs from flash, written with its sysupgrade image | VERIFIED-SILICON | reported by the owner of the unit above, [issue #3](https://github.com/realldz/econet-42x6-openwrt/issues/3#issuecomment-8218156587). Upgrade from there to preview 4: MODEL-TESTED, QEMU `update` |
| Random data and images for other boards are refused | MODEL-TESTED | same, `tools/test_platform_check_image.sh` |
| A power cut during the first boot leaves a system with LAN | MODEL-TESTED | QEMU `firstboot` |
| Without a UBI volume in `data` no setting survives a reboot, the system still starts | MODEL-TESTED; the same JFFS2 fault was seen on a GW040-NS | QEMU `noubi` |
| 64 of 1024 blocks could read back with a wrong bad-block state on 32-bit | SOURCE-VERIFIED | `963`; found with UBSAN |
| The place of the MAC address in the U-Boot environment differs between units (0x19F, 0x372, 0xD4) | SOURCE-VERIFIED | read from a flash copy of a second unit; the DTS knows 0x19F only |
| Behaviour with worn blocks and the vendor's block table on the real chip | UNKNOWN | |
| Which slot the boot loader takes after a failed boot | UNKNOWN | QEMU loads the kernel itself |

For the last two reasons the sysupgrade image is labelled experimental.

## Negative controls

A test that cannot fail proves nothing. These had to fail, and did:

| Fault | Noticed by |
|---|---|
| the driver sends without an opt-in | `xpon.test_listen_only` |
| `gpon_listen_only` is ignored | `xpon.test_listen_only` |
| a missing laser calibration is ignored, at both places that check it | `xpon.test_uncalibrated` |
| Disable_Serial_Number is ignored | `xpon.test_emergency_stop` |
| the stored emergency stop is ignored | `xpon.test_emergency_stop` |
| a Ranging_Time for another ONU is taken | `xpon.test_other_onu` |
| no PMA setup for this board (`en7523_pma_ncpo=0`) | QEMU `listen`: nothing is received |
| one page written to slot B | QEMU `ram`: list of written blocks. In the first run the write missed the slot and the control failed; see the log |
| three laser tests that did not opt in to sending | `en7571.test_link*` failed when listening became the default; they opt in now |
| `0x1faf0408` is touched before the receiver locks | `xpon.test_extended_bursts` |
| no panic notifier, or one that does not lock | `xpon.test_panic` |
| the lock is ignored when the pin is set | `xpon.test_shutdown` |
| `gpon-test` without its guard, or a guard that does not look at faults or at the time | `tools/test_gpon_service.py` |
| stale `dmesg` line in `gpon-test register`, cross-boot vs same-boot `register.try`, `SIGTERM` cleanup, `tx_enabled=1`, `insmod` failure | `tools/test_gpon_service.py` (10 new assertions) |

Three of these were missed at first. Removing one of the two calibration checks changes nothing, because
the other one still refuses; the fault now removes both. For Ranging_Time there was no test;
`xpon.test_other_onu` was written for it. Without the look at faults the guard still switched the laser
off, when the time was over; the test asks for the reason now.

## Limits of the models

* `tools/ponsim` and the QEMU model were written by people who also know the driver. A wrong idea
  about the hardware can be in both.
* The OLT in both is a small program, not a product.
* The vendor comparison covers register writes and messages. It does not cover time, analogue
  behaviour or registers that no function writes.
* The QEMU patches are not public, see [README.md](README.md#tests).

## Logs

| Log | What |
|---|---|
| [ponsim.txt](logs/ponsim.txt) | every ponsim test, one line each |
| [fault-injection.txt](logs/fault-injection.txt) | the faults put into the driver on purpose |
| [qemu.txt](logs/qemu.txt) | the QEMU scenarios on the image of this preview |
| [phy-order.txt](logs/phy-order.txt), [phy-init.txt](logs/phy-init.txt) | PHY against the vendor's |
| [ploam-matrix.txt](logs/ploam-matrix.txt), [spec-tests.txt](logs/spec-tests.txt) | PLOAM against the vendor's and G.984.3 |
| [checks.txt](logs/checks.txt) | repository checks, service, `sysupgrade` image check, IP host |

The vendor files that the comparison needs are not published, so those two rows cannot be repeated
without your own firmware dump.
