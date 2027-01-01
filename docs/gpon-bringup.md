# GPON: first use on a real vGP-42X6V1

The GPON stack of this repository has been tested in simulation and compared with
the vendor firmware. **No vGP-42X6V1 has reached O5 with it yet, and nobody has
measured the laser of this board under it.** This page says how to find out, in an
order in which a mistake costs little.

What was checked, and how, is in [section 5](#5-what-has-been-checked); what is
still a guess is in [section 6](#6-open-points).

## 1. The three modes

`/etc/config/gpon`, applied with `/etc/init.d/gpon restart`:

| `mode` | What happens |
|---|---|
| `off` | the MAC driver is not loaded |
| `listen` (default) | the receiver runs, the laser stays off whatever the OLT says |
| `on` | registers with the OLT |

The driver activates as soon as it is loaded, so the service loads it and hands it
everything it must know first:

* An ONU that the OLT disabled (Disable_Serial_Number) stays dark after a restart
  or a sysupgrade until the OLT allows it again. The mark is
  `/etc/gpon/emergency-stop`.
* If three boots in a row end within two minutes, the fourth leaves the driver
  out, so a driver that hangs the SoC cannot lock you out. No watchdog runs on this
  board: a hang needs a power cycle each time. The boot after that tries again.

`listen` and a missing serial number or laser calibration use the same gate: state
O7, TX_DISABLE asserted. `listen` is also what the module does when it is loaded without
any option.

## 2. Before you start

* A serial console, and slot A with the vendor firmware untouched.
  [sysupgrade.md](sysupgrade.md)
  sections 5 and 7 have the way back.
* A copy of your own flash. The `bob` partition holds your serial number and laser
  calibration; they belong to this one unit.
* An optical power meter for steps S4 and S6, and an attenuator if you test without the
  splitters of a real network.
* Never look into the fibre or the connector.
* `gpon-test` runs most of these steps for you, see
  [gpon-silicon-test.md](gpon-silicon-test.md).
* Do not read these registers by hand: `0x1faf0408`, `0x1faf040c`, `0x1faf05e0`,
  `0x1fb64308`. Reading `0x0408`/`0x040c` before prerequisites are satisfied has
  hung this SoC (all four — `0x021c`, `0x0408`, `0x040c`, `0x05e0` — exist in both
  stock vGP-42X6V1 and GW040-NS drivers, so the hang is state-dependent). No
  hardware watchdog driver is enabled on vGP-42X6V1, so a bus stall requires a
  power cycle.

`gpon-report` collects everything asked for below. It only reads, and it leaves out
the serial number, passwords and MAC addresses, so you can attach its output to an
issue. Read it through first anyway.

## 3. Steps

Stop at the first step that does not give the expected result, and keep the report.

| # | Mode, fibre | Do | Expected | If not |
|---|---|---|---|---|
| S1 | `listen`, no fibre | `gpon-report` | a line `EN7523 PMA: 25 MHz` or `40 MHz crystal` | device tree or SCU mapping |
| S2 | same | same report | `ssr3` in `now(...)` with bits 14:13 = 0; `bootloader(...)` in the same line is what the board started with | the PON lanes are still SGMII |
| S3 | vendor firmware in O5 | read `0x1faf412c`, `4130`, `4100`, `01f8`, `4150`, `0130` there | compare with `docs/pon-port.md`, section 22 | wrong PMA setup for this board |
| S4 | `listen`, fibre | **first** measure with the power meter, from power-on through the boot loader until a minute after the boot, then a `reboot`: no light at any time, in `off` and in `listen`. Then connect the fibre, `gpon-report 60` | PHY ready, PLOAM messages rising, bits 1 (0x2) and more in `types` | ready but no message: MAC side. Not ready: go to S5 |
| S5 | `listen`, fibre | leave it for an hour, `gpon-report 60` | ready once, no PHY interrupts, few bit errors | try `en7523_pma_ncpo=0`, see below |
| S6 | power meter, no OLT | measure in `off`, `listen`, and `on` without an OLT | no light at all: without Upstream_Overhead an ONU must not send | do not connect this unit to a network |
| S7 | `on`, a test OLT | `gpon-report` | `state: 5` within seconds | note the state it stays in, then `gpon_vendor_overhead` |
| S8 | `on`, O5 | pull the fibre 100 times; cut the power under traffic | back in O5 each time without help; the OLT sees a dying gasp | report with the kernel log |
| S9 | console and reset at hand, **before S7** if the OLT sends message 0x14 | `gpon-test register`, laser off | fresh-run `HW(0x...)` value, `SKIPPED`, timeout, or suspected hang | cross-boot MMIO hang writes `register.hang` and refuses auto-retry; user `uci` config is left unchanged |
| S10 | `on`, your operator | OMCI, PPPoE, throughput | traffic in both directions for a day | `omcictl mib list`, report |

You may say "it receives the OLT" after S4, "it registers" after S7 and "it gives
Internet access" after S10. Not before.

Options for S5 and S7 are module parameters. To set one for a test:

```
/etc/init.d/gpon stop
rmmod phy-airoha-xpon; insmod phy-airoha-xpon en7523_pma_ncpo=0   # S5
insmod airoha-xpon                                                # S5, laser off
insmod airoha-xpon gpon_listen_only=0 gpon_vendor_overhead=1      # S7, LASER ON
```

The driver by itself only listens. `gpon_listen_only=0`, which mode `on` passes, is the one
switch that lets it send, and only with a serial number and a laser calibration.

### What the PHY reports without a fibre

This is normal and no fault (seen on a real board):

    xPON PHY wait: state=0 sta1=0x03000000 fw=1 int=0x00000000 pma_int=0x00000018 ctrl0=0x70000000 serdes0=0x00100381
    xPON PHY wait: state=2 sta1=0x03080000 ...

`state` is bits 20:18 of `sta1`. Only 6 means ready; without light it changes between 0 and 2.
With light on the fibre expect bit 6 in `pma_int`, then `xPON PHY ready`; the vendor calls the bit
`PMA_RX_SD`, and a sister board (GW040-NS) sets it with light. It is a fault if, with a level the
power meter confirms:

* bit 6 is missing: the light does not reach the receiver (connector, optical front end, pads);
* bit 6 is there and `state` does not become 6: the clock recovery does not lock (oscillator values, crystal);
* bit 0 or 1 of `pma_int` is set: an oscillator is at its limit;
* `ctrl0` or `serdes0` differ from the values above: the setup of the PMA did not arrive.

With a fibre (preview 3, Winbond 128 MiB, EN7571 revision 2) it was `sta1=0x02180000`, ready, no loss,
-23.9 dBm and `alarm: 0x0005`: only transmit power and bias are low, because the laser is off. Six
messages every ten seconds, types 0x01 and 0x14, are an OLT looking for new ONUs.
`eth1` and every VLAN or PPPoE interface on it have no carrier until O5: in `listen` that is no fault.

Without one, the optical front end reports `alarm: 0x0015`: transmit power, bias current and receive power are
low, because the laser is off and there is no light. A receive power of `0x0001` (-40 dBm) is the
bottom of the scale, not a measurement. Any other bit is worth a report.

## 4. Using it

The PON port is `eth1`. The OLT decides which VLANs pass; a PPPoE line on VLAN 11,
for example:

```
uci set gpon.main.mode='on'
uci set network.wan=interface
uci set network.wan.proto='pppoe'
uci set network.wan.device='eth1.11'
uci set network.wan.username='...'
uci set network.wan.password='...'
uci commit
/etc/init.d/gpon restart; /etc/init.d/network reload
```

The serial number comes from flash. Operators that also check a password (SLID) or
the vendor and version fields need them in `/etc/config/omci`.

`olt_profile` is `generic`: that is what registered on a Nokia ISAM with a sister
board. `auto` switches vendor quirks on when the OLT names its vendor.

## 5. What has been checked

| What | How | Says nothing about |
|---|---|---|
| MAC, PHY, PLOAM and EN7571 drivers over their whole life: activation, popup, lost messages, fibre pulls, emergency stop, I2C errors, stuck hardware bits, restarts | the unmodified drivers in User-Mode Linux against simulated hardware and an OLT, with lockdep, KASAN and UBSAN: [tools/ponsim](../tools/ponsim/README.md) | what the real registers do; the model is ours |
| PHY bring-up, register by register | compared with the vendor's own function run in an emulator, for both crystals | whether it is enough for a lock |
| PLOAM answers | 2478 combinations of state and message against the vendor firmware; the 48 differences are explained | timing |
| OMCI | KUnit with the messages of an OLT; attributes against G.988 | what a given OLT accepts |
| Service and report | `tools/test_gpon_service.py` | |
| IPTV, IP host | complete image in the QEMU model with an OLT (`tools/twin`, `tv` and `host`); `tools/test_omci_iphost.py` | an OLT that uses them |
| The complete image over the life of a unit: listening, O5, OMCI, PPPoE with traffic, fibre pulls, emergency stop across a power cut, missing calibration, both crystals, upgrade and way back | a QEMU model of the SoC with an OLT that sees only the fibre: [tools/twin](../tools/twin/README.md) | the boot loader, burst timing, light levels, throughput; the model is ours |
| The same MAC, Ethernet and OMCI code before the `970` patches | O5 and PPPoE on another EN7523 board, the VNPT GW040-NS | this board: its PMA setup differs |

## 6. Open points

* The receiver locks with the vendor's oscillator values (one board, preview 3). The
  other EN7523 board does **not** lock with them, which is why they depend on
  `airoha,pma-ncpo` in the device tree. How it does over days is open (S5).
* When exactly `0x0408` hangs the SoC. An earlier version of this page said that the
  other board reaches O5 without it. **That was wrong.** Its logs show the opposite:
  with an OLT that sends Extended_Burst_Length it stayed in O3 (84 messages
  received, never an ONU-ID) until the driver wrote the register, and reached O5
  the first time it did. That write came after PHY_READY. So with mode `on` the
  service now allows it, the driver waits for PHY_READY, and after two starts that end
  within two minutes the service leaves it alone. Mode `listen` never touches it.
* The polarity of TX_DISABLE on GPIO 16 comes from the vendor firmware and is
  confirmed by S6 only.
* Stopping the MPI around a MAC reset follows the vendor firmware. The done bits
  are waited for with a limit; a warning in the log means that they do not appear.

Decisions that you may stumble over:

* The dying gasp is sent by the driver, not by the MAC on its own. The vendor
  firmware does the same by default.
* The APD starts at the voltage for 20 °C and is corrected after about a minute,
  as in the vendor firmware.
* Ranging_Time for the protection path is ignored: the board has one PON port.
* An OMCI software image download is refused. Use sysupgrade.
* VoIP entities are stored for the OLT and do nothing. The board has no phone port
  in use here.
* The OLT sees one Ethernet interface (VEIP) with a router behind it. Rules for
  single LAN ports therefore apply to all of them together.

What the OLT can ask for beyond the services themselves, and what becomes of it:

| Entities | Effect |
|---|---|
| 309, 310, 311, 281 | IGMPv1 to v3 and MLD from the router are checked against the access lists, limits and previews; groups that nobody joined or may have are dropped; joins get the tag the profile wants, and the stream comes back in the VLAN of the join. Which program asks for the groups is up to the router: install `igmpproxy` or `omcproxy` for a set-top box on the LAN. |
| 280 with 47, 268, 298 | Rate limits after RFC 2698 and RFC 4115, in software. A GEM port's limit counts only if the OLT chose rate control as traffic management. |
| 277, 278, 262 | The queue and the weights of a T-CONT in the MAC |
| 130, 171, 78 | The priority of frames that the router sends without one, by DSCP where asked for |
| 49, 79 | MAC address and protocol filters |
| 134 | An address for managing the ONU, off by default: `uci set omci.iphost.enabled=1`. Only ping and traceroute answer on it, if the OLT allows them. |
| 136, 332, 340 | Stored and answered, nothing else |

With limits or filters in place, frames no longer take the shortcut through the
packet processor. `/sys/bus/platform/devices/*.xmac/gpon_omci_drops` counts what
was dropped for the OLT, and `gpon-report` shows it.

A Get or an upload of the ANI-G levels says 0 while the EN7571 gives no measurement.
There are no performance counters or loss alarms for single LAN ports.

The querier settings in 309 (interval, response time, address) do nothing: the
router does not ask its own ports. Rules by GEM port depend on the GEM port number
that the MAC notes in the receive descriptor, which has been read from the code and
not been seen on hardware.
