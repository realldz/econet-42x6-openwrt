#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""The life of a unit, with a complete image in the EN7523 QEMU model.

usage: check_image.py --qemu QEMU --image SYSUPGRADE.bin --work DIR [--old OLDER.bin]
                      [--ram INITRAMFS.bin] [--olt-sim DIR] [SCENARIO...]

Scenarios run side by side (-j), each on its own copy of a flash that has seen its first
boots. --olt-sim: directory of the twin's olt_sim.py, whose PPPoE server the traffic part
uses. MODEL-TESTED only: nothing here says what silicon does.
"""
import argparse, hashlib, os, re, struct, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import vgp_twin as T
from vgp_twin import Vm, GEM, VLAN, MC_GEM, MC_VLAN, TV_GEM, MGMT_GEM, MGMT_VLAN, SERVICE

ap = argparse.ArgumentParser()
ap.add_argument("--qemu", required=True); ap.add_argument("--image", required=True); ap.add_argument("--work", required=True)
ap.add_argument("--old"); ap.add_argument("--ram"); ap.add_argument("--olt-sim"); ap.add_argument("-j", type=int, default=4); ap.add_argument("scenario", nargs="*")
a = ap.parse_args(); W = os.path.abspath(a.work); os.makedirs(W, exist_ok=True)


class Fail(Exception): pass


class Case:
    def __init__(self, name): self.name, self.bad, self.n, self.notes = name, [], 0, []
    def ok(self, cond, what):
        self.n += 1
        if not cond: self.bad.append(what)
        return cond
    def need(self, cond, what):
        if not self.ok(cond, what): raise Fail
    def note(self, s): self.notes.append(s)

    def flash(self, change=None):
        d = f"{W}/{self.name}"; os.makedirs(d, exist_ok=True)
        for f in ("nand", "cow"): subprocess.run(["cp", "--sparse=always", f"{W}/base/{f}", d], check=True)
        if change:
            with open(d + "/nand", "r+b") as f: change(f)
        return d

    def vm(self, d, src=None, tag="", light=True, **kw):
        ac = None
        if a.olt_sim:
            if a.olt_sim not in sys.path: sys.path.insert(0, a.olt_sim)
            from olt_sim import MiniPppoeAC
            ac = MiniPppoeAC(gem_id=GEM)
        v = Vm(d, src or W + "/new", a.qemu, f"{W}/{self.name}{tag}.log", ac=ac, **kw)
        try:
            if light: v.olt.fibre = True
            self.need(v.boot(), "no shell")
        except BaseException: v.stop(); raise
        return v

    def healthy(self, v):
        log = v.full(); self.ok(not re.search(T.ALARMS, log), "kernel: " + "; ".join(sorted(set(re.findall(T.ALARMS, log)))[:3])); return log


def mode(v, m): v.sh(f"uci set gpon.main.mode={m}; uci commit gpon; /etc/init.d/gpon restart", 40)
def up(c, v, what, t=25):
    t0 = time.time(); r = v.olt.wait(lambda o: o.state == "oper" and o.omci_at == len(o.service), t)
    c.need(r, f"{what}: not in service ({v.olt.state}, {v.olt.dark}, OMCI {v.olt.omci_at}); " + ("" if r else str(re.findall(r"gpon: (.*)", v.sh("logread | grep gpon:"))[-3:]))); return time.time() - t0
def loaded(v): return v.val("[ -d /sys/module/airoha_xpon ] && echo yes || echo no") == "yes"
def msgs(v): return int(v.val("sed -n 's/^messages=\\([0-9]*\\).*/\\1/p' /sys/bus/platform/devices/1fb60000.xmac/gpon_ploam_rx") or 0)


def listen(c):
    v = c.vm(c.flash())
    try:
        c.ok(v.wait_state(7), "not in O7"); m = msgs(v); time.sleep(3)
        c.ok(msgs(v) > m, "no PLOAM message arrives"); c.ok(not v.olt.ploamu, "something was sent")
        rep = v.sh("gpon-report 5", 60); c.ok("the MAC receives the OLT" in rep, "gpon-report: " + rep[-300:])
        c.ok("== S1 crystal\n  [" in rep, "the start is gone from the kernel log")
        log = c.healthy(v); n = len(re.findall(r"airoha-xpon|xpon-phy", log)); c.note(f"{n} driver lines in the kernel log")
        for what, t in (("report", rep), ("kernel log", log)):
            c.ok(not re.search(r"SIMX00C0FFEE|c0ffee|53494d58", t, re.I), f"serial number in the {what}")
        c.ok("02:00:00:42" not in rep, "MAC address in the report")
        mode(v, "off"); c.ok(not loaded(v), "mode off: driver loaded"); mode(v, "listen"); time.sleep(3)
        c.ok(v.state() == "7", "listen again: not in O7"); c.ok(not v.olt.ploamu, "something was sent after restarts")
        # the driver by itself, with everything in place that sending needs
        r = v.sh("/etc/init.d/gpon stop; insmod airoha-xpon; echo RC=$?", 40); time.sleep(3)
        c.ok("RC=0" in r and v.state() == "7" and msgs(v) > 0, "plain insmod: " + r[-200:]); c.ok(not v.olt.ploamu, "a plain insmod sends")
        # the commands of docs/gpon-bringup.md, step S5
        r = v.sh("/etc/init.d/gpon stop; rmmod phy-airoha-xpon && insmod phy-airoha-xpon en7523_pma_ncpo=0 && insmod airoha-xpon; echo RC=$?", 40); time.sleep(3)
        c.ok("RC=0" in r, "commands of S5: " + r[-200:]); c.ok(v.state() == "7", "S5: not in O7")
        # negative control: without the PMA values of this board the model must not let anything through
        m = msgs(v); time.sleep(3); c.ok(msgs(v) == m, "the receiver works without the PMA values: this model proves nothing"); c.ok(not v.olt.ploamu, "something was sent in S5"); c.healthy(v)
    finally: v.stop()


def service(c):
    v = c.vm(c.flash())
    try:
        o = v.olt; mode(v, "on"); c.note(f"in service after {up(c, v, 'first time'):.1f} s")
        c.ok(o.results == [0] * len(SERVICE), f"OMCI results {o.results}"); c.ok(o.wait(lambda o: o.passwords, 3), "no answer to Request_Password")
        c.ok(v.wait_state(5, 3), "state"); v.sh("ip link set eth1 up"); time.sleep(1); c.ok(v.val("cat /sys/class/net/eth1/carrier") == "1", "no carrier")
        if a.olt_sim:
            r = v.sh("ip link add link eth1 name eth1.226 type vlan id 226; ip link set eth1.226 up; (pppd plugin pppoe.so eth1.226 user twin password twin noauth nodetach nodefaultroute "
                     "noipdefault lcp-echo-interval 0 maxfail 1 >/dev/null 2>&1 &); i=0; until ip -4 a | grep -q 100.64.226.2 || [ $i -ge 20 ]; do sleep 1; i=$((i+1)); done; "
                     "ping -c 10 -W 2 100.64.226.1 | tail -2", 60)
            c.ok(" 0% packet loss" in r, "PPPoE: " + r[-200:]); v.sh("killall pppd")
        b = v.val("sed -n 's/.*\\btotal=\\([0-9]*\\).*/\\1/p' /sys/bus/platform/devices/1fb60000.xmac/gpon_bip"); o.event(type="bip", count=5); time.sleep(2)
        n = v.val("sed -n 's/.*\\btotal=\\([0-9]*\\).*/\\1/p' /sys/bus/platform/devices/1fb60000.xmac/gpon_bip"); c.ok(int(n or 0) - int(b or 0) == 5, f"bit errors {b} -> {n}")
        for i in range(4):
            n = o.activations; o.light(False); c.ok(v.wait_state(1, 8), f"fibre out {i}: state {v.state()}"); c.ok(v.val("cat /sys/class/net/eth1/carrier") != "1", "carrier without light")
            o.light(True); t = up(c, v, f"fibre back {i}"); o.wait(lambda o: o.activations > n, 25); up(c, v, f"fibre back {i}")
        o.popup = True
        for ms in (30, 120, 400):
            o.light(False); time.sleep(ms / 1000); o.light(True); time.sleep(1); up(c, v, f"{ms} ms without light")
        o.popup = False; irq = lambda: sum(map(int, re.findall(r"\d+", (v.val("grep -i gasp /proc/interrupts | sed 's/^[^:]*://; s/ GIC.*//'") or "0"))))
        n = irq(); o.event(type="dying_gasp"); c.ok(o.wait(lambda o: any(k == 3 for _, k, _ in o.ploamu), 3), "no Dying_Gasp"); time.sleep(1); c.ok(irq() - n == 1, f"dying gasp: {irq() - n} interrupts")
        time.sleep(2); up(c, v, "after the dying gasp")
        for i in range(3):
            v.sh("/etc/init.d/gpon stop"); time.sleep(.3); n = len(o.ploamu); time.sleep(1.5); c.ok(len(o.ploamu) == n, "sent without a driver")
            k = o.activations; v.sh("/etc/init.d/gpon start"); o.wait(lambda o: o.activations > k, 25); up(c, v, f"driver loaded again {i}")
        c.healthy(v); c.note(f"{o.activations} activations")
    finally: v.stop()


JOIN = """ucode -l rtnl -e 'let r = rtnl.request(rtnl.const.%s, rtnl.const.NLM_F_REQUEST | rtnl.const.NLM_F_ACK%s, { family: 2, dev: "eth1", local: "239.0.0.%d", address: "239.0.0.%d", prefixlen: 32, flags: 0x400 }); print(rtnl.error() || "JOI" + "NED", "\\n")'"""


def kit(c):
    """gpon-test as an owner would use it: receiver, power meter, register, laser on, service, fibre."""
    v = c.vm(c.flash()); o = v.olt
    def run(what, t=60, *answers):
        r = v.sh("gpon-test " + "\n".join((what, *answers)), t); c.ok("[TIMEOUT]" not in r, f"{what}: no end"); return r
    def dark(what):
        time.sleep(3); n = len(o.ploamu); time.sleep(2)
        c.ok(len(o.ploamu) == n and v.state() == "7", f"still sends after {what}"); c.ok(v.val("uci get gpon.main.mode") == "listen", f"mode after {what}")
    YES = "I MAY SEND ON THIS OLT", "YES"
    try:
        r = run("tx 60", 30, *YES); c.ok("STOP" in r and not o.ploamu, "tx without the stages before it: " + r[-200:]); v.sh("")
        r = run("check"); c.ok("FAIL" not in r and "STOP" not in r, "check: " + r[-600:])
        r = run("rx 15"); c.ok("PLOAM messages" in r and "FAIL" not in r, "rx: " + r[-600:])
        r = run("meter", 30, *["LO"] * 5); c.ok("dark in all" in r, "meter: " + r[-300:])
        r = run("register", 60, "YES"); c.ok("read in current run" in r and "PASS" in r, "register: " + r[-300:]); c.ok(not o.ploamu, "something was sent before tx")
        r = run("tx 60", 20, "no"); c.ok("not confirmed" in r and not o.ploamu, "sent without a yes"); v.sh("")
        r = run("tx 60", 130, *YES); c.need("O5 reached" in r and "FAIL" not in r, "tx: " + r[-700:]); c.ok(o.ploamu, "nothing was sent: this proves nothing"); dark("tx")
        # every way a session can end with the laser on; the kill comes from outside, as from sshd or the OOM killer
        for how, sig in (("Ctrl-C", b"\x03"), ("Ctrl-Z, Ctrl-C", b"\x1a\x03"), ("SIGHUP", "HUP"), ("SIGKILL", "KILL")):
            n = o.activations; key = isinstance(sig, bytes)
            if not key: v.sh(f"(sleep 14; kill -{sig} $(pgrep -f 'gpon-test tx' | head -n 1)) &", 5)
            v.sh("gpon-test " + "\n".join(("tx 600", *YES)), 0.5)
            c.need(o.wait(lambda o: o.activations > n and o.state == "oper", 40), f"{how}: never sent, this proves nothing"); t = time.time()
            if key:
                for k in sig: os.write(v.m, bytes((k,))); time.sleep(1)
            c.ok(o.wait(lambda o: o.state != "oper", 25), f"{how}: still registered"); c.note(f"{how}: off after {time.time() - t:.0f} s"); time.sleep(6)
            r = v.sh(""); c.ok("held for 30 s" not in r, f"{how}: it went on to the end"); dark(how)
        r = v.sh("gpon-test reboot; gpon-test export", 60); c.ok("gpon-test-result.tar.gz" in r, "export: " + r[-300:])
        r = v.sh("tar -xzOf /tmp/gpon-test-result.tar.gz", 30); c.ok("O5 reached" in r and "== S4" in r, "the archive is not complete")
        c.ok(not re.search(r"SIMX00C0FFEE|c0ffee|53494d58|02:00:00:42", r, re.I), "the archive names the unit"); c.healthy(v)
    finally: v.stop()


def nolight(c):
    """gpon-test without light: a dark fibre is not blamed on the driver, a receiver that comes back is not blamed on the fibre."""
    v = c.vm(c.flash()); o = v.olt
    def run(what, t=150):
        r = v.sh("gpon-test " + what, t); c.ok("[TIMEOUT]" not in r, f"{what}: no end"); return r
    try:
        c.ok(v.wait_state(7), "not in O7"); r = run("check"); c.ok("FAIL" not in r and "STOP" not in r, "check: " + r[-400:])
        chip = "cat /sys/kernel/debug/*-0070/diag | grep -E 'apd_voltage|raw limiter|raw loop|^ready|^loop'"; good = v.sh(chip)
        r = run("nolight"); c.ok("nothing to look for" in r, "with light: " + r[-300:])
        o.light(False); time.sleep(3); r = run("rx 5")
        c.ok("RESULT" in r and "fault in our driver" not in r, "dark fibre: " + r[-600:]); c.ok("after " in r and "transmitter not off" not in r, "chip: " + r[-300:])
        o.light(True); time.sleep(8); m = msgs(v); time.sleep(3); c.ok(msgs(v) > m, "no reception after the chip was set up again"); c.ok(v.state() == "7", "not in O7")
        c.note("chip before: " + " ".join(good.split())[-230:]); c.note("chip after: " + " ".join(v.sh(chip).split())[-230:])
        # the light is there again exactly while the chip is set up: what a driver fault looks like
        o.light(False); time.sleep(3); start = len(v.buf)
        os.write(v.m, b"gpon-test nolight; echo EN'D'\n"); c.need(v.until("Do not touch the fibre", 60, start), "nolight does not start"); time.sleep(4); o.light(True)
        c.need(v.until("END", 120, start), "nolight: no end"); c.ok("fault in our driver" in v.text(start), "came back: " + v.text(start)[-500:])
        r = v.sh("gpon-test export > /dev/null; tar -tzf /tmp/gpon-test-result.tar.gz", 60); c.ok("nolight-before.report" in r and "nolight-after.report" in r, "archive: " + r[-300:])
        c.ok(not o.ploamu, f"sent {len(o.ploamu)} messages"); c.healthy(v)
        mode(v, "on"); up(c, v, "in service after all that")
    finally: v.stop()


def tv(c):
    """IPTV: only groups that the OLT allows and somebody watches come in, with the tag it wants."""
    def join(n): return v.sh(JOIN % ("RTM_NEWADDR", " | rtnl.const.NLM_F_CREATE", n, n))
    def leave(n): return v.sh(JOIN % ("RTM_DELADDR", "", n, n))
    def reports(since): return [(g, f) for g, f in v.olt.user[since:] if b"\x08\x00\x46" in f[12:20]]
    v = c.vm(c.flash())
    try:
        o = v.olt; o.service += T.TV; mode(v, "on"); up(c, v, "start"); c.ok(not any(o.results), f"OMCI results {o.results}")
        v.sh("ip link set eth1 up; ip addr add 10.9.9.2/24 dev eth1; nft insert rule inet fw4 input iifname eth1 ip protocol igmp accept")
        r = v.sh("""printf 'table netdev tv {\\n counter g1 {}\\n counter g2 {}\\n counter g50 {}\\n chain c { type filter hook ingress device eth1 priority 0;\\n ip daddr 239.0.0.1 counter name g1\\n ip daddr 239.0.0.2 counter name g2\\n ip daddr 239.0.0.50 counter name g50\\n }\\n}\\n' > /tmp/tv.nft; nft -f /tmp/tv.nft; echo RC=$?""")
        c.need("RC=0" in r, "nft: " + r[-300:])
        def play(vid=MC_VLAN):
            v.sh("nft reset counters table netdev tv >/dev/null")
            for i in range(20):
                for n in (1, 2, 50): o.down(MC_GEM, T.ethernet(b"\x01\0\x5e\0\0" + bytes([n]), vid, 0x800, T.ip4(17, bytes([10, 9, 9, 1]), T.group(n), struct.pack("!HHHH", 5000, 5000, 1008, 0) + bytes(1000), 5)))
                time.sleep(.01)
            time.sleep(1); return [int(x) for x in re.findall(r"packets (\d+)", v.sh("nft list counters table netdev tv"))]
        c.ok(play() == [0, 0, 0], "streams before anybody watches"); n = len(o.user)
        r = join(1) + join(50); c.need(r.count("JOINED") == 2, "join: " + r[-300:]); time.sleep(2)
        seen = reports(n); c.ok(any(T.group(1) in f for _, f in seen), "no report for the allowed group"); c.ok(not any(m[0] != 6 for _, f in seen for m in re.findall(rb"(.)..." + re.escape(T.group(50)), f, re.S)), "a report for a group that is not allowed")
        c.ok(all(f[12:14] == b"\x81\0" and struct.unpack("!H", f[14:16])[0] & 0xFFF == MC_VLAN for _, f in seen), "tag of the reports"); c.ok(all(g == TV_GEM for g, _ in seen), "GEM port of the reports")
        g = play(); c.ok(g == [20, 0, 0], f"watching group 1: {g}")
        o.light(False); v.wait_state(1, 8); o.light(True); o.wait(lambda o: o.activations > 1, 25); up(c, v, "fibre back"); n = len(o.user)
        o.down(MC_GEM, T.ethernet(b"\x01\0\x5e\0\0\x01", MC_VLAN, 0x800, T.ip4(2, bytes([10, 9, 9, 1]), bytes([224, 0, 0, 1]), bytes.fromhex("1114eeeb00000000"), 1))); time.sleep(4)
        c.ok(any(T.group(1) in f for _, f in reports(n)), "no answer to a query"); g = play(); c.ok(g == [20, 0, 0], f"after the fibre was out: {g}")
        leave(1); time.sleep(4); g = play(); c.ok(g == [0, 0, 0], f"nobody watches: {g}"); d = v.sh("cat /sys/bus/platform/devices/1fb60000.xmac/gpon_omci_drops"); c.note(" ".join(re.findall(r"\w+=\d+", d))); c.healthy(v)
    finally: v.stop()


def limit(c):
    """Rate limits both ways and a filter by address, set while the service runs; without them everything passes."""
    v = c.vm(c.flash()); peer, other = b"\x02\0\0\0\0\x77", b"\x02\0\0\0\0\x78"
    try:
        o = v.olt; mode(v, "on"); up(c, v, "start")
        v.sh("ip link set eth1 up; ip link add link eth1 name eth1.226 type vlan id 226; ip link set eth1.226 up; ip addr add 10.8.8.2/24 dev eth1.226")
        r = v.sh("printf 'table netdev lim {\\n counter in {}\\n chain c { type filter hook ingress device eth1 priority 0;\\n ether saddr 02:00:00:00:00:01 counter name in\\n }\\n}\\n' > /tmp/l.nft; nft -f /tmp/l.nft; echo RC=$?")
        c.need("RC=0" in r, "nft: " + r[-300:]); mac = bytes.fromhex(v.val("cat /sys/class/net/eth1/address").replace(":", ""))
        def send(addr, to, n=10):       # ten frames each; how many reach the OLT, and how many 10000 bytes/s could let through
            me = bytes([10, 8, 8, 2])     # an ARP request from there tells the box the address
            o.down(GEM, T.ethernet(b"\xff" * 6, VLAN, 0x806, struct.pack("!HHBBH", 1, 0x800, 6, 4, 1) + to + bytes(map(int, addr.split("."))) + bytes(6) + me)); time.sleep(.5)
            k = len(o.user); t = time.time(); v.sh(f"for i in $(seq {n}); do ping -q -c 1 -w 1 -s 14300 {addr} >/dev/null & done; wait", 60); t = time.time() - t
            return sum(f[:6] == to and f[16:18] == b"\x08\0" and g == GEM for g, f in o.user[k:]), 7 + int(t * 7) + 2
        def receive(n=100):
            v.sh("nft reset counters table netdev lim >/dev/null"); t = time.time()
            for i in range(n): o.down(GEM, T.ethernet(mac, VLAN, 0x800, T.ip4(17, bytes([10, 8, 8, 1]), bytes([10, 8, 8, 2]), struct.pack("!HHHH", 5000, 5000, 970, 0) + bytes(962)))); time.sleep(.01)
            t = time.time() - t; time.sleep(1); return int(v.val("nft list counters table netdev lim | sed -n 's/.*packets \\([0-9]*\\).*/\\1/p'") or -1), 10 + int((t + 1) * 10) + 2
        def olt(*what): o.service += what; up(c, v, "new settings"); c.ok(not any(o.results), f"OMCI results {o.results}")
        g, _ = send("10.8.8.1", peer); c.ok(g == 100, f"up, no limit: {g} of 100"); g, _ = receive(); c.ok(g == 100, f"down, no limit: {g} of 100")
        olt(T.descriptor(1, 10000, 10000), (0x48, 47, 2, struct.pack("!HH", 0x0020, 1)))
        g, most = send("10.8.8.1", peer); c.ok(5 <= g <= most < 90, f"up, limited: {g}, at most {most}"); n, _ = receive(); c.ok(n == 100, f"down must not be limited yet: {n}"); c.note(f"up {g} of 100")
        olt((0x48, 47, 2, struct.pack("!HH", 0x0020, 0xFFFF)), T.descriptor(2, 10000, 10000), (0x48, 47, 2, struct.pack("!HH", 0x0010, 2)))
        g, most = receive(); c.ok(10 <= g <= most < 90, f"down, limited: {g}, at most {most}"); n, _ = send("10.8.8.1", peer); c.ok(n == 100, f"up must be free again: {n}"); c.note(f"down {g} of 100")
        olt((0x48, 49, 2, struct.pack("!HBB", 0x8000, 1, 0x41) + peer)); g, _ = send("10.8.8.1", peer, 2); c.ok(g == 0, f"up to the filtered address: {g}"); g, _ = send("10.8.8.3", other, 2); c.ok(g == 20, f"up to another address: {g}")
        d = dict(re.findall(r"(\w+)=(\d+)", v.sh("cat /sys/bus/platform/devices/1fb60000.xmac/gpon_omci_drops"))); c.ok(int(d.get("policed", 0)) > 100 and int(d.get("filtered", 0)) >= 20, f"counters {d}"); c.healthy(v)
    finally: v.stop()


def host(c):
    """The ONU's own address: made by the OLT, answers a ping there and nothing else."""
    v = c.vm(c.flash())
    try:
        o = v.olt; o.service += T.HOST; v.sh("uci set omci.iphost.enabled=1; uci commit omci; /etc/init.d/omci-iphost start"); mode(v, "on"); up(c, v, "start"); c.ok(not any(o.results), f"OMCI results {o.results}")
        me, olt, bcast = bytes([10, 134, 0, 2]), bytes([10, 134, 0, 1]), b"\xff" * 6; mac = [None]
        def ask(f, match, t=3):
            n = len(o.user); o.down(MGMT_GEM, f); hit = lambda o: [x for x in o.user[n:] if match(x[1])]; o.wait(hit, t); return hit(o)
        def arp(): return T.ethernet(bcast, MGMT_VLAN, 0x806, struct.pack("!HHBBH", 1, 0x800, 6, 4, 1) + b"\x02\0\0\0\0\x01" + olt + bytes(6) + me)
        end = time.time() + 25; r = []
        while not r and time.time() < end: r = ask(arp(), lambda f: f[16:18] == b"\x08\x06" and f[32:36] == me, 1)
        c.need(r, "no answer to ARP; " + v.sh("ip a; logread | grep iphost; ubus call network.interface.omci_iphost status")[-900:])
        g, f = r[0]; mac = f[26:32]; c.ok(g == MGMT_GEM and struct.unpack("!H", f[14:16])[0] & 0xFFF == MGMT_VLAN, f"GEM port {g}, tag {f[12:16].hex()}")
        # ARP the other way, so that the answers find the OLT
        o.down(MGMT_GEM, T.ethernet(mac, MGMT_VLAN, 0x806, struct.pack("!HHBBH", 1, 0x800, 6, 4, 2) + b"\x02\0\0\0\0\x01" + olt + mac + me))
        echo = b"\x08\0\0\0\x12\x34\0\x01" + b"vgp-host" * 4; echo = echo[:2] + struct.pack("!H", T.checksum(echo)) + echo[4:]
        ping = T.ethernet(mac, MGMT_VLAN, 0x800, T.ip4(1, olt, me, echo)); is_reply = lambda f: b"vgp-host" in f and f[38:39] == b"\0"
        def syn(port):
            t = struct.pack("!HHIIBBHHH", 40000, port, 1, 0, 0x50, 2, 1000, 0, 0); k = T.checksum(olt + me + struct.pack("!BBH", 0, 6, len(t)) + t)
            return T.ethernet(mac, MGMT_VLAN, 0x800, T.ip4(6, olt, me, t[:16] + struct.pack("!H", k) + t[18:]))
        time.sleep(4); c.ok(ask(ping, is_reply), "no answer to a ping")
        for port in (22, 80): c.ok(not ask(syn(port), lambda f: f[16:18] == b"\x08\0" and f[27:28] == b"\x06", 1.5), f"port {port} answers the OLT")
        c.ok("10.134." not in v.sh("ip route"), "management route in the main table"); c.healthy(v)
        v.sh("/etc/init.d/omci-iphost stop"); time.sleep(2); c.ok("10.134." not in v.sh("ip a"), "address left behind"); up(c, v, "without the host")
    finally: v.stop()


def stop(c):
    d = c.flash(); v = c.vm(d, tag=".1")
    try:
        mode(v, "on"); up(c, v, "start"); v.olt.disable(True); c.ok(v.wait_state(7, 5), "not in O7"); time.sleep(1.5); n = len(v.olt.ploamu); time.sleep(2)
        c.ok(len(v.olt.ploamu) == n, "sends in O7"); c.ok("emergency-stop" in v.sh("ls /etc/gpon"), "not stored")
    finally: v.stop()      # the plug is pulled
    v = c.vm(d, tag=".2")
    try:
        v.olt.blocked = True; time.sleep(4); c.ok(v.state() == "7", f"after a power cut: state {v.state()}"); c.ok(not v.olt.ploamu, "sent after a power cut")
        v.olt.disable(False); up(c, v, "allowed again"); time.sleep(1); c.ok("emergency-stop" not in v.sh("ls /etc/gpon"), "still stored"); c.healthy(v)
    finally: v.stop()
    v = c.vm(d, tag=".3")
    try: up(c, v, "after a restart")
    finally: v.stop()


def hang(c):
    """Four boots that end early: the last one leaves the driver out, the next tries again."""
    d = c.flash(); seen = []
    for i in range(5):
        v = c.vm(d, tag=f".{i}")
        try:
            v.sh("sync"); seen.append(loaded(v))
            if i == 3: c.ok("not started" in v.sh("logread | grep gpon"), "no message")
        finally: v.stop()
    c.note("driver loaded: " + "".join("ny"[x] for x in seen)); c.ok(seen == [True, True, True, False, True], f"{seen}")


def settled(c):
    v = c.vm(c.flash())
    try:
        c.ok("unfinished-boots" in v.sh("ls /etc/gpon"), "no counter"); time.sleep(125); c.ok("unfinished-boots" not in v.sh("ls /etc/gpon"), "a long boot still counts"); c.healthy(v)
    finally: v.stop()


def dark(c, what, change=None, **kw):
    v = c.vm(c.flash(change), **kw)
    try:
        mode(v, "on"); time.sleep(6); c.ok(not v.olt.ploamu, f"{what}: sent {len(v.olt.ploamu)} messages"); log = c.healthy(v)
        c.ok(re.search(r"BOB|calibrat|serial number|fail-closed", log), "no explanation in the kernel log"); c.note(f"state {v.state()}")
    finally: v.stop()


def bob(serial=T.SERIAL, cal=None):
    page = b"\xff" * 0x2BC + serial + b"\xff" * (0x497 - 0x2BC - 12) + (T.calibration() if cal is None else cal)
    return lambda f: T.put(f, T.BOB, page)


def nocal(c): dark(c, "no calibration", bob(cal=b"\xff" * 0x200))
def noserial(c): dark(c, "blank serial number", bob(serial=b"\xff" * 12))


def firstboot(c):
    """The power goes during the very first boot, while JFFS2 formats mtd6; nothing is on mtd7 yet."""
    d = f"{W}/{c.name}"; os.makedirs(d, exist_ok=True); T.make_nand(d + "/nand", a.image)
    if os.path.exists(d + "/cow"): os.unlink(d + "/cow")
    for i, cut in enumerate((12, 25, 40)):      # seconds of uptime
        v = Vm(d, W + "/new", a.qemu, f"{W}/{c.name}.cut{i}.log", olt=False)
        try: c.need(v.until(r"\[ *%d\.\d+\]|Please press Enter" % cut, 90), "no boot"); time.sleep(0 if i == 0 else 8 * i)
        finally: v.stop()
        v = c.vm(d, tag=f".{i}")
        try:
            r = v.sh("touch /etc/x && echo WRITA'BLE'; ls /tmp/.fstools-overlay-recovery; grep overlay /proc/mounts"); c.ok("WRITABLE" in r, f"cut {i}: read-only root")
            c.ok(v.val("cat /sys/class/net/br-lan/operstate") is not None and v.val("ip -4 -o addr show br-lan | grep -c inet") == "1", f"cut {i}: no LAN"); c.note("recovery" if "/tmp/.fstools-overlay-recovery\n" in r.replace("\r", "") else "normal")
            c.ok(not v.olt.ploamu, "sent something"); c.healthy(v)
        finally: v.stop()


def noubi(c):
    """No UBI in "data", section 6a of docs/sysupgrade.md: usable but forgetful. Its commands make the volume, then settings stay."""
    d = f"{W}/{c.name}"; os.makedirs(d, exist_ok=True); T.make_nand(d + "/nand", a.image)
    if os.path.exists(d + "/cow"): os.unlink(d + "/cow")
    # boot: the overlay it must have, the hostname it must have (None: the default), what is done, how it ends
    for i, (fs, keep, do, end) in enumerate((("jffs2", None, "set", "reboot"), ("tmpfs", None, "set", "cut"), ("tmpfs", None, "make", "reboot"),
                                             ("ubifs", None, "set", "reboot"), ("ubifs", "KEEP3", "set", "cut"), ("ubifs", "KEEP4", "", "stop"))):
        v = c.vm(d, W + "/new", tag=f".{i}", light=False)
        try:
            for _ in range(60 if fs == "jffs2" else 1):     # it is formatted in the background
                r = v.sh("ls /tmp/.fstools-overlay-recovery; grep overlay /proc/mounts")
                now = "tmpfs" if "/tmp/.fstools-overlay-recovery\n" in r else (re.search(r"\S+ /overlay (\w+)", r) or ["", "none"])[1]
                if now == fs: break
                time.sleep(2)
            c.need(now == fs, f"boot {i}: overlay is {now}, not {fs}"); h = v.val("uci get system.@system[0].hostname")
            c.ok(h == (keep or "OpenWrt"), f"boot {i}: hostname {h}"); c.ok(v.val("ip -4 -o addr show br-lan | grep -c inet") == "1", f"boot {i}: no LAN")
            if do == "set": v.sh(f"uci set system.@system[0].hostname=KEEP{i}; uci commit; sync", 30)
            if do == "make":
                c.ok('mtd7: 01400000 00020000 "data"' in v.sh("grep data /proc/mtd"), "mtd7 is not data")
                r = v.sh("ubiformat /dev/mtd7 -y && ubiattach -p /dev/mtd7; ubimkvol /dev/ubi0 -N rootfs_data -m && sync && echo MA'DE'", 60); c.need("MADE" in r, r[-200:])
            c.healthy(v)
            if end == "reboot":
                os.write(v.m, b"reboot\n"); t = time.time() + 90
                while v.q.poll() is None and time.time() < t: v.until("never matches", 0.5)
                c.need(v.q.poll() is not None, "no reboot")
        finally: v.stop()


def deadadc(c):
    v = c.vm(c.flash(), chip=T.CHIP + ["adc-dead=on"])
    try:
        mode(v, "on"); time.sleep(6); r = v.sh("gpon-report 1", 40); c.ok("(not measured)" in r, "temperature: " + str(re.findall(r"ic_temp.*", r)))
        c.ok(not re.search(r"bosa-temperature-mc: 4\d{5}", r), "impossible temperature reported"); c.healthy(v); c.note(f"state {v.state()}")
    finally: v.stop()


def xtal40(c):
    v = c.vm(c.flash(), xtal=40)
    try: mode(v, "on"); up(c, v, "40 MHz crystal"); c.ok("40 MHz" in v.full(), "log"); c.healthy(v)
    finally: v.stop()


MTDS = ("bootloader", "tclinux", "bob")
def sums(v): return {n: v.val(f"md5sum < /dev/mtdblock$(sed -n 's/^mtd\\([0-9]*\\):.*\"{n}\"$/\\1/p' /proc/mtd)", 120) for n in MTDS}


def flash(c, wipe=False, frm="new", to="new"):
    img = {"new": a.image, "old": a.old}; data = open(img[to], "rb").read()
    def change(f):
        T.put(f, T.SLOT_A, data)
        if frm != "new": T.put(f, T.SLOT_B, open(img[frm], "rb").read())
    d = c.flash(change); v = c.vm(d, f"{W}/{frm}", tag=".1", light=False)
    try:
        v.sh("uci set system.@system[0].hostname=KEEPME; uci commit; mkdir -p /etc/gpon; echo x > /etc/gpon/emergency-stop; sync")
        if frm == "new": v.sh("uci set gpon.main.mode=on; uci commit gpon; sync")
        s = sums(v); v.sh(f"dd if=/dev/mtdblock2 bs=64k 2>/dev/null | head -c {len(data)} > /tmp/f.bin", 90)
        c.need(hashlib.sha256(data).hexdigest() in v.sh("sha256sum /tmp/f.bin"), "copy"); r = v.sh("sysupgrade -T /tmp/f.bin; echo RC=$?", 60); c.need("RC=0" in r, r[-300:])
        r = v.sh("head -c 200000 /dev/urandom > /tmp/bad.bin; sysupgrade -T /tmp/bad.bin; echo RC=$?", 60); c.ok("RC=0" not in r, "random data accepted")
        os.write(v.m, b"sysupgrade %s/tmp/f.bin\n" % (b"-n " if wipe else b"")); end = time.time() + 150
        while v.q.poll() is None and time.time() < end: v.until("never matches", 0.5)
        c.need(v.q.poll() is not None, "no reboot: " + v.text()[-400:])
    finally: v.stop()
    for i in range(2):
        v = c.vm(d, f"{W}/{to}", tag=f".{i + 2}")
        try:
            h = v.val("uci get system.@system[0].hostname"); c.ok((h == "KEEPME") != wipe, f"boot {i}: hostname {h}"); c.ok(sums(v) == s, "vendor partitions changed")
            c.ok("ubifs" in v.sh("grep overlay /proc/mounts"), "no overlay")
            if to == "new":
                m = v.val("uci get gpon.main.mode"); c.ok(m == ("on" if frm == "new" and not wipe else "listen"), f"mode {m}")
                e = "emergency-stop" in v.sh("ls /etc/gpon"); c.ok(e or wipe, "emergency stop forgotten"); c.note(f"boot {i}: stop stored {e}"); time.sleep(3)
                c.ok(not v.olt.ploamu, "sent although disabled or listening"); c.ok(v.val("ls /etc/modules.d | grep -c '^airoha-xpon$'") == "0", "driver would be loaded without the service")
            c.healthy(v)
        finally: v.stop()


def keep(c): flash(c)
def wipe(c): flash(c, wipe=True)
def update(c): flash(c, frm="old")
def rollback(c): flash(c, to="old")


DATA = range(0x50C0000, 0x64C0000)
def written(d, start):
    """Addresses of the blocks that the model logged as written since START (a size of the log)"""
    log = open(d + "/cow", "rb").read(); size = 12 + 2176; assert len(log) % size == 0 and log[:4] in (b"ECOW", b""), "another log format"
    return {struct.unpack("<I", log[i + 4:i + 8])[0] // T.BLOCK * T.BLOCK * T.PAGE for i in range(start, len(log), size)}


def ram(c):
    """The initramfs image, on a unit with this firmware and on one with a foreign file system in "data"."""
    for name, change in (("installed", None), ("stock", lambda f: [T.put(f, a, b"\x85\x19\x03\x20".ljust(T.PAGE, b"\xff")) for a in DATA[::0x20000]])):
        d = c.flash(change); log = d + "/cow"
        if change: open(log, "wb").close()      # nothing of our own on this one
        start = os.path.getsize(log); v = c.vm(d, W + "/ram", tag="." + name)
        try:
            c.ok(not re.search(r"ubi|mtdblock", v.sh("cat /proc/mounts")), "something of the flash is mounted")
            c.ok(v.wait_state(7), "not in O7"); m = msgs(v); time.sleep(3); c.ok(msgs(v) > m, "no PLOAM message arrives"); c.ok(not v.olt.ploamu, "something was sent by default")
            mode(v, "on"); up(c, v, "mode on"); mode(v, "listen"); n = len(v.olt.ploamu); time.sleep(5); c.ok(len(v.olt.ploamu) == n, "sends again after 'listen'")
            v.sh("sync"); c.healthy(v)
        finally: v.stop(hard=False)
        w = written(d, start); c.note(f"{name}: {len(w)} blocks written" + (", all in data" if w and w <= set(DATA) else ""))
        # UBI finishes an interrupted erase when it attaches; anything else is wrong
        c.ok(w <= (set() if change else set(DATA)), f"{name}: written to {sorted(map(hex, w - set(DATA)) if not change else map(hex, w))[:8]}")
    # negative control: a write has to show up, at its address
    start = os.path.getsize(log); v = c.vm(d, W + "/ram", tag=".neg", light=False)
    try: r = v.sh("dd if=/dev/zero of=/dev/mtdblock3 bs=2048 count=1 seek=15000 conv=notrunc && sync; echo RC=$?", 60); c.need("RC=0" in r, "the write itself failed: " + r[-200:])
    finally: v.stop(hard=False)
    c.ok(T.SLOT_B + 15000 * 2048 // 0x20000 * 0x20000 in written(d, start), "a write to slot B goes unnoticed: this comparison proves nothing")


def backup(c):
    """The commands of docs/sysupgrade.md for a copy of the whole flash, from the initramfs image."""
    marks = {x: (b"mark %#x " % x).ljust(64, b".") for x in (0x6900000, 0x6FC0000, 0x75E0000, 0x7FE0000)}      # no other partition covers these
    d = c.flash(lambda f: [T.put(f, x, m.ljust(T.PAGE, b"\xff")) for x, m in marks.items()]); start = os.path.getsize(d + "/cow"); v = c.vm(d, W + "/ram", light=False)
    try:
        n = v.val("sed -n 's/^mtd\\([0-9]*\\): 08000000 .*\"nand-backup\"$/\\1/p' /proc/mtd"); c.need(n.isdigit(), "no partition of 128 MiB")
        r = [v.val(f"cat /dev/mtd{n}ro | {p}", 200) for p in ("sha256sum", "sha256sum", "wc -c")]
        c.ok(r[0] and r[0] == r[1] and r[2] == "134217728", f"two reads: {r}")
        # the power cuts of the first boots leave a torn page in rootfs_data; the counter has to show it, and nothing else
        e = dict(x.split("=") for x in v.val("for m in /sys/class/mtd/mtd[0-9] /sys/class/mtd/mtd[0-9][0-9]; do [ $(cat $m/name) = nand-backup ] || cat /dev/${m##*/}ro > /dev/null; echo $(cat $m/name)=$(cat $m/ecc_failures); done | tr '\\n' ' '", 120).split())
        own = ("tclinux_slave", "rootfs", "rootfs_data"); c.note("ECC errors " + str({k: x for k, x in e.items() if x != "0"}))
        c.ok(len(e) == 13 and all(x == "0" for k, x in e.items() if k not in own + ("nand-backup",)), f"ECC errors outside of our own file system: {e}")
        c.ok(int(e["nand-backup"]) == 3 * int(e["rootfs_data"]), f"the counter does not add up: {e}")
        for x, m in marks.items(): c.ok(v.val(f"dd if=/dev/mtd{n}ro bs=2048 skip={x // 2048} count=1 2>/dev/null | head -c 64") == m.decode(), f"{x:#x} is not in the copy")
        for x, name in ((0, "bootloader"), (T.SLOT_B, "tclinux_slave"), (0x6F00000, "bob")):
            r = v.val(f"m=$(sed -n 's/^mtd\\([0-9]*\\):.*\"{name}\"$/\\1/p' /proc/mtd); for i in \"/dev/mtd{n}ro bs=131072 skip={x // 0x20000}\" \"/dev/mtd$m bs=131072\"; do dd if=$i count=1 2>/dev/null | md5sum; done | tr '\\n' ' '", 40).split()
            c.ok(len(r) == 4 and r[0] == r[2], f"{name} differs: {r}")
        c.ok("RC=0" not in v.sh(f"dd if=/dev/zero of=/dev/mtdblock{n} bs=2048 count=1 conv=notrunc && sync; echo RC=$?") or not written(d, start), "the copy can be written to"); c.healthy(v)
    finally: v.stop(hard=False)
    c.ok(not written(d, start) - set(DATA), "something was written")


ALL = [settled, service, kit, nolight, tv, limit, host, hang, firstboot, noubi, stop, keep, wipe, listen, nocal, noserial, deadadc, xtal40] + ([update, rollback] if a.old else []) + ([ram, backup] if a.ram else [])


def main():
    todo = [f for f in ALL if not a.scenario or f.__name__ in a.scenario]
    for name, img in (("new", a.image), ("old", a.old), ("ram", a.ram)):
        if img and not os.path.exists(f"{W}/{name}/Image"):
            subprocess.run([sys.executable, HERE + "/extract.py", img, f"{W}/{name}"], check=True, stdout=subprocess.DEVNULL)
    mark = hashlib.sha256(open(a.image, "rb").read()).hexdigest()
    if not os.path.exists(W + "/base/done") or open(W + "/base/done").read() != mark:
        T.prepare(W + "/base", W + "/new", a.image, a.qemu, W + "/prepare.log"); open(W + "/base/done", "w").write(mark)

    def run(f):
        c, t = Case(f.__name__), time.time()
        try: f(c)
        except Fail: pass
        except Exception as x: c.bad.append(f"{type(x).__name__}: {x}")
        print(f"{'FAIL' if c.bad else 'ok  '} {c.name:9} {c.n:3} checks, {time.time() - t:3.0f} s{'; ' + '; '.join(c.notes) if c.notes else ''}" + "".join("\n       - " + b for b in c.bad), flush=True)
        return not c.bad
    with ThreadPoolExecutor(a.j) as p: res = list(p.map(run, todo))
    print(f"{sum(res)}/{len(res)} scenarios ok (MODEL-TESTED)"); return 0 if all(res) and res else 1


if __name__ == "__main__": sys.exit(main())
