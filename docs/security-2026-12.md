# Security fixes, December 2026

Images of this repository before 30 December 2026, the GPON research previews 1 to 3 included, carry
uhttpd 2026.08.03. Whoever reaches its web interface can run code as root without a login
([GHSA-788h-w5m4-j5xv](https://github.com/openwrt/uhttpd/security/advisories/GHSA-788h-w5m4-j5xv),
CVSS 9.8). The default firewall refuses the WAN side; a guest in the LAN or on the Wi-Fi is enough.

Until you update, switch the web server off over SSH:

    /etc/init.d/uhttpd stop; /etc/init.d/uhttpd disable

Do not run a plain `apk add uhttpd-*.apk` on a running unit: its script starts the web server again,
and before the matching `uhttpd-mod-ubus` is in place.

The recipes in `openwrt/overlay/package` are those of OpenWrt with the fixed versions, on the pinned
revision `9b95be917b28`. `scripts/build-firmware.sh` stops when an image has an older version of
one of them (`scripts/check-security.sh`).

| Package | Before | Now | Why |
|---|---|---|---|
| uhttpd, uhttpd-mod-ubus | 2026.08.03 | 2026.11.05~93b05e0b | GHSA-788h-w5m4-j5xv (critical), GHSA-p2hf-3hpj-hfpc (high), GHSA-8m22-f4hp-hpp4 (low) |
| dropbear | 2026.94-r2 | 2026.95-r1 | CVE-2026-146431 (high): an ECDSA host key leaks through timing on 32-bit |
| dnsmasq | 2.93-r3 | 2.93-r7 | CVE-2026-149676 (critical, needs DNSSEC, which is not built in) and more than 20 others |
| mbedtls | 3.6.7 | 3.6.8 | 20 CVEs |
| procd | r1 | r2 | GHSA-prm4-4v9v-r56r (high): root for a local service user |
| rpcd | 2026.09.25 | 2026.10.04 | GHSA-r2w2-q7cw-cfp2 (high): a restricted login takes over other sessions |
| odhcpd | r2 | r3 | GHSA-qpq7-cgh5-85q3 (high), with DNR configured |
| busybox | r3 | r5 | CVE-2026-88833, CVE-2026-108119 (medium) |
| hostapd, wpad | r3 | r4 | w1.fi 2026-5, with a RADIUS server |
| libiwinfo | 2026.05.26 | 2026.12.16 | GHSA-43f3-wqwg-9588 (medium) |
| ustream-ssl | r1 | r2 | GHSA-w2jm-pvcf-5gwp (medium) |

After the update, replace an ECDSA host key if there is one (your computer will complain once):

    ls /etc/dropbear/dropbear_ecdsa_host_key && dropbearkey -t ecdsa -f /tmp/k && mv /tmp/k /etc/dropbear/dropbear_ecdsa_host_key && /etc/init.d/dropbear restart

Looked at and not changed: Linux 6.18.54 (6.18.62 names three CVEs, all in Xen, which is not built;
that does not make 6.18.54 free of holes), musl CVE-2026-107891 (regular expressions from an untrusted
source, no service here takes one without a login), odhcpd GHSA-87q4-p8hw-cwp8 and libubox
GHSA-r59q-rcp6-w5j2 (both low). The OMCI agent has no advisory service; its parser is fuzzed in the
simulation. TR-069 and TR-369 are not in the image.
