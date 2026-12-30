#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# No image with a package that has a known hole.
# usage: check-security.sh MANIFEST [ROOTFS]
#
# The list below names the first version with the fix. docs/security-2026-12.md says what
# each of them is about.
set -euo pipefail
M=$1 ROOT=${2:-}
bad() { echo "[FAIL] $*" >&2; exit 1; }
[ -s "$M" ] || bad "no manifest $M"
ver() { sed -n "s/^$1 - //p" "$M"; }
MIN='
uhttpd 2026.11.05~93b05e0b-r1
uhttpd-mod-ubus 2026.11.05~93b05e0b-r1
uhttpd-mod-lua 2026.11.05~93b05e0b-r1
uhttpd-mod-ucode 2026.11.05~93b05e0b-r1
dnsmasq 2.93-r7
dnsmasq-dhcpv6 2.93-r7
dnsmasq-full 2.93-r7
dropbear 2026.95-r1
libmbedtls21 3.6.8-r1
libopenssl3 3.5.10-r1
rpcd 2026.10.04~d99f703e-r1
procd 2026.09.27~675942be-r2
busybox 1.38.0-r5
libustream-mbedtls20201210 2026.03.01~99f1c0db-r2
libustream-openssl20201210 2026.03.01~99f1c0db-r2
libiwinfo20230701 2026.12.16~fddb8642-r1
odhcpd-ipv6only 2026.06.28~68f38269-r3
odhcpd 2026.06.28~68f38269-r3
hostapd-common 2026.08.07~831364bf-r4
usteer 2026.12.16~e6549816-r1
'
while read -r p min; do
	[ -n "$p" ] || continue
	v=$(ver "$p"); [ -n "$v" ] || continue
	[[ $v =~ ^[0-9]+(\.[0-9]+)+(~[0-9a-f]+)?-r[0-9]+$ ]] || bad "$p: version $v not understood"
	# the commit id says nothing about the order
	a=$(sed 's/~[0-9a-f]*//' <<<"$v") b=$(sed 's/~[0-9a-f]*//' <<<"$min")
	[ "$(printf '%s\n%s\n' "$a" "$b" | sort -V | head -n1)" = "$b" ] || bad "$p $v is vulnerable, needs $min or later"
	case "$p" in uhttpd-mod-*) [ "$v" = "$(ver uhttpd)" ] || bad "$p $v does not match uhttpd $(ver uhttpd)" ;; esac
	echo "[PASS] $p $v"
done <<<"$MIN"
# the manifest is a list of names: look at the program as well
if [ -n "$ROOT" ] && [ -n "$(ver uhttpd)" ]; then
	grep -aq 'script requests per source address' "$ROOT/usr/sbin/uhttpd" || bad "the uhttpd in $ROOT is not the fixed one"
	(cd "$ROOT" && sha256sum usr/sbin/uhttpd usr/lib/uhttpd_*.so)
fi
