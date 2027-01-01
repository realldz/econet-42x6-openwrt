# Complete images in the QEMU model

`check_image.py` boots a sysupgrade image from a synthetic NAND in the EN7523 QEMU model and
takes it through the life of a unit. The OLT beside it sees only what arrives on the fibre; it
reads no register of the ONU.

**This is a model.** A pass means that the software does what we think the hardware needs. It is
no evidence that the PHY locks, that the laser is safe or that an OLT accepts the unit; those are
steps S1 to S10 of [docs/gpon-bringup.md](../../docs/gpon-bringup.md).

## QEMU

QEMU 9.2.2 with patches 0001 to 0014 of the EN7523 model. **Those patches are not public**, so
the tests in this directory cannot be repeated from this repository alone. What they were run with
and what came out is in [docs/research](../../docs/research/EVIDENCE.md). `tools/ponsim` covers the
drivers themselves and needs nothing but this repository and a kernel source.

The harness expects a machine `en7523-gw040ns` with `board-profile=vgp42x6v1` and the properties in
`PROPS` of `vgp_twin.py`. The register checks:

    ./qtest_twin_regs.py QEMU                   # single registers, without a guest
    ./qtest_twin_regs.py QEMU strict-regs=on
    ./qtest_twin_gaps.py QEMU strict-ssr3-rst=on,strict-link-gate=on,strict-regs=on

The last one lists 34 behaviours a GPON driver relies on. `P2` (ready depends on the PMA setup)
needs `strict-pma=on`, which a test without a driver cannot satisfy; `check_image.py` uses it.

## Scenarios

    ./check_image.py --qemu QEMU --image NEW-sysupgrade.bin --old OLD-sysupgrade.bin \
        --olt-sim .../sim --work DIR [SCENARIO...]

| Name | What happens |
|---|---|
| `listen` | the default, of the service and of the module alone: PLOAM messages arrive, nothing is ever sent, `gpon-report` names neither serial number nor MAC and the kernel log no serial number; without the PMA values of this board nothing arrives (negative control) |
| `service` | `mode on`: O5, OMCI, PPPoE with traffic, bit errors, fibre pulled and put back, short losses with Popup, dying gasp, driver unloaded and loaded |
| `tv` | IPTV: only groups that the OLT allows and somebody watches come in, joins leave with its tag, also after the fibre was out |
| `limit` | rate limits in both directions and a filter by address, set while the service runs |
| `host` | the ONU's own address from the OLT: answers a ping on its VLAN, no other port |
| `stop` | the OLT disables the ONU, the plug is pulled, the unit stays dark until it is allowed again |
| `hang`, `settled` | boots that end early leave the driver out once; a boot that lives long enough resets the count |
| `firstboot` | the power goes during the very first boot, before there is an overlay volume: the next boot still has a LAN and a writable root |
| `noubi` | no settings volume in `data`: starts with the defaults after a reboot and a power cut, with LAN; the commands of `docs/sysupgrade.md`, section 6a, make the volume, and settings then stay |
| `nocal`, `noserial` | without calibration or serial number the unit never sends |
| `deadadc` | the ADC of the laser driver reads 0 |
| `xtal40` | a board with the 40 MHz crystal |
| `keep`, `wipe`, `update`, `rollback` | sysupgrade with and without settings, from and to the older image; the other partitions stay as they were |
| `ram` | the initramfs image (`--ram`): `listen`, then `on` up to O5. On a flash with a foreign file system in `data` nothing is written; on one with this firmware only UBI may write, and only in `data`. A write to slot B must be noticed (negative control) |
| `backup` | from the initramfs image: the whole flash can be read, twice with the same result, also where no other partition is; it cannot be written |

A full run takes about ten minutes on twelve cores. Nothing else heavy may run beside it: the
OLT works in real time.

Serial number, MAC and calibration are made up. Do not feed it the dump of a real unit: logs of
failed runs hold what the unit prints.

Not covered: the boot loader and its choice of the slot (QEMU loads the kernel itself), timing of
bursts, analogue behaviour, throughput.
