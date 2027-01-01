# vGP-42X6V1 GPON research preview

> **EXPERIMENTAL. TRANSMISSION IS NOT SILICON-VALIDATED.** No vGP-42X6V1 has reached O5 with this
> code, and nobody has measured the laser of this board under it. It is published for review and to prepare a hardware
> test, not for use.

| Question | Answer |
|---|---|
| What is it | The GPON stack for the vGP-42X6V1 (EN7523 + EN7571): drivers, OMCI, service, tests |
| Based on | `main` of [realldz/econet-42x6-openwrt](https://github.com/realldz/econet-42x6-openwrt) at `7f6aa01`, OpenWrt `9b95be917b`, Linux 6.18.54 |
| Best result on a real vGP-42X6V1 | receives the OLT: PHY ready, PLOAM messages, none lost (preview 3, one unit, laser off) |
| Best result in a model | O5, OMCI, PPPoE with traffic, recovery, for both crystals |
| Laser | off by default at three levels, see [Safety](#safety) |
| Evidence for every claim | [EVIDENCE.md](EVIDENCE.md) |
| Every patch, its origin and licence | [PATCHES.md](PATCHES.md) |
| First use on hardware | [gpon-silicon-test.md](../gpon-silicon-test.md), background in [gpon-bringup.md](../gpon-bringup.md) |
| Security fixes | [security-2026-12.md](../security-2026-12.md) |

Another EN7523 board, the VNPT GW040-NS, reaches O5 with an earlier version of the shared drivers.
That says the drivers can work on this SoC. It says **nothing** about this board: the PMA setup is
different, and the GW040-NS does not lock with the values this one is expected to need.

## What is new compared with PR 5 and PR 6

* **PHY.** The four differences from the vendor bring-up that may explain why the board stayed in O2
  are fixed: `SSR3` left in SGMII mode, the PHY reset after its configuration, the oscillator setup per
  board for 25 and 40 MHz crystals, and the PON pads. All four are hypotheses until step S4 passes.
* **PLOAM.** O1 to O7 compared with the vendor handlers over 2478 combinations of state, message and
  address; 48 differences, each explained. Popup, emergency stop, loss of signal and lost messages
  are tested.
* **OMCI.** MIB sync, attributes, alarms and performance counters after G.988; T-CONT, GEM, VLAN,
  multicast, rate limits and filters.
* **Safety.** Listening only is the default of the service and, new here, of the driver itself.
  The emergency stop survives a reboot, a power cut and a sysupgrade.
* **Sources included.** `--with-pon` now builds from this repository alone.
* **Fixes that came out of work on the GW040-NS.** A race between closing the PON port and stopping
  the packet processor, the access to its SRAM (`950-90`), and a bad block table that mixed up old and
  new status for 64 of 1024 blocks (`963`).

## New in preview 4

* **Extended bursts.** Mode `on` now does what Extended_Burst_Length asks for. Preview 3 ignored it;
  the OLT of the first tester sends it, and a GW040-NS in the same place never left O3.
* **Laser.** The lock at shutdown leaves no window for a pulse any more, and a panic or an emergency
  restart switches the transmitter off too.
* **Two Ethernet fixes.** Packets could stay in a transmit ring after a burst of the network stack that
  ended with a drop or in another ring, and a receive ring that ran empty stayed dead.
* **`gpon-report`** names message types, tells light, laser and carrier apart, shows what the OLT asks
  of new ONUs and how often the receiver lost it, and no longer says "no light" when there is light.
* **`gpon-test`**, one round of hardware tests in stages.
* **uhttpd and ten other packages** with their security fixes.

## New in preview 6

* **An optical chip that resets by itself is programmed again.** It was set up once, at the start. If it
  lost its settings later and went on answering, the receiver was deaf until the next boot, and the log
  said the APD voltage was fine. The driver now looks once a second. Simulated only: whether a board
  ever does this is not known.
* **`gpon-test nolight`** starts by itself when there is no light, sets the chip up again and looks
  whether the light comes back. It tells a fault of the driver from one of the fibre.
* **The report shows the receive side as the chip has it**: APD registers, over-voltage latch, and the
  reference of the power measurement.
* The changes of preview 5: a safer `gpon-test register`, one more look at the receiver before `0x0408`.

## Known issues

* The tester of preview 4 saw three runs in one boot without light, and good ones in other boots. The
  cause is open: the fibre, or the chip.
* O5, OMCI and traffic have never been seen on this board.
* The register `0x1faf0408` may hang it. `gpon-test register` finds out with the laser off.
* The burst position and the light level are unknown. No model covers them.
* A CPU that hangs with interrupts off keeps the transmitter as it was until the watchdog of the SoC acts.
  What TX_DISABLE does during a reset is not known either.
* Hardware NAT, WED and NPU offload are off, and are not supported in this preview.
* IPv6 multicast (MLD) from the OLT and the ZTE profile are only tested in a model.

## Architecture

```
/etc/init.d/gpon        off | listen (default) | on        openwrt/pon/base-files
      |
airoha-xpon.ko          GPON MAC, PLOAM state machine, TX gate
      |        \
      |         xpon-omci.ko  <-- netlink -->  omci-agent   openwrt/omci
      |
phy-airoha-xpon.ko      PMA, crystal, lock, counters
airoha-lddla.ko         EN7571 laser driver, calibration, latches
airoha-eth              GDM2/QDMA1, GEM and T-CONT, eth1
```

| Directory | Contents |
|---|---|
| `openwrt/pon/files` | community sources, unchanged |
| `openwrt/pon/patches-6.18` | `930` hooks, `950` and `963` shared EN7523 fixes, `970` standard conformance, safety, this board |
| `openwrt/overlay/target/linux/airoha/dts` | board device tree |
| `tools/ponsim` | the drivers on simulated hardware, public and repeatable |
| `tools/twin` | complete images in a QEMU model (harness only, see below) |

## Build

On Debian 13 or Ubuntu 24.04 with the packages of [building.md](../building.md):

```
git clone -b research/vgp42x6v1-gpon-preview https://github.com/gianguyen14/econet-42x6-openwrt
cd econet-42x6-openwrt
. scripts/pin.env
git clone "$OPENWRT_REPO" ../owrt && git -C ../owrt checkout "$OPENWRT_COMMIT"
scripts/build-firmware.sh "$PWD/../owrt" --variant full --with-pon --initramfs --no-feeds
```

The images are in `../owrt/bin/targets/airoha/en7523`. The file will differ from the published one:
every tree makes its own package key and the build directory ends up in build IDs.
[building.md](../building.md#what-makes-two-builds-of-one-commit-differ) says what may differ and what
may not. The sums of the published build are in [MANIFEST.md](MANIFEST.md).

## Tests

**From this repository alone:**

```
# drivers on simulated hardware: User-Mode Linux with lockdep, KASAN, UBSAN (about 10 minutes)
k=$(ls -d ../owrt/build_dir/target-*/linux-airoha_en7523/linux-6.18.*/)
cp -a "$k" /tmp/linux-sim
tools/ponsim/run.sh /tmp/linux-sim /tmp/ponsim-out

tools/test_gpon_service.py            # when the service loads the driver, and with what
sudo tools/test_omci_iphost.py        # IP host, in a network namespace; needs ucode and nft
tools/test_platform_check_image.sh    # which images sysupgrade accepts
```

`.github/workflows/gpon.yml` runs the first two groups on every push to `research/**`.

**With the QEMU model:**

```
tools/twin/check_image.py --qemu QEMU --image SYSUPGRADE.bin --ram INITRAMFS.bin \
    --old OLDER-SYSUPGRADE.bin --olt-sim DIR --work DIR
```

The patches that teach QEMU the EN7523 PON block are **not public**, so nobody else can repeat these
runs today. Treat their results as a report, not as something you can check. The logs are in
[logs](logs/).

## Safety

What keeps the laser off, from the outside in:

1. The service loads the driver in `listen` mode. `uci set gpon.main.mode='on'` is the opt-in.
2. The driver on its own only listens. `gpon_listen_only=0`, a load-time option, is the only way to
   let it send. It cannot be changed while the module runs.
3. Without a serial number and a laser calibration from the unit's own flash the MAC stays in O7.
4. `TX_DISABLE` (GPIO 16) is asserted outside an activation, on driver removal and on shutdown.
5. The EN7571 latches (temperature, bias, rogue burst) switch the laser off and are reported.
6. A Disable_Serial_Number of the OLT is stored and survives a restart, a power cut and a sysupgrade.

There is no build option that removes these. `xpon_allow_uncalibrated=1` exists for the bench and is
off; do not use it on a network.

**Not known:** whether GPIO 16 has the assumed polarity on this board, whether the light level is
right, whether bursts stay within their slot. Only a power meter and a test OLT can tell.

* Never look into the fibre or the connector.
* Before the first fibre, measure `off` and `listen` (S4). Do not use mode `on` on a network with other
  subscribers before S6 and S7 have passed.
* Do not read `0x1faf0408`, `0x1faf040c`, `0x1faf05e0` or `0x1fb64308` by hand. Reading the first two
  hung this SoC until a power cycle.

## Known issues and limits

* The cause of the missing downstream signal is a hypothesis. There may be a fifth difference.
* No watchdog runs on this board. A hang needs the power switch.
* HW NAT is off and has not been tried on this board. Leave `en7523_hw_offload` at 0.
* Rate limits and filters of the OLT run in software.
* An OMCI software download is refused. VoIP entities do nothing.
* The IP host is off by default and answers only ping and traceroute.
* Which slot the boot loader starts after a failed boot has not been tested with this image.
* No throughput was measured. The model says nothing about it.
* The DTS reads the base MAC at a fixed place (0x19F) of the U-Boot environment, but the place depends
  on which variables the vendor firmware stored. On a second unit it was 0xD4. Such a unit starts with
  random MAC addresses. `tools/check_dts_mac.py --dump` shows it; see [hardware.md](../hardware.md)
  section 4. Not changed here: it belongs to the board support, not to the GPON work.

## Hardware validation

The checklist S1 to S10 with expected results is in [gpon-bringup.md](../gpon-bringup.md#3-steps).
The short form:

- [ ] S1, S2: `gpon-report` without fibre: crystal found, `SSR3` bits 14:13 are 0
- [ ] S3: PMA registers of the vendor firmware in O5 match [pon-port.md](../pon-port.md) section 22
- [ ] S4: power meter in `off` and `listen`: **no light**. Only then the fibre: ready, PLOAM messages arrive
- [ ] S5: the same for an hour without errors
- [ ] S6: power meter without an OLT: no light in `off`, `listen` and `on`
- [ ] S7: `on` with a test OLT: O5
- [ ] S8: 100 fibre pulls and a power cut: back in O5 each time
- [ ] S9: only if S7 stops in O3
- [ ] S10: the operator's network: OMCI, PPPoE, a day of traffic

S1 to S5 need no transmission and can all be done from RAM. Please attach the output of `gpon-report`;
it leaves out serial number, passwords and MAC addresses, but read it through first.

## Recovery and rollback

* **From RAM (recommended).** Boot the initramfs image as in [booting.md](../booting.md). It mounts
  nothing from the flash, and a power cycle brings the old system back. One exception to "writes
  nothing": if `data` already holds a UBI volume of OpenWrt, the kernel attaches it and UBI may finish
  an interrupted erase there. In the model that was one block of `data`, and none on a unit without
  UBI. `bob`, the boot loader and both slots were not touched.
* **Keep slot A.** The vendor firmware in slot A (`tclinux`) is read-only here and stays bootable.
* **Back up first.** Copy your whole flash, `bob` above all: it holds the only copy of your serial
  number and laser calibration. Never publish it and never write another unit's.
* **Installed images.** The sysupgrade image is experimental. Read [sysupgrade.md](../sysupgrade.md)
  section 6a first. One owner runs preview 3 from flash; upgrade and way back of this preview were
  tested in the model only.
* **Laser off at once.** `/etc/init.d/gpon stop`, or pull the fibre.
