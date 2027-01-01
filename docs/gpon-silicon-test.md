# One round of hardware tests for the PON port

`gpon-test` runs the steps of [gpon-bringup.md](gpon-bringup.md) in stages, writes down what it
sees and packs one archive. It is in every image built `--with-pon`.

The laser stays off unless you run one of the three stages marked below, and each of them asks
you every time. They refuse to start before the stages in front of them have passed **on the same
image**. While the laser may be on, a second process looks at the front end every second. It switches
the laser off at a fault, when the time is over, and when the script is killed or loses its
connection. Then the port listens again. After a reboot it listens too: `mode on` is only set in memory.

**On a provider's network the three laser stages need the written consent of the operator.** A
faulty ONU can cut off everyone on the same splitter. Without consent, use an OLT of your own.

## What you need

* the RAM image, or the sysupgrade image if you accept what [sysupgrade.md](sysupgrade.md) says;
  compare the SHA-256 before you start it
* SSH from the LAN, better the serial console, and a power switch in reach
* a copy of your own flash
* for `meter`: an optical power meter for 1310 nm
* for `tx` and later: an OLT you may use, and an attenuator if there is no splitter

## The round

| | Command | Laser | Shows | Stops when |
|---|---|---|---|---|
| 1 | `gpon-test` | off | board, image, crystal, front end, calibration; then 60 s of reception; then the archive | another board, driver not loaded, transmitter not off |
| 1a | `gpon-test nolight` | off | runs by itself when stage 1 finds no light. Programs the optical chip again without anybody touching the fibre: does the light come back? Then the driver was at fault, not the fibre. If the chip resets by itself, the driver programs it again within a second (`970-48`); `gpon-test check` and `gpon-report` say how often that happened | |
| 2 | `gpon-test meter` | off | your readings from power-on through the boot loader to a reboot | any light above -40 dBm: **do not connect this unit to a network** |
| 3 | `gpon-test register` | off | whether `0x1faf0408` can be read in this run (`listen-only`, `tx_enabled=0`, no stale `dmesg`). Needed if the OLT sends message 0x14, which stage 1 tells. **May hang the board** (no active hardware WDT); switch it off and on and run it again: it records `register.hang`, refuses auto-retry, and leaves your `uci` config unchanged | `tx_enabled!=0`, previous suspected MMIO hang |
| 4 | `gpon-test tx 180` | **on** | O2 to O5, every change with time, power and bias; holds O5 for 30 s | transmitter fault, light outside a burst, too much current, power or heat, front end silent, disabled by the OLT, time over |
| 5 | `gpon-test service` | **on** | OMCI, carrier, the `wan` interface, IPv4, IPv6 | same |
| 6 | `gpon-test fibre 5` | **on** | the way back to O5 after pulling the fibre | same, or no return in 120 s |
| 7 | `gpon-test reboot`, `reboot`, `gpon-test reboot` | off | it listens again, notes and settings are there | |
| 8 | `gpon-test export` | off | `/tmp/gpon-test-result.tar.gz` | |

Stage 1 needs the fibre. Take it off for stage 2 and put it back for stage 3.

**Without a power meter** do stages 1, 3, 7 and 8. None of them can send light, and stage 3 answers
the one question about this board that still has to be answered before anybody sends. Do stage 3 only
where you can switch the unit off and on. Leave out 4 to 6: they refuse to start without stage 2.

If a stage fails, do not go on to the next. Run stage 8 and send the archive. It leaves out serial
number, passwords and MAC addresses; read it before you send it anyway.

For `service`, set up `wan` first (section 4 of gpon-bringup.md) but leave `gpon.main.mode` at
`listen`.

What a pass means: stage 1, this board receives this OLT. Stage 2, this unit was dark at the
moments you measured. Stage 4, it registers with this OLT; it says nothing about others. None of
them replaces a look at the bursts with an optical oscilloscope: the length and the position of a
burst are only judged by the OLT here.

## Which values come from the GW040-NS, and which must not

The VNPT GW040-NS has the same SoC and laser driver and reaches O5 with OMCI and PPPoE on a
provider's network. What the two boards share, and where they differ:

| | GW040-NS (seen on hardware) | vGP-42X6V1 | Taken over? |
|---|---|---|---|
| Crystal | not looked up | 25 MHz | no: read from the strap |
| PMA oscillators | reset values; does **not** lock with the vendor's | vendor's, NCPO `0x63886595`; locks (preview 3) | no: `airoha,pma-ncpo` in the device tree |
| `SSR3`, PHY reset order | set by its boot loader | SGMII from the boot loader, changed by the driver | same driver code, other start |
| TX_DISABLE | GPIO 16, active high | GPIO 16, active high, from the vendor firmware; **not measured** | no: stage 2 |
| EN7571 | same chip family | revision 2, calibration from its own `bob` partition | code yes, values never |
| Burst overhead | type 1 and 2 as the OLT says, guard bits as the OLT says | same code; `gpon_vendor_overhead` for the vendor's layout | yes, unverified here |
| Extended preamble, `0x1faf0408` | **needed**: O3 for ever without it, O5 with it | Preview 3 left it alone, even with mode `on` | yes, new in preview 4, with a counter against boot loops |
| Ranging delay, bit delay | works | same code | yes, unverified here |
| PLOAM, OMCC with encryption | works with a Nokia OLT | same code, more tests | yes, unverified here |
| OMCI | Nokia profile | `generic` by default; `zte` may be set | the profile, not the state |
| GEM, T-CONT, QDMA | works | same code | yes, unverified here |
| Accelerators | off | off | |

With a ZTE OLT nobody has sent anything from either board with this code; a vGP-42X6V1 receives one. The `zte` profile lets the OLT set attributes
that the standard only allows at creation and reads one VLAN tagging mode differently. It changes nothing
in the burst.

## Recovery

* Hangs: switch it off and on. The third boot in a row that dies within two minutes is followed
  by one without the GPON driver.
* RAM image: a power cycle brings back what is in flash. The image writes nothing by itself but
  its settings, and only on a unit that already runs OpenWrt.
* Way back to the vendor firmware: [sysupgrade.md](sysupgrade.md).
