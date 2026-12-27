#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build the drivers with the simulated hardware as a User-Mode Linux kernel and
# run the KUnit tests, each in a kernel of its own. The kernel source must
# already contain the PON patches; the simulation is copied into it.
#
# usage: [T=seconds] [N=lines] run.sh KERNEL_SOURCE OUTPUT_DIR [suite.test ...]
set -e -o pipefail
here=$(cd "$(dirname "$0")" && pwd)
[ $# -ge 2 ] || { sed -n '7,8s/^# //p' "$0"; exit 2; }
src=$(realpath "$1"); mkdir -p "$2/logs"; out=$(realpath "$2"); shift 2

mkdir -p "$src/drivers/net/ponsim"
cp -u "$here"/{*.c,*.h,Makefile,Kconfig} "$src/drivers/net/ponsim/"
grep -q ponsim "$src/drivers/net/Kconfig" ||
	sed -i '/^endif # NETDEVICES/i source "drivers/net/ponsim/Kconfig"' "$src/drivers/net/Kconfig"
grep -q ponsim "$src/drivers/net/Makefile" ||
	echo 'obj-$(CONFIG_PONSIM) += ponsim/' >> "$src/drivers/net/Makefile"
dtc -q -I dts -O dtb -o "$out/ponsim.dtb" "$here/ponsim.dts"
sed 's/optical-frontends = <&optics>/optical-frontends = <\&laser>/' "$here/ponsim.dts" |
	dtc -q -I dts -O dtb -o "$out/laser.dtb" -

if ! cmp -s "$here/uml.config" "$out/uml.config"; then
	cp "$here/uml.config" "$out/.config"
	make -s -C "$src" O="$out" ARCH=um olddefconfig
	cp "$here/uml.config" "$out/uml.config"
	grep -q '^CONFIG_PONSIM=y' "$out/.config" || { echo "the kernel misses something PONSIM needs"; exit 1; }
fi
make -C "$src" O="$out" ARCH=um -j"$(nproc)" > "$out/build.log" 2>&1 ||
	{ grep -n -A3 "error" "$out/build.log" | head -40; exit 1; }
grep -n "warning" "$out/build.log" || true

if [ $# -eq 0 ]; then
	set -- $(sed -n 's/.*KUNIT_CASE\(_SLOW\)\?(\(test_[a-z_0-9]*\)).*/xpon.\2/p' "$here/xpon_test.c") \
	       $(sed -n 's/.*KUNIT_CASE\(_SLOW\)\?(\(test_[a-z_0-9]*\)).*/en7571.\2/p' "$here/laser_test.c") \
	       'omci.test_[a-eg-z]*' omci.test_fec_pm omci.test_fuzz_strict omci.test_fuzz_permissive omci.test_fuzz_frames
fi

cd "$out"
log() { echo "logs/$(echo "$1" | tr -c 'a-zA-Z0-9_.\n' _).log"; }
one() {
	local tree=ponsim.dtb begin=$SECONDS
	[[ $1 == en7571.* ]] && tree=laser.dtb
	timeout "${T:-100}" ./linux mem=512M time-travel=inf-cpu console=tty kunit_shutdown=halt \
		earlyprintk sysctl.kernel.hung_task_timeout_secs=0 dtb=$tree \
		"kunit.filter_glob=$1" < /dev/null > "$(log "$1")" 2>&1 || true
	echo "ponsim: $((SECONDS - begin)) s" >> "$(log "$1")"
}
for t; do
	while [ "$(jobs -rp | wc -l)" -ge "$(nproc)" ]; do wait -n; done
	one "$t" &
done
wait

rc=0
for t; do
	l=$(log "$t")
	ok=$(grep -c '^\[[^]]*\]     ok ' "$l") || true
	bad=$(grep -c '^\[[^]]*\]     not ok ' "$l") || true
	oops=$(grep -c 'BUG:\|KASAN\|UBSAN\|WARNING:\|possible circular\|inconsistent lock\|Kernel panic\|sleeping function' "$l") || true
	echo "$t: $ok ok, $bad failed, $oops kernel reports, $(sed -n 's/^ponsim: //p' "$l")"
	if [ "$bad" != 0 ] || [ "$oops" != 0 ] || [ "$ok" = 0 ]; then
		rc=1
		grep -h -A3 'EXPECTATION FAILED\|ASSERTION FAILED\|BUG:\|KASAN\|UBSAN\|WARNING:\|possible circular\|inconsistent lock\|Kernel panic' "$l" |
			head -n "${N:-12}" | cut -c1-180 || true
	fi
done
exit $rc
