#!/usr/bin/env bash
# Apply the PON part (xPON + optical frontend) for vGP-42X6V1 to an OpenWrt tree.
# Run on Linux/WSL/Docker (bash + git). Run AFTER scripts/apply-overlay.sh.
#
#   ./apply-pon.sh /path/to/openwrt [--with-pon]
#
# Route A: most of the xPON material is a kernel patch series
# (openwrt/overlay/target/linux/airoha/patches-6.18/ 940-01..06, plus the
# xPON patches in openwrt/pon/patches-6.18/ and the symbols and kmod
# packages in openwrt/pon/buildroot-patches/0006-0007, all with --with-pon).
# This script stages the files that cannot live in patches-6.18:
#
#   openwrt/pon/overlay/drivers/net/ethernet/airoha/airoha_wed.h
#     - included by airoha_eth.c (route-A baseline), absent from this kernel;
#       the WED symbols it declares are only ever used as pointers here, so a
#       forward declaration is enough and no mtk_wed driver is pulled in.
#
#   openwrt/pon/files/   (only with --with-pon)
#     - the xPON MAC/PHY, OMCI and optical drivers the 930-53..60 and 950/970
#       patches are written against: openwrt/pon/files/README.md names the commit.
#
#   openwrt/pon/base-files/   (only with --with-pon)
#     - the service that loads the MAC driver, and gpon-report.
#
# The sources land in target/linux/airoha/files/ (the kernel source overlay),
# which OpenWrt copies into the kernel tree BEFORE applying patches.  That
# order is why the reverse is forbidden: files that a patch creates must not
# also be overlaid (the build fails with "already exists").
set -euo pipefail

OWRT=${1:?usage: apply-pon.sh <openwrt-tree> [--with-pon]}
WITH_PON=0; [ "${2:-}" != "--with-pon" ] || WITH_PON=1
HERE=$(cd "$(dirname "$0")" && pwd)
FILES="$OWRT/target/linux/airoha/files"

[ -d "$OWRT/target/linux/airoha" ] || { echo "!! not an OpenWrt tree with the airoha target: $OWRT"; exit 1; }

echo "==> route-A overlay files -> $FILES"
n=0
while IFS= read -r f; do
	rel=${f#"$HERE/overlay/"}
	mkdir -p "$FILES/$(dirname "$rel")"
	cp "$f" "$FILES/$rel"
	n=$((n + 1))
done < <(find "$HERE/overlay" -type f | sort)
echo "    $n route-A overlay file(s) copied"

if [ "$WITH_PON" = 1 ]; then
	echo "==> xPON, OMCI and optical driver sources -> $FILES"
	( cd "$HERE/files" && find . -type f ! -name README.md -print0 | cpio -0pdum --quiet "$FILES" )
	echo "    $(find "$HERE/files" -type f ! -name README.md | wc -l) file(s) copied"
	cp -a "$HERE/base-files/." "$OWRT/target/linux/airoha/en7523/base-files/"
	echo "==> /etc/init.d/gpon and gpon-report -> target/linux/airoha/en7523/base-files"
fi
