#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""/etc/init.d/gpon, its hotplug script and gpon-report against a made-up root:
what the driver gets told, what survives a restart, what the report leaves out.

The scripts run in a temporary directory with every /etc, /sys and /proc path
rewritten to it, and with stubs for the programs they call.
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

FILES = pathlib.Path(__file__).resolve().parent.parent / "openwrt/pon/base-files"


def stubs_win(shell):
    """Some builds of busybox (Ubuntu's) run their own dmesg and insmod, whatever PATH says."""
    if not shutil.which(shell[0]):
        return False
    with tempfile.TemporaryDirectory() as d:
        for name in "dmesg", "insmod":
            stub = pathlib.Path(d, name)
            stub.write_text("#!/bin/sh\necho stub\n")
            stub.chmod(0o755)
        r = subprocess.run(shell + ["-c", "dmesg; insmod /nonexistent"], text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, env={"PATH": f"{d}:{os.environ['PATH']}"})
    return r.stdout == "stub\nstub\n"


SHELL = next((s for s in (["busybox", "ash"], ["dash"]) if stubs_win(s)), None)
if not SHELL:
    sys.exit("needs a busybox that looks into PATH, or dash")
SERIAL = "ABCD01EF2345"

STUBS = {
    "insmod": 'echo "$*" >> @/insmod; [ ! -e @/broken ] || exit 1; mkdir -p @/sys/module/airoha_xpon',
    "rmmod": 'echo "rmmod $*" >> @/insmod; rmdir @/sys/module/airoha_xpon',
    "logger": 'echo "$*" >> @/log',
    "sleep": '[ ! -e @/klog.late ] || mv @/klog.late @/klog; [ "$1" != 120 ] || echo $$ > @/settling; exec /bin/sleep "$([ "$1" = 120 ] && echo 0.4 || echo 0)"',
    "sync": ":",
    "uci": "echo listen",
    "dmesg": "cat @/klog",
    "omcictl": f"""case "$*" in
"config get serial") echo "key: 1"; echo "value: {SERIAL}" ;;
status) printf 'state: 5\\nonu-id: 7\\n\\nidentity:\\n  serial: {SERIAL}\\n  password: hunter2\\n' ;;
esac""",
}

failed = 0


def check(what, good, detail=""):
    global failed
    print(("ok   " if good else "FAIL ") + what + ("" if good else f": {detail}"))
    failed += not good


class Board:
    def __init__(self, root):
        self.root = root
        for d in ("etc/hotplug.d", "bin", "proc", "sys/module"):
            (root / d).mkdir(parents=True)
        for f in ("etc/init.d/gpon", "etc/hotplug.d/platform/10-gpon", "usr/sbin/gpon-report"):
            text = (FILES / f).read_text()
            text = re.sub(r'(^|[ ="(\[])/(etc|sys|proc)/', rf"\1{root}/\2/", text, flags=re.M)
            (root / pathlib.Path(f).name).write_text(text)
        for name, body in STUBS.items():
            p = root / "bin" / name
            p.write_text("#!/bin/sh\n" + body.replace("@", str(root)) + "\n")
            p.chmod(0o755)
        self.tries = root / "etc/gpon/unfinished-boots"

    def sh(self, args, **env):
        env = {"PATH": f"{self.root}/bin:{os.environ['PATH']}", **env}
        return subprocess.run(SHELL + args, env=env, text=True, timeout=20,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def run(self, mode, function):
        """Calls a function of the init script; returns what insmod was given."""
        for f in ("insmod", "log"):
            (self.root / f).write_text("")
        self.out = self.sh(["-c", 'config_load() { :; }; config_get() { eval "$1=$MODE"; }; '
                            f". {self.root}/gpon; {function}"], MODE=mode)
        return (self.root / "insmod").read_text().strip()

    def reset(self):
        d = self.root / "sys/module/airoha_xpon"
        if d.exists():
            d.rmdir()

    def event(self, value):
        self.sh([str(self.root / "10-gpon")], GPON_EMERGENCY_STOP=value)

    def wait_settled(self):
        for _ in range(40):
            if not self.tries.exists():
                return True
            subprocess.run(["sleep", "0.1"])
        return False


def test_service(b):
    def told(what, mode, function, expected):
        got = b.run(mode, function)
        check(what, got == expected, f"expected {expected!r}, got {got!r}; {b.out.stdout}")

    listen, on = "airoha-xpon gpon_listen_only=1", "airoha-xpon gpon_listen_only=0"
    told("listens by default", "listen", "start", listen)
    told("a second start changes nothing", "on", "start", "")
    told("stop unloads it", "on", "stop", "rmmod airoha-xpon")
    told("registers when asked to", "on", "start", on)
    b.reset()
    told("an unknown mode only listens", "nonsense", "start", listen)
    b.reset()
    told("off loads nothing", "off", "start", "")

    b.event("1")
    told("stays disabled after a restart", "on", "start", on + " gpon_emergency_stop=1")
    b.reset()
    b.event("")
    told("other events change nothing", "listen", "start", listen + " gpon_emergency_stop=1")
    b.reset()
    b.event("0")
    b.event("0")
    told("starts again once allowed", "on", "start", on)
    kept = (FILES / "lib/upgrade/keep.d/gpon").read_text().strip()
    check("the state survives sysupgrade",
          f"STOPPED=$STATE/{pathlib.Path(kept).name}" in (FILES / "etc/init.d/gpon").read_text()
          and kept in (FILES / "etc/hotplug.d/platform/10-gpon").read_text(), kept)

    for n in (1, 2, 3):
        b.reset()
        told(f"boot {n} starts it", "on", "boot", on)
        check("  and counts it", b.tries.exists() and b.tries.read_text().strip() == str(n))
        b.wait_settled()
        b.tries.write_text(f"{n}\n")    # as if the power had gone before
    b.reset()
    told("boot 4 leaves it out", "on", "boot", "")
    check("  and says so", "not started: the last 3 boots" in (b.root / "log").read_text())
    told("boot 5 tries again", "on", "boot", on)
    check("a boot that settles counts from zero", b.wait_settled())
    b.tries.write_text("garbage\n")
    b.reset()
    told("a damaged counter does not matter", "on", "boot", on)
    b.wait_settled()
    b.reset()
    (b.root / "broken").touch()
    b.run("on", "start")
    check("a driver that does not load is an error", b.out.returncode == 1, b.out.returncode)


def test_report(b):
    dev = b.root / "sys/bus/platform/devices/1fb60000.xmac"
    xpon = b.root / "sys/class/xpon/xpon0"
    dev.mkdir(parents=True)
    xpon.mkdir(parents=True)
    (dev / "gpon_ploam_rx").write_text("messages=41 dropped=0 types=0x100042\n")
    (dev / "gpon_bip").write_text("active=1 session=2 total=7 session_total=3\n")
    (xpon / "state").write_text("operational\n")
    # What a vGP-42X6V1 without a fibre showed.
    eth = b.root / "sys/bus/platform/devices/1fb50000.ethernet/net/eth1"
    (eth / "statistics").mkdir(parents=True)
    (eth / "operstate").write_text("down\n")
    (eth / "carrier").mkdir()  # reading fails as long as the interface is down
    diag = b.root / "sys/kernel/debug/0-0070/diag"
    diag.parent.mkdir(parents=True)
    diag.write_text("ddmi rx_pwr: 0x0001\nready:       1 (tx_enabled=0 tx_fault=0)\nalarm:       0x0015\n")
    (b.root / "proc/interrupts").write_text(
        "           CPU0       CPU1\n"
        " 34:         12          3    GICv3  74 Level     xpon-mac\n")
    (b.root / "proc/uptime").write_text("77.1 1.0\n")
    (b.root / "klog").write_text(
        "[    1.0] phy: EN7523 PMA: 40 MHz crystal, NCPO 0x3e353f7c\n"
        "[    1.2] phy: EN7523 SCU configure: bootloader(ctrl0=0xdeadbeef,not decoded ctrl1=0x00000000 "
        "ssr3=0xe0002820 iomux=0x00000001) now(ssr3=0xe0000820)\n"
        "[    1.5] phy: xPON PHY wait: state=2 sta1=0x03080000 fw=1 changes=16\n"
        "[    2.0] xpon: GPON netdev link ready: serial=4142434401ef2345 01:ef:23:45 "
        "ABCD-01EF2345 from 02:11:22:33:44:55\n")
    out = b.sh([str(b.root / "gpon-report"), "0"])
    text = out.stdout
    check("the report ends well", out.returncode == 0, text)
    for s in ("40 MHz crystal", "state=2 sta1=0x03080000", "MAC +0, PHY +?", "PLOAM messages: +0 (messages=41", "bit errors: +0",
              "ssr3=0xe0002820", "alarm bits:  tx-power-low tx-bias-low rx-power-low", "-> normal with the laser off",
              "eth1: carrier=down", "state=operational", "state: 5", "<MAC>", "<SERIAL>", "== kernel"):
        check(f"the report has {s!r}", s in text, text)
    for s in (SERIAL, "01ef2345", "01:ef:23:45", "hunter2", "02:11:22", "41424344"):
        check(f"the report hides {s!r}", s.lower() not in text.lower(), text)
    diag.write_text("alarm:       0x0410\n")
    (b.root / "klog.late").write_text("[    9.0] phy: xPON PHY wait: state=6 late\n")
    text = b.sh([str(b.root / "gpon-report"), "0"]).stdout
    check("a laser fault is named and not called normal",
          "rx-power-low tx-fault" in text and "-> normal" not in text, text)
    check("the receiver line is from the end of the wait", "state=6 late" in text, text)
    check("a bad argument is refused", b.sh([str(b.root / "gpon-report"), "x"]).returncode == 2)


with tempfile.TemporaryDirectory(prefix="gpon-service-") as tmp:
    board = Board(pathlib.Path(tmp).resolve())
    test_service(board)
    test_report(board)
sys.exit(failed != 0)
