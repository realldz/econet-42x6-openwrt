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
status) printf 'state: 5\\nonu-id: 7\\nbosa-rx-power-nw: 4000\\n\\nidentity:\\n  serial: {SERIAL}\\n  password: hunter2\\n' ;;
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
        for f in ("etc/init.d/gpon", "etc/hotplug.d/platform/10-gpon", "usr/sbin/gpon-report", "usr/sbin/gpon-test"):
            text = (FILES / f).read_text()
            text = re.sub(r'(^|[\t ="(\[])/(etc|sys|proc|tmp)/', rf"\1{root}/\2/", text, flags=re.M)
            text = text.replace(f"{root}/proc/$$", "/proc/$$")        # its own processes are real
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

    # the register for extended bursts
    (b.root / "broken").unlink()
    param = b.root / "sys/module/phy_airoha_xpon/parameters/en7523_allow_ext_preamble"
    tries = b.root / "etc/gpon/extended-burst-tries"
    param.parent.mkdir(parents=True)

    def burst(mode, before="1", function="start"):
        b.reset()
        param.write_text(before + "\n")
        b.run(mode, function)
        return param.read_text().strip()

    def settled():
        for _ in range(40):
            if not tries.exists():
                return True
            subprocess.run(["sleep", "0.1"])
        return False
    check("listening never touches the register", burst("listen") == "0" and not tries.exists())
    check("an unknown mode does not either", burst("nonsense") == "0")
    check("sending uses it", burst("on", "0") == "1" and tries.read_text().split()[0] == "1")
    check("  and a start that lives is forgotten", settled())
    tries.write_text("1\n")
    check("one hang: tried again", burst("on") == "1" and tries.read_text().split()[0] == "2")
    settled()
    tries.write_text("2\n")
    check("two hangs: left alone", burst("on") == "0" and tries.read_text().strip() == "2")
    check("  and says so", "extended bursts are off" in (b.root / "log").read_text())
    tries.write_text("1\n")
    param.write_text("Y\n")
    b.run("on", "shutdown")
    check("an orderly reboot is no hang", not tries.exists())
    tries.write_text("1\n")
    param.write_text("Y\n")
    b.run("on", "stop")
    check("an orderly stop is no hang", not tries.exists(), b.out.stderr)
    burst("on", "0")
    tries.write_text("1 later\n")
    check("an older start leaves the mark of a newer one", not settled())
    tries.unlink()
    shutil.rmtree(b.root / "sys/module/phy_airoha_xpon")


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
              "ssr3=0xe0002820", "alarm bits:  tx-power-low tx-bias-low rx-power-low", "-> our laser is off", "-> no light from the OLT",
              "eth1: carrier=down", "state=operational", "state: 5", "<MAC>", "<SERIAL>", "== kernel"):
        check(f"the report has {s!r}", s in text, text)
    for s in (SERIAL, "01ef2345", "01:ef:23:45", "hunter2", "02:11:22", "41424344"):
        check(f"the report hides {s!r}", s.lower() not in text.lower(), text)
    diag.write_text("alarm:       0x0410\n")
    (b.root / "klog.late").write_text("[    9.0] phy: xPON PHY wait: state=6 late\n")
    text = b.sh([str(b.root / "gpon-report"), "0"]).stdout
    check("a laser fault is named and not called normal",
          "rx-power-low tx-fault" in text and "laser is off" not in text, text)
    check("the receiver line is from the end of the wait", "state=6 late" in text, text)
    # What a vGP-42X6V1 with a fibre showed (Preview 3), and what it could not say yet.
    diag.write_text("ddmi rx_pwr: 0x0028\nready:       1 (tx_enabled=0 tx_fault=0 i2c_failed=0)\nalarm:       0x0005\n")
    (dev / "gpon_ploam_rx").write_text("messages=204 dropped=0 types=0x100002 fifo_errors=0\n")
    (dev / "gpon_bip").write_text("active=0 session=0 total=0 session_total=0\n")
    (dev / "gpon_discovery").write_text("type=0x01 count=102 content=200000aaab5983200102\n"
                                        "type=0x14 count=102 content=60380000000000000000\n")
    phy = b.root / "sys/bus/platform/devices/1faf0000.phy"
    phy.mkdir()
    (phy / "rx_link").write_text("ready=1 ready_count=3 lost_count=2 restarts=5 seconds=61\n")
    text = b.sh([str(b.root / "gpon-report"), "0"]).stdout
    for t in ("our laser is off\n", "message types so far: Upstream_Overhead Extended_Burst_Length\n", "light from the OLT: -23.98 dBm",
              "guard=32 bits, preamble type 1=0 type 2=0 bits, pattern=0xaa, delimiter=0xab5983, pre-assigned delay=258",
              "preamble type 3 in O3/O4=96 O5=56 bytes", "+0 says nothing here", "ready_count=3 lost_count=2",
              "normal for a VLAN or PPPoE interface"):
        check(f"with a fibre the report has {t!r}", t in text, text)
    check("light on the fibre is not called dark", "no light" not in text, text)
    check("a bad argument is refused", b.sh([str(b.root / "gpon-report"), "x"]).returncode == 2)


def test_kit(b):
    """gpon-test: when it may switch the laser on, and that it always switches it off again."""
    root = b.root
    dev, phy = (root / "sys/bus/platform/devices" / d for d in ("1fb60000.xmac", "1faf0000.phy"))
    params = [root / "sys/module" / p for p in ("airoha_xpon/parameters/gpon_listen_only",
                                                "phy_airoha_xpon/parameters/en7523_allow_ext_preamble")]
    for d in (dev, phy, root / "tmp/sysinfo", root / "sys/kernel/debug/0-0070", *(p.parent for p in params)):
        d.mkdir(parents=True, exist_ok=True)
    calls, st = root / "calls", root / "state"
    alarm = root / "sys/kernel/debug/0-0070/diag"
    # The service: laser on or off follows from the mode, which only lives in "staged".
    (root / "etc/init.d").mkdir(exist_ok=True)
    svc = root / "etc/init.d/gpon"
    svc.write_text(f"""#!/bin/sh
echo "$1 $(uci -q get gpon.main.mode)" >> {calls}
case "$1" in
stop) [ -e {root}/stuck ] || rm -rf {root}/sys/module/airoha_xpon ;;
*) mkdir -p {root}/sys/module/airoha_xpon/parameters
   m=$(uci -q get gpon.main.mode); [ "$m" = on ] && echo N || echo Y
   [ "$m" = on ] && [ -s {root}/on ] && sh {root}/on ;;
esac > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only 2>/dev/null
exit 0
""")
    svc.chmod(0o755)
    stub = lambda n, t: ((root / "bin" / n).write_text("#!/bin/sh\n" + t), (root / "bin" / n).chmod(0o755))
    stub("uci", f"""[ "$1" != -q ] || shift
case "$*" in
"get gpon.main.mode") cat {root}/staged 2>/dev/null || echo listen ;;
"set gpon.main.mode=on") echo on > {root}/staged ;;
"revert gpon") rm -f {root}/staged ;;
"commit gpon") echo COMMIT >> {calls} ;;
"get gpon.main.extended_burst") [ -s {root}/noext ] && echo 0 ;;
esac""")
    stub("omcictl", f"""case "$*" in
"config get serial") echo "key: 1"; echo "value: {SERIAL}" ;;
status) cat {st}; printf '\\nidentity:\\n  serial: {SERIAL}\\n' ;; esac""")
    # a second of the script is 10 ms; the message counter runs
    stub("sleep", f"""n=$(cat {root}/n 2>/dev/null || echo 0); n=$((n + $1)); echo $n > {root}/n
echo "messages=$n dropped=0 types=0x100002 fifo_errors=0" > {dev}/gpon_ploam_rx
[ ! -s {root}/tick ] || . {root}/tick
exec /bin/sleep 0.01""")

    def status(state=7, temp=45000):
        st.write_text(f"state: {state}\nonu-id: 3\nbosa-rx-power-nw: 4000\nbosa-tx-power-nw: 0\nbosa-bias-ua: 0\n"
                      f"bosa-temperature-mc: {temp}\nmib-objects: 9\n")

    def front(alarm_bits="0x0005", bob="valid", tx=0):
        alarm.write_text(f"silicon rev: 2\nready:       1 (tx_enabled={tx} tx_fault=0 i2c_failed=0 i2c_errors=0)\n"
                         f"alarm:       {alarm_bits}\nbob:         {bob}, 512 bytes, source format big\n")

    def fresh(done=("check", "rx", "meter", "register")):
        shutil.rmtree(root / "etc/gpon/test", ignore_errors=True)
        for f in ("staged", "on", "tick", "stuck", "noext", "calls"):
            (root / f).unlink(missing_ok=True)
        calls.write_text("")
        params[0].parent.mkdir(parents=True, exist_ok=True)
        params[0].write_text("Y\n")
        params[1].write_text("0\n")
        (root / "klog").write_text("[    1.0] phy: EN7523 PMA: 25 MHz crystal, NCPO 0x63886595\n")
        (phy / "rx_link").write_text("ready=1 ready_count=1 lost_count=0 restarts=0 seconds=61\n")
        (dev / "gpon_ploam_rx").write_text("messages=1 dropped=0 types=0x100002 fifo_errors=0\n")
        (dev / "gpon_emergency_stop").write_text("0\n")
        (dev / "gpon_discovery").write_text("type=0x01 count=9 content=200000aaab5983200102\ntype=0x14 count=9 content=1810\n")
        (root / "tmp/sysinfo/board_name").write_text("econet,vgp-42x6v1\n")
        (root / "etc/openwrt_release").write_text("DISTRIB_REVISION='r1'\n")
        status()
        front()
        kit("nothing")
        for s in done:
            (root / f"etc/gpon/test/{s}.ok").write_text(b.sh(["-c", "echo \"r1, Linux $(uname -r) $(uname -v)\""]).stdout)

    def kit(*args, say="", tty=True, kill=None, wake=None):
        import pty
        import signal
        import time
        env = {"PATH": f"{root}/bin:{os.environ['PATH']}"}
        a, s = pty.openpty() if tty else (None, subprocess.DEVNULL)
        if say:
            os.write(a, say.encode())
        p = subprocess.Popen(SHELL + [str(root / "gpon-test"), *args], env=env, text=True, stdin=s,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        if kill:
            time.sleep(1)
            os.kill(p.pid, getattr(signal, kill))
        if kill == "SIGKILL":
            p.wait()        # or it stays a zombie
        for _ in range(600 if wake else 0):
            if wake():
                break
            time.sleep(0.05)
        if wake:
            os.kill(p.pid, signal.SIGCONT)
        out = p.communicate(timeout=60)[0]
        if tty:
            os.close(a)
            os.close(s)
        return p.returncode, out

    def went_on():
        return "restart on" in calls.read_text()

    def is_dark():
        c = calls.read_text()
        return not (root / "staged").exists() and "COMMIT" not in c and (not went_on() or c.strip().endswith("start listen"))
    YES = "I MAY SEND ON THIS OLT\nYES\n"

    fresh(done=())
    rc, out = kit("check")
    check("kit: check passes on a good board", rc == 0 and (root / "etc/gpon/test/check.ok").exists(), out)
    rc, out = kit("rx", "5")
    check("kit: rx passes with light and messages", rc == 0 and "PLOAM messages" in out and "-23.98 dBm" in out, out)
    check("kit: check says nothing about lost settings when there are none", "lost its settings" not in out, out)
    alarm.write_text(alarm.read_text() + "settings:    lost 2 times\n")
    rc, out = kit("check")
    check("kit: check reports a chip that lost its settings", rc == 0 and "lost its settings 2 times" in out, out)
    front("0x0015")
    alarm.write_text(alarm.read_text() + "raw receive: apd=0x00200131 (code 0x31 written) ovp=0x00000000 la=0x00050000\nrssi:        vref=576 v=704 current=0\n")
    rc, out = kit("rx", "5")
    check("kit: rx fails without light", rc == 1 and "no light from the OLT" in out, out)
    check("kit: and shows the receive side of the chip", "apd=0x00200131" in out and "vref=576" in out, out)
    # no light: the fibre, or an optical chip that was not set up? "bind" is a directory entry here
    drv, link = root / "sys/bus/i2c/drivers/en7571", phy / "rx_link"
    (drv / "0-0070").mkdir(parents=True, exist_ok=True)
    dark_link = "ready=0 ready_count=0 lost_count=0 restarts=90 seconds=0\n"
    for comes_back in (False, True):
        fresh(done=("check",))
        link.write_text(dark_link)
        front("0x0015")
        for f in ("bind", "unbind"):
            (drv / f).unlink(missing_ok=True)
        (root / "tick").write_text(f"[ ! -s {drv}/bind ] || echo ready=1 ready_count=1 lost_count=0 > {link}\n" if comes_back else "\n")
        rc, out = kit("rx", "5")
        done = (drv / "unbind").exists() and (drv / "bind").exists()
        check(f"kit: nolight, the light {'comes back: the driver' if comes_back else 'stays away: the fibre'}",
              rc == 1 and done and ("fault in our driver" in out) == comes_back and ("still no light" in out) != comes_back, out)
        c = calls.read_text().split("\n")
        check("kit: nolight takes the driver out first and only listens", c[:2] == ["stop listen", "start listen"] and is_dark(), str(c))
    fresh(done=("check",))
    link.write_text(dark_link)
    rc, out = kit("nolight")
    check("kit: nolight, light without a lock is not called a loose plug", "there is light, but" in out and "still no light" not in out, out)
    fresh(done=("check",))
    (drv / "unbind").unlink()
    rc, out = kit("nolight")
    check("kit: nolight leaves a locked receiver alone", rc == 0 and not (drv / "unbind").exists() and not calls.read_text(), out)
    fresh(done=("check",))
    link.write_text(dark_link)
    params[0].write_text("N\n")
    rc, out = kit("nolight")
    check("kit: nolight not while sending is allowed", rc == 1 and not (drv / "unbind").exists() and not calls.read_text(), out)
    fresh(done=("check",))
    front()
    (root / "tmp/sysinfo/board_name").write_text("vnpt,gw040-ns\n")
    rc, out = kit("check")
    check("kit: another board is refused", rc == 1 and "only" in out, out)

    for miss in ("rx", "meter", "register"):
        fresh(done={"check", "rx", "meter", "register"} - {miss})
        rc, out = kit("tx", "10", say=YES)
        check(f"kit: no light without {miss}", rc == 1 and not went_on() and f"gpon-test {miss}" in out, out)
    fresh()
    (root / "etc/gpon/test/rx.ok").write_text("r0, another image\n")
    rc, out = kit("tx", "10", say=YES)
    check("kit: results of another image do not count", rc == 1 and not went_on(), out)
    for what, answer in (("a wrong answer", "yes\nYES\n"), ("half an answer", "I MAY SEND ON THIS OLT\nno\n")):
        fresh()
        rc, out = kit("tx", "10", say=answer)
        check(f"kit: no light after {what}", rc == 1 and not went_on(), out)
    fresh()
    rc, out = kit("tx", "10", tty=False)
    check("kit: no light without a terminal", rc == 1 and not went_on(), out)
    fresh()
    front(bob="not loaded")
    rc, out = kit("tx", "10", say=YES)
    check("kit: no light without a calibration", rc == 1 and not went_on(), out)
    fresh()
    rc, out = kit("tx", "9999", say=YES)
    check("kit: no light for hours", rc == 1 and not went_on(), out)

    fresh()
    (root / "on").write_text(f"sed -i 's/^state: 7/state: 5/' {st}\n")
    rc, out = kit("tx", "20", say=YES)
    check("kit: tx reaches O5, then dark", rc == 0 and went_on() and is_dark() and "O5 reached" in out, out + calls.read_text())
    fresh()
    (root / "on").write_text(f"sed -i 's/^state: 7/state: 3/' {st}\n")
    rc, out = kit("tx", "20", say=YES)
    check("kit: stuck in O3, then dark, with a hint", rc == 1 and is_dark() and "does not hear us" in out, out)
    for what, bits in (("transmitter fault", 10), ("light outside a burst", 11), ("too hot", 9), ("laser current too high", 3)):
        fresh()
        (root / "tick").write_text(f"[ ! -e {root}/staged ] || sed -i 's/^alarm.*/alarm:       0x{1 << bits:04x}/' {alarm}\n")
        rc, out = kit("tx", "600", say=YES)
        check(f"kit: {what} ends it at once", rc in (1, 130) and went_on() and is_dark() and what in out and "no O5" not in out, out)
    fresh()
    (root / "on").write_text(f"rm {alarm}\n")
    rc, out = kit("tx", "600", say=YES)
    check("kit: a silent front end ends it at once", rc in (1, 130) and is_dark() and "does not answer" in out, out)
    # the laser goes off first, then the report is written
    fresh()
    (root / "tick").write_text(f"[ ! -e {root}/staged ] || sed -i 's/^alarm.*/alarm:       0x0400/' {alarm}\n")
    stub("gpon-report", f"[ ! -e {root}/staged ] || echo LIT >> {calls}; echo report")
    rc, out = kit("tx", "600", say=YES)
    check("kit: no light while the report of a fault is written", rc in (1, 130) and is_dark() and "LIT" not in calls.read_text(), calls.read_text())
    check("kit: and the state at that moment is kept", "0x0400" in (root / "etc/gpon/test/last-light").read_text())
    # the script hangs somewhere: its guard sees the fault, the end of the time, a kill
    for what, tick in (("fault", f"[ ! -e {root}/staged ] || sed -i 's/^alarm.*/alarm:       0x0400/' {alarm}"), ("end of the time", "")):
        fresh()
        (root / "on").write_text(f"kill -STOP $(cat {root}/tmp/gpon-test.light)\n{tick}\n")
        rc, out = kit("tx", "10", say=YES, wake=lambda: "start listen" in calls.read_text())
        check(f"kit: {what} while the script hangs", went_on() and is_dark() and f"laser off: {'transmitter fault' if tick else 'still on after 70 s'}" in out, f"{rc} {out} {calls.read_text()}")
    fresh()
    rc, out = kit("tx", "600", say=YES, kill="SIGKILL")
    check("kit: SIGKILL leaves it dark too", rc == -9 and went_on() and is_dark(), f"{rc} {out} {calls.read_text()}")
    for sig in ("SIGTERM", "SIGHUP", "SIGINT"):
        fresh()
        rc, out = kit("tx", "600", say=YES, kill=sig)
        check(f"kit: {sig} leaves it dark", went_on() and is_dark() and rc != 0, f"{rc} {out} {calls.read_text()}")
    fresh()
    (root / "stuck").touch()
    rc, out = kit("tx", "10", say=YES)
    check("kit: a driver that stays is not called dark", rc == 1 and "PULL THE FIBRE" in out and "laser is off again" not in out, out)

    fresh(done=("check", "rx"))
    rc, out = kit("meter", say="LO\n-60\nLO\nLO\nLO\n")
    check("kit: meter, dark", rc == 0 and "dark in all" in out, out)
    rc, out = kit("meter", say="LO\n2.1\nLO\nLO\nLO\n")
    check("kit: meter, light", rc == 1 and "Do not connect" in out, out)
    fresh(done=("check", "rx"))
    rc, out = kit("meter", say="LO\n\nLO\nLO\nLO\n")
    check("kit: meter, one not measured", "tx will refuse" in out and not (root / "etc/gpon/test/meter.ok").exists(), out)

    fresh(done=("check", "rx"))
    (root / "etc/gpon/test/log").write_text(f"serial {SERIAL} 02:11:22:33:44:55\n")
    b.sh(["-c", f"cp {root}/gpon-report {root}/bin/gpon-report; chmod 755 {root}/bin/gpon-report"])
    rc, out = kit("export")
    text = subprocess.run(["tar", "-xzOf", root / "tmp/gpon-test-result.tar.gz"], text=True, stdout=subprocess.PIPE).stdout
    check("kit: the archive has the log and the report", "<SERIAL>" in text and "== S4" in text, out + text)
    check("kit: and names nobody", SERIAL not in text and "02:11:22" not in text, text)

    # --- gpon-test register hardening & negative controls ---
    # Stub insmod so we can control whether a fresh PHY ready line appears in dmesg.
    def reg_setup(stale_hw=True, new_line=None, hang_stage=None, same_boot=True, tx_en=0, uci_ext="1", mod_fail=False):
        fresh(done=("check", "rx"))
        front(tx=tx_en)
        (root / "proc/sys/kernel/random").mkdir(parents=True, exist_ok=True)
        (root / "proc/sys/kernel/random/boot_id").write_text("boot-current\n")
        (root / "klog").write_text(
            "[    1.0] phy: EN7523 PMA: 25 MHz crystal, NCPO 0x63886595\n"
            + ("[    5.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x0000cafe)\n" if stale_hw else "")
        )
        (root / "new_klog").write_text(new_line + "\n" if new_line else "")
        (root / "mod_fail").unlink(missing_ok=True)
        if mod_fail:
            (root / "mod_fail").touch()
        stub("insmod", f"""echo "$*" >> {calls}
[ ! -e {root}/mod_fail ] || exit 1
mkdir -p {root}/sys/module/airoha_xpon/parameters
case "$*" in *gpon_listen_only=1*) echo Y ;; *) echo N ;; esac > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only
[ ! -s {root}/new_klog ] || cat {root}/new_klog >> {root}/klog
""")
        stub("uci", f"""[ "$1" != -q ] || shift
case "$*" in
"get gpon.main.mode") cat {root}/staged 2>/dev/null || echo listen ;;
"get gpon.main.extended_burst") echo {uci_ext} ;;
"set gpon.main.extended_burst="*) echo "$*" >> {root}/uci_writes ;;
"commit gpon") echo COMMIT >> {root}/uci_writes ;;
"revert gpon") rm -f {root}/staged ;;
esac""")
        (root / "uci_writes").unlink(missing_ok=True)
        if hang_stage:
            img = b.sh(["-c", 'echo "r1, Linux $(uname -r) $(uname -v)"']).stdout.strip()
            bid = "boot-current" if same_boot else "boot-previous"
            (root / "etc/gpon/test/register.try").write_text(f"image={img}\nboot_id={bid}\nstage={hang_stage}\n")

    # 1. Negative control: stale HW(0x0000cafe) in dmesg MUST NOT pass when current insmod emits no new line
    reg_setup(stale_hw=True, new_line=None)
    rc, out = kit("register", say="YES\n")
    check("kit: register rejects stale dmesg", "0x0000cafe" not in out and "UNKNOWN" in out and "timed out" in out
          and params[1].read_text().strip() == "0" and not (root / "etc/gpon/test/register.ok").exists()
          and not (root / "etc/gpon/test/register.try").exists(), out)

    # 2. Positive control: fresh HW(0x00051018) emitted after insmod passes & cleans up
    reg_setup(stale_hw=True, new_line="[   10.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00051018)")
    rc, out = kit("register", say="YES\n")
    check("kit: register accepts fresh run line", rc == 0 and "0x00051018" in out and "PASS" in out
          and params[1].read_text().strip() == "0" and (root / "etc/gpon/test/register.ok").exists()
          and not (root / "etc/gpon/test/register.try").exists(), out)

    # 3. SKIPPED line reports UNKNOWN, never PASS
    reg_setup(stale_hw=True, new_line="[   10.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/SKIPPED(0x00000000)")
    rc, out = kit("register", say="YES\n")
    check("kit: register reports SKIPPED as UNKNOWN", "UNKNOWN" in out and "skipped in this run" in out
          and not (root / "etc/gpon/test/register.ok").exists(), out)

    # 4. Same-boot interrupted register.try is NOT reported as hang & does NOT rewrite uci
    reg_setup(stale_hw=False, new_line="[   10.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00051018)",
              hang_stage="mmio", same_boot=True)
    rc, out = kit("register", say="YES\n")
    check("kit: same-boot interrupted register.try does not claim hang or change uci",
          "interrupted" in out and "hard hang" not in out and not (root / "uci_writes").exists()
          and not (root / "etc/gpon/test/register.hang").exists(), out)

    # 5. Different-boot mmio register.try marks suspected MMIO hard hang, refuses auto-retry, leaves uci intact
    reg_setup(stale_hw=False, new_line="[   10.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00051018)",
              hang_stage="mmio", same_boot=False)
    rc, out = kit("register", say="YES\n")
    check("kit: cross-boot mmio marks suspected hang & leaves uci unchanged",
          rc == 1 and "suspected MMIO hard hang" in out and (root / "etc/gpon/test/register.hang").exists()
          and not (root / "uci_writes").exists(), out)
    rc2, out2 = kit("register", say="YES\n")
    check("kit: subsequent register refuses auto-retry after suspected hang",
          rc2 == 1 and "refusing auto-retry" in out2 and not (root / "uci_writes").exists(), out2)

    # 6. Different-boot arming register.try does NOT accuse MMIO hang
    reg_setup(stale_hw=False, new_line="[   10.0] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00051018)",
              hang_stage="arming", same_boot=False)
    rc, out = kit("register", say="YES\n")
    check("kit: cross-boot arming does not accuse MMIO hang",
          "before MMIO stage" in out and not (root / "etc/gpon/test/register.hang").exists()
          and not (root / "uci_writes").exists(), out)

    # 7. tx_enabled=1 refuses register test immediately
    reg_setup(stale_hw=False, tx_en=1)
    rc, out = kit("register", say="YES\n")
    check("kit: register refuses when tx_enabled!=0", rc == 1 and "transmitter not off" in out
          and params[1].read_text().strip() == "0", out)

    # 8. SIGTERM during register wait resets PAR=0, removes register.try, leaves listen-only
    reg_setup(stale_hw=False, new_line=None)
    stub("sleep", "exec /bin/sleep 0.5")
    rc, out = kit("register", say="YES\n", kill="SIGTERM")
    check("kit: SIGTERM during register resets PAR=0 & cleans register.try",
          rc != 0 and params[1].read_text().strip() == "0" and not (root / "etc/gpon/test/register.try").exists(), out)

    # 9. Failed insmod cleans up PAR=0 and register.try and fails cleanly
    reg_setup(stale_hw=False, mod_fail=True)
    rc, out = kit("register", say="YES\n")
    check("kit: insmod failure cleans up PAR=0 & register.try",
          rc == 1 and "insmod airoha-xpon gpon_listen_only=1 failed" in out
          and params[1].read_text().strip() == "0" and not (root / "etc/gpon/test/register.try").exists(), out)

    # 10. Ring-buffer wrap: old lines dropped, anchor evicted, fresh HW(0x0005beef) STILL detected
    reg_setup(stale_hw=True)
    stub("insmod", f"""echo "$*" >> {calls}
mkdir -p {root}/sys/module/airoha_xpon/parameters
echo Y > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only
cat > {root}/klog <<'EOK'
[    9.000001] noise-after-wrap
[   10.000002] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x0005beef)
EOK
""")
    rc, out = kit("register", say="YES\n")
    check("kit: register survives dmesg ring-buffer wrap", rc == 0 and "0x0005beef" in out and "PASS" in out, out)

    # 11. Same-microsecond concurrent logging: old HW(0x0000cafe) at 5.000001 ignored, new HW(0x00051234) at 5.000001 accepted
    reg_setup(stale_hw=False)
    (root / "klog").write_text(
        "[    5.000001] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x0000cafe)\n"
    )
    stub("insmod", f"""echo "$*" >> {calls}
mkdir -p {root}/sys/module/airoha_xpon/parameters
echo Y > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only
echo "[    5.000001] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00051234)" >> {root}/klog
""")
    rc, out = kit("register", say="YES\n")
    check("kit: register handles same-microsecond concurrent logging",
          rc == 0 and "0x00051234" in out and "0x0000cafe" not in out, out)

    # 12. Truncated dmesg with no new HW line still rejects cleanly (UNKNOWN)
    reg_setup(stale_hw=True)
    stub("insmod", f"""echo "$*" >> {calls}
mkdir -p {root}/sys/module/airoha_xpon/parameters
echo Y > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only
echo "[   12.000000] unrelated noise only" > {root}/klog
""")
    rc, out = kit("register", say="YES\n")
    check("kit: register handles truncated dmesg without false PASS",
          "UNKNOWN" in out and "0x0000cafe" not in out and not (root / "etc/gpon/test/register.ok").exists(), out)

    # 13. Same-microsecond truncation (only unrelated line after wrap) with stale HW line absent -> UNKNOWN
    reg_setup(stale_hw=False)
    (root / "klog").write_text("[10000.000001] old line\n")
    stub("insmod", f"""echo "$*" >> {calls}
mkdir -p {root}/sys/module/airoha_xpon/parameters
echo Y > {root}/sys/module/airoha_xpon/parameters/gpon_listen_only
echo "[10000.000002] airoha-xpon-phy 1faf0000.phy: xPON PHY ready: soc=EN7523 gpon=0/0/HW(0x00059999)" >> {root}/klog
""")
    rc, out = kit("register", say="YES\n")
    check("kit: register integer usec comparison works at large uptime",
          rc == 0 and "0x00059999" in out, out)


with tempfile.TemporaryDirectory(prefix="gpon-service-") as tmp:
    board = Board(pathlib.Path(tmp).resolve())
    test_service(board)
    test_report(board)
    test_kit(board)
sys.exit(failed != 0)
