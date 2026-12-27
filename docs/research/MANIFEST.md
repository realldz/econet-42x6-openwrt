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
| `openwrt-airoha-en7523-econet_vgp-42x6v1-initramfs-kernel.bin` | `b672de131e37eea37339db732462b6c2de22ce3fce252f481d9cd40902e52a88` |
| `openwrt-airoha-en7523-econet_vgp-42x6v1.manifest` | `1cf68e698ae45635bb69789ab1beec8845aaeeeac46662c1d3e336fc251ac69e` |
| `config.diffconfig` | `c849d0bf304848f2ac209d395f1273e0094b83cc9124caffaecddebfeffa83ba` |

`sources.sha256` in the prerelease lists every patch and file of the kernel target as it was built
(329 files, sum of the list `266b8167f6d48af062c98ea815f3b94532b7d70b7a0f98efdb36a527ca61692b`).

## Not published

* The sysupgrade image. Upgrade and way back are only MODEL-TESTED, and what the boot loader does after
  a failed boot is UNKNOWN.
* Vendor firmware, flash copies, and anything read from a unit.
* The QEMU patches used for [qemu.txt](logs/qemu.txt).

## Firmware inside the image

The image contains the MT7915/MT7916 firmware of the mt76 package of OpenWrt, unchanged. Its licence
allows redistribution with its notice and is attached to the prerelease as
`LICENSE.mediatek-firmware`. `regulatory.db` comes from wireless-regdb (ISC). There is no firmware of
the vendor of this board in the image, and none for the PON block or the EN7571: neither needs one.
