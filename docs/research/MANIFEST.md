# Build manifest

| | |
|---|---|
| Source | the commit tagged for the prerelease. The kernel and package sources were taken from a tree that differs from it only in `docs/`, `tools/` and `.github/` |
| Based on | `7f6aa015e1ead05f0f6d36f7b2a2bada3c3fae68` of realldz/econet-42x6-openwrt |
| OpenWrt | `9b95be917b2804cf877ca05c078175b37a3a95bf` (r36779-9b95be917b) |
| Linux | 6.18.54 |
| Compiler | OpenWrt GCC 14.4.0, binutils 2.46.1, built by the same tree |
| Options | `--variant full --with-pon --initramfs --no-feeds` |

## Files of the prerelease

| File | SHA256 |
|---|---|
| `config` | `925d6bc17b494cc6e4e066abd75e2091147da2f7bfb9df5a3b58d60e91db53aa` |
| `kernel.config` | `e892856ee01d18a2009064047bc9fb78eeb3cb3e77d2643102f483af1f52c1f4` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1-initramfs-kernel.bin` | `a50e2ba71d61e6642ab39282743f15a09de58ae3015454fb1374b6120a1842ef` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1-squashfs-sysupgrade.bin` | `83e26fbba52d981868187d18f97c09126b11faa197141234815856ed7c3a516d` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1.manifest` | `1cf68e698ae45635bb69789ab1beec8845aaeeeac46662c1d3e336fc251ac69e` |
| `config.diffconfig` | `c849d0bf304848f2ac209d395f1273e0094b83cc9124caffaecddebfeffa83ba` |

`sources.sha256` in the prerelease lists every patch and file of the kernel target as it was built
(331 files, sum of the list `14952564506721eb9b8cac7be05787869566ac69e2c5faa51ea4d84a4672d11c`).

## The sysupgrade image

EXPERIMENTAL. Writing, upgrade, downgrade and power cuts are MODEL-TESTED. One owner tested the way back
to the vendor firmware on a real board, with another image. This image ran on no board. See
`docs/sysupgrade.md`, section 6a.

## Not published

* Vendor firmware, flash copies, and anything read from a unit.
* The QEMU patches used for `qemu.txt` in `test-logs.tar.gz`.

## Firmware inside the image

The image contains the MT7915/MT7916 firmware of the mt76 package of OpenWrt, unchanged. Its licence
allows redistribution with its notice and is attached to the prerelease as
`LICENSE.mediatek-firmware`. `regulatory.db` comes from wireless-regdb (ISC). There is no firmware of
the vendor of this board in the image, and none for the PON block or the EN7571: neither needs one.
