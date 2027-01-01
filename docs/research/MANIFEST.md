# Build manifest

| | |
|---|---|
| Source | commit `ff954619cc6a`; the commits after it only change documents |
| Based on | `7f6aa015e1ead05f0f6d36f7b2a2bada3c3fae68` of realldz/econet-42x6-openwrt |
| OpenWrt | `9b95be917b2804cf877ca05c078175b37a3a95bf` (r36779-9b95be917b) |
| Linux | 6.18.54 |
| Compiler | OpenWrt GCC 14.4.0, binutils 2.46.1, built by the same tree |
| Options | `--variant full --with-pon --initramfs --no-feeds` |
| Packages | the recipes in `openwrt/overlay/package` replace those of the revision above; `scripts/check-security.sh` passed on the manifest |

## Files of the prerelease

| File | SHA256 |
|---|---|
| `config` | `925d6bc17b494cc6e4e066abd75e2091147da2f7bfb9df5a3b58d60e91db53aa` |
| `kernel.config` | `e892856ee01d18a2009064047bc9fb78eeb3cb3e77d2643102f483af1f52c1f4` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1-initramfs-kernel.bin` | `694e963b1b64ec2fe36f492c9f6c104b2d3d68fac42522a9509deb074ce70e66` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1-squashfs-sysupgrade.bin` | `38778cf95be56308e7e4bff11f75ffe3208bed5906f8ea494e761b57d3717d2d` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1.manifest` | `c9fd75599223f76c2ced39120e9d4ce65a0a3b1f3b928310f96871a486d98e71` |
| `config.diffconfig` | `c849d0bf304848f2ac209d395f1273e0094b83cc9124caffaecddebfeffa83ba` |

`sources.sha256` in the prerelease lists every patch and file of the kernel target as it was built
(339 files, sum of the list `bf8fcf9dc128437e31a032eed2206bb097fa697d40d775c7802a481e99a6a77a`).

## The sysupgrade image

EXPERIMENTAL. Writing, upgrade from preview 5, downgrade and power cuts are MODEL-TESTED. One owner runs
preview 4 from flash and tested the way back to the vendor firmware with preview 3. This image ran on no
board. See
`docs/sysupgrade.md`, section 6a.

## Not published

* Vendor firmware, flash copies, and anything read from a unit.
* The QEMU patches used for `qemu.txt` in `test-logs.tar.gz`.

## Firmware inside the image

The image contains the MT7915/MT7916 firmware of the mt76 package of OpenWrt, unchanged. Its licence
allows redistribution with its notice and is attached to the prerelease as
`LICENSE.mediatek-firmware`. `regulatory.db` comes from wireless-regdb (ISC). There is no firmware of
the vendor of this board in the image, and none for the PON block or the EN7571: neither needs one.
