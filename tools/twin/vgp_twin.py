#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run a complete vGP-42X6V1 image in the EN7523 QEMU model, with an OLT beside it.

The parts: a synthetic NAND (made-up serial, MAC and laser calibration), the virtual
machine with a shell on its console, and an OLT that knows only what arrives on the
fibre. It never reads a register of the ONU. This says something about the software
and nothing about silicon.

Needs a QEMU with the options in PROPS (see tools/twin/README.md).
"""
import json, os, pty, re, select, shutil, socket, struct, subprocess, tempfile, threading, time

PAGE, RAW, BLOCK, BLOCKS = 2048, 2144, 64, 1024
SLOT_A, SLOT_B, BOB, UENV = 0xC0000, 0x28C0000, 0x6F00000, 0x7C000
SERIAL = b"SIMX00C0FFEE"
PROPS = ["strict-ssr3-rst=on", "strict-link-gate=on", "strict-pma=on", "strict-regs=on"]
CHIP = ["laser-model=on"]
ALARMS = r"Kernel panic.*|Internal error.*|Oops.*|BUG:.*|WARNING: CPU.*|Unable to handle.*|rcu.*stall.*|uncorrectable.*"


def clean(b):
    return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]|\r", "", b.decode("utf-8", "replace"))


def calibration():
    """Made up; no unit has these. The layout is the one the driver reads."""
    c = bytearray(b"\xff" * 0x200)
    for off, v in ((0x00, 0x480 << 16 | 0x200), (0x04, 0x300 << 16 | 0x100), (0x08, 0x480 << 16 | 0x200), (0x0C, 0x342200AA),
                   (0x40, 160 << 16 | 0x3000), (0x50, 10000 << 16 | 20000), (0x54, 1000 << 16 | 2000), (0x58, 100 << 16 | 200),
                   (0x94, 0x07050701)):
        c[off:off + 4] = struct.pack("<I", v)
    return bytes(c)


def put(f, off, data):
    assert off % PAGE == 0
    for i in range(0, len(data), PAGE):
        f.seek((off + i) // PAGE * RAW)
        f.write(data[i:i + PAGE].ljust(PAGE, b"\xff"))


def make_nand(path, image):
    with open(path, "wb") as f:
        for _ in range(BLOCKS):
            f.write(b"\xff" * (RAW * BLOCK))
        put(f, 0, b"SIM_BOOT".ljust(PAGE, b"\0"))
        put(f, SLOT_A, b"SIM_SLOT_A".ljust(PAGE, b"\0") * 64)
        put(f, SLOT_B, open(image, "rb").read())
        put(f, BOB, b"\xff" * 0x2BC + SERIAL + b"\xff" * (0x497 - 0x2BC - 12) + calibration())
        put(f, UENV, b"\xff" * 0x19F + b"02:00:00:42:00:01")


def omci(tci, action, cls, inst, content=b""):
    return struct.pack("!HBBHH", tci, action, 0x0A, cls, inst) + content.ljust(32, b"\0") + struct.pack("!I", 0x28)


GEM, ALLOC, OMCC, VLAN = 257, 257, 42, 226
SERVICE = [  # what an OLT sets up for one internet service on the VEIP
    (0x4F, 2, 0, b""), (0x48, 262, 0x8000, struct.pack("!HH", 0x8000, ALLOC)),
    (0x44, 268, GEM, struct.pack("!HHBHHHH", GEM, 0x8000, 3, 0x8000, 0, 0, 0)), (0x44, 266, GEM, struct.pack("!HBHHH", GEM, 1, 1, 0, 0)),
    (0x44, 45, 1, bytes(16)), (0x44, 47, 1, struct.pack("!HBBH", 1, 1, 11, 0x0601)), (0x44, 47, 2, struct.pack("!HBBH", 1, 2, 5, GEM)),
    (0x44, 84, 2, struct.pack("!H", VLAN) + bytes(22) + bytes([0x10, 1])),
]


MC_GEM, MC_VLAN, TV_GEM, MGMT_GEM, MGMT_VLAN = 1000, 400, 259, 258, 100
def group(n): return bytes([239, 0, 0, n])
def acl(first, last): return struct.pack("!HHH", 0x4001, MC_GEM, MC_VLAN) + bytes(4) + group(first) + group(last) + struct.pack("!IH", 0, 0)
TV = [  # groups 239.0.0.1 to 9 may be watched; the box sees them without the tag of the PON
    (0x44, 268, MC_GEM, struct.pack("!HHBHHHH", MC_GEM, 0x8000, 3, 0x8000, 0, 0, 0)), (0x44, 281, MC_GEM, struct.pack("!HBHHH", MC_GEM, 1, 1, 0, 0)),
    (0x44, 47, 3, struct.pack("!HBBH", 1, 3, 6, MC_GEM)),
    (0x44, 268, TV_GEM, struct.pack("!HHBHHHH", TV_GEM, 0x8000, 3, 0x8000, 0, 0, 0)), (0x44, 266, TV_GEM, struct.pack("!HBHHH", TV_GEM, 1, 1, 0, 0)),    # joins go up here
    (0x44, 47, 4, struct.pack("!HBBH", 1, 4, 5, TV_GEM)), (0x44, 84, 4, struct.pack("!H", MC_VLAN) + bytes(22) + bytes([0x10, 1])),
    (0x44, 309, 1, struct.pack("!BBBHBIBIIIBH", 3, 0, 1, MC_VLAN, 1, 0, 2, 0, 125, 100, 1, 0)), (0x48, 309, 1, struct.pack("!H", 0x0200) + acl(1, 9)),
    (0x44, 310, 1, struct.pack("!BHHIB", 0, 1, 0, 0, 0)),
]
def descriptor(inst, rate, burst): return (0x44, 280, inst, struct.pack("!IIIIBBBB", rate, rate, burst, burst, 0, 0, 1, 0))
HOST = [  # an address of its own for the ONU, for management: 10.134.0.2 on VLAN 100
    (0x44, 268, MGMT_GEM, struct.pack("!HHBHHHH", MGMT_GEM, 0x8000, 3, 0x8000, 0, 0, 0)), (0x44, 266, MGMT_GEM, struct.pack("!HBHHH", MGMT_GEM, 1, 2, 0, 0)),
    (0x44, 45, 2, bytes(16)), (0x44, 47, 0x21, struct.pack("!HBBH", 2, 1, 4, 0)), (0x44, 47, 0x22, struct.pack("!HBBH", 2, 2, 5, MGMT_GEM)),
    (0x44, 84, 0x22, struct.pack("!H", MGMT_VLAN) + bytes(22) + bytes([0x10, 1])),
    (0x48, 134, 0, struct.pack("!H", 0x9C00) + bytes([0x0A, 10, 134, 0, 2, 255, 255, 255, 0, 10, 134, 0, 1])),
]


def ip4(proto, src, dst, data, ttl=64):
    h = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(data), 0, 0, ttl, proto, 0, src, dst)
    return h[:10] + struct.pack("!H", checksum(h)) + h[12:] + data


def checksum(b):
    n = sum(struct.unpack(f"!{len(b + bytes(len(b) % 2)) // 2}H", b + bytes(len(b) % 2)))
    while n >> 16: n = (n & 0xFFFF) + (n >> 16)
    return ~n & 0xFFFF


def ethernet(dst, vid, proto, data):
    f = dst + b"\x02\0\0\0\0\x01" + (struct.pack("!HH", 0x8100, vid) if vid else b"") + struct.pack("!H", proto) + data
    return f.ljust(60, b"\0")


class Olt(threading.Thread):
    """Discovery, ranging, OMCC, one service. Decides from what it receives."""

    def __init__(self, pon, wan, ac=None):
        super().__init__(daemon=True)
        self.srv = {}
        for name, path in (("pon", pon), ("wan", wan)):
            self.srv[name] = s = socket.socket(socket.AF_UNIX); s.bind(path); s.listen(1)
        self.c, self.buf = {}, {"pon": b"", "wan": b""}
        self.fibre, self.blocked, self.run_ = False, False, True
        self.ploamu, self.log, self.frames = [], [], 0      # what arrived; what happened; user frames
        self.sn, self.onu, self.lost, self.activations = None, 42, 0, 0
        self.state, self.t, self.answers, self.omci_at, self.omci_t = "discover", 0, 0, 0, 0
        self.acks, self.results, self.passwords, self.popup, self.ac, self.dark = 0, [], [], False, ac, None
        self.service, self.user = list(SERVICE), []     # what this OLT sets up; the last user frames: GEM port, frame
        self.lock = threading.RLock()

    # --- the fibre
    def tx(self, **m):
        if "pon" in self.c:
            try: self.c["pon"].sendall((json.dumps(m, separators=(",", ":")) + "\n").encode())
            except OSError: pass

    def say(self, onu, kind, content=b"", times=3):
        b = bytes([onu, kind]) + bytes(content).ljust(10, b"\0")
        for _ in range(times): self.tx(type="ploamd", words=list(struct.unpack("!III", b)))

    def light(self, on):
        with self.lock:
            self.fibre = on; self.tx(type="optical", ready=on, los=not on); self.note(f"light {'on' if on else 'off'}")

    def event(self, **m):
        with self.lock: self.tx(**m)

    def disable(self, on):
        with self.lock:
            self.blocked = on; self.say(255, 6, bytes([255 if on else 0]) + SERIAL[:4] + bytes.fromhex(SERIAL[4:].decode()))
            self.note("disable serial" if on else "enable serial"); self.go("discover")

    def note(self, s): self.log.append((round(time.time(), 2), s))

    def go(self, state): self.state, self.t, self.answers = state, 0, 0; self.note(state)

    # --- every 20 ms
    def tick(self):
        self.t += 1
        if self.t % 25 == 0: self.tx(type="optical", ready=self.fibre, los=not self.fibre)  # the model forgets it on reset
        if not self.fibre or "pon" not in self.c: return
        if self.state == "discover":
            if self.t % 25 == 1:
                self.say(255, 1, bytes([0x20, 0, 0, 0xAA, 0xAB, 0x59, 0x83, 0x20, 0, 32])); self.say(255, 0x14, bytes([24, 16]))
            if self.t % 5 == 0: self.tx(type="sn_request")
        elif self.state == "range":
            if self.t % 5 == 0: self.tx(type="ranging_request")
            if self.t > 250: self.say(self.onu, 5); self.go("discover")
        elif self.state in ("oper", "popup"):
            self.lost += 1; self.tx(type="grant", onu_id=self.onu)
            if self.state == "oper" and self.lost > 10: self.note("ONU lost"); self.go("popup") if self.popup else (self.say(self.onu, 5), self.go("discover"))
            elif self.state == "popup":
                if self.lost < 3: self.go("oper")
                elif self.t % 5 == 0: self.say(self.onu, 0x0C)
                if self.t > 150: self.say(self.onu, 5); self.go("discover")
            if self.state == "oper" and self.t > 5 and self.omci_at < len(self.service) and time.time() - self.omci_t > 1.5: self.next_omci()

    def on_pon(self, m):
        if m.get("type") == "burst": self.lost = 0; return
        if m.get("type") == "dark":  # the model says why nothing was sent; the OLT must not use it
            if m["why"] != self.dark: self.dark = m["why"]; self.note("dark: " + m["why"])
            return
        if m.get("type") != "ploamu" or "words" not in m:
            if m.get("type") == "ploamu": self.ploamu.append((time.time(), -1, b"")); self.note("dying gasp by hardware")
            return
        b = struct.pack("!III", *m["words"]); self.ploamu.append((time.time(), b[1], b))
        if b[1] == 1 and self.state == "discover" and b[0] == 255 and not self.blocked:
            self.sn = b[2:10]; self.answers += 1
            if self.answers == 2: self.say(255, 3, bytes([self.onu]) + self.sn); self.go("range")
        elif b[1] == 1 and self.state == "range" and b[0] == self.onu:
            self.answers += 1
            if self.answers == 2:
                self.say(self.onu, 4, bytes([0]) + struct.pack("!I", 0x1000)); self.activations += 1; self.lost = 0; self.omci_at = self.acks = 0; self.results = []
                self.go("oper"); self.say(self.onu, 9, times=1); self.say(self.onu, 0x0E, bytes([1, OMCC >> 4, (OMCC & 15) << 4])); self.say(self.onu, 0x0A, bytes([ALLOC >> 4, (ALLOC & 15) << 4, 1]))
        elif b[1] == 2: self.passwords.append(b[2:12])
        elif b[1] == 3: self.note("dying gasp")

    # --- OMCC and user frames
    def wan(self, msg0, frame):
        if "wan" in self.c:
            try: self.c["wan"].sendall(struct.pack("<III", len(frame), msg0, 2 << 20 | 0x7FFF) + frame)
            except OSError: pass

    def next_omci(self):
        self.omci_t = time.time(); self.wan(1 << 30 | 1 << 8 | OMCC << 14, omci(self.omci_at + 1, *self.service[self.omci_at]))

    def on_wan(self, msg0, f):
        if self.state != "oper": return
        if msg0 & 1 << 8 or (len(f) in (44, 48) and f[3] == 0x0A and f[2] & 0x20):
            if len(f) >= 9 and struct.unpack("!H", f[:2])[0] == self.omci_at + 1:
                self.acks += 1; self.results.append(f[8]); self.omci_at += 1
                if self.omci_at < len(self.service): self.next_omci()
            return
        self.frames += 1; self.user = self.user[-999:] + [(msg0 >> 14 & 0xFFF, f)]
        for r in self.ac.handle_frame(f) if self.ac else (): self.wan(GEM << 14, r)

    def down(self, gem, frame):
        with self.lock: self.wan(gem << 14, frame)

    def run(self):
        last = 0
        while self.run_:
            by = {**{s: ("srv", n) for n, s in self.srv.items()}, **{s: ("c", n) for n, s in self.c.items()}}
            try: ready = select.select(list(by), [], [], 0.01)[0]
            except (OSError, ValueError): continue
            with self.lock:
                for s in ready:
                    kind, n = by[s]
                    if kind == "srv":
                        self.c[n] = s.accept()[0]; self.buf[n] = b""
                        if n == "pon": self.light(self.fibre)
                        continue
                    try: d = s.recv(65536)
                    except OSError: d = b""
                    if not d: del self.c[n]; s.close(); continue
                    self.buf[n] += d
                    if n == "pon":
                        *lines, self.buf[n] = self.buf[n].split(b"\n")
                        for x in lines: self.on_pon(json.loads(x))
                    else:
                        while len(self.buf[n]) >= 12:
                            ln, m0, _ = struct.unpack("<III", self.buf[n][:12])
                            if len(self.buf[n]) < 12 + ln: break
                            f, self.buf[n] = self.buf[n][12:12 + ln], self.buf[n][12 + ln:]; self.on_wan(m0, f)
                if time.time() - last >= 0.02: last = time.time(); self.tick()

    def heard(self, since=0, hw=True): return [t for t, k, _ in self.ploamu if t >= since]

    def wait(self, cond, t):
        end = time.time() + t
        while time.time() < end:
            if cond(self): return True
            time.sleep(0.05)
        return False


class Vm:
    def __init__(self, d, src, qemu, log, olt=True, xtal=25, props=PROPS, chip=CHIP, ac=None, name="vm", profile="vgp42x6v1"):
        """d: directory with nand and (kept between runs) cow; src: extract.py output of the image"""
        self.n, self.buf, self.name = 0, bytearray(), name
        self.tmp = tempfile.mkdtemp(prefix="vgp-"); p = lambda x: os.path.join(self.tmp, x)
        bob = bytearray(512); bob[0x15C] = bob[0x170] = 3; open(p("chip"), "wb").write(bob)
        self.olt = Olt(p("pon"), p("wan"), ac) if olt else None
        cmd = [qemu, "-M", f"en7523-gw040ns,board-profile={profile},pdidr=2,hir=12,nand-image={d}/nand,cow-file={d}/cow,bob-file={p('chip')}",
               "-m", "512", "-smp", "2", "-nographic", "-no-reboot", "-kernel", src + "/Image", "-dtb", src + "/board.dtb",
               "-chardev", "stdio,id=con,signal=off", "-serial", "chardev:con", "-monitor", "none"]   # Ctrl-C is for the guest
        for x in list(props) + [f"xtal-mhz={xtal}"]: cmd += ["-global", "en7523-xpon." + x]
        for x in chip: cmd += ["-global", "en7523-i2c." + x]
        if olt:
            self.olt.start(); cmd += ["-global", f"en7523-xpon.olt-sock={p('pon')}", "-global", f"en7523-eth.wan-sock={p('wan')}"]
        self.m, s = pty.openpty(); self.logf = log
        self.q = subprocess.Popen(cmd, stdin=s, stdout=s, stderr=open(p("err"), "w")); os.close(s)

    def text(self, start=0): return clean(self.buf[start:])

    def until(self, pat, t, start=0):
        end = time.time() + t
        while time.time() < end:
            if re.search(pat, self.text(start)): return True
            if select.select([self.m], [], [], 0.1)[0]:
                try: self.buf.extend(os.read(self.m, 65536))
                except OSError: return bool(re.search(pat, self.text(start)))
        return False

    def boot(self, t=90, key=False, up=150):
        """key: let a new unit make its SSH host key. That takes minutes here and everything
        after S19dropbear waits for it; without it the unit has no key, nothing else differs"""
        if not self.until(r"Please press Enter|Kernel panic", t): return False
        for _ in range(15):
            os.write(self.m, b"\n")
            if self.until(r"root@[^ ]*:\S*# ?$", 3):
                self.sh("dmesg -n 1")
                # the console is there long before the services are
                kill = "" if key else "killall dropbearkey 2>/dev/null; "
                return "UP" in self.sh("while ! logread 2>/dev/null | grep -q 'init complete' && [ $(cut -d. -f1 /proc/uptime) -lt %d ]; do %ssleep 1; done; "
                                       "logread | grep -q 'init complete' && echo U'P'" % (up, kill), up + 20)
        return False

    def sh(self, cmd, t=30):
        self.n += 1; st = len(self.buf); os.write(self.m, f"{cmd}\necho __E'{self.n}'__\n".encode())      # the echo of the line must not look like its result
        ok = self.until(rf"(?m)^__E{self.n}__\s*$", t, st); out = self.text(st)
        out = re.sub(rf"(?m)^.*__E'?{self.n}'?__.*$", "", out)
        return out if ok else out + "[TIMEOUT]"

    def val(self, cmd, t=30):
        m = re.search(r"(?m)^V=(.*)$", self.sh(f'echo "V=$({cmd})"', t)); return m.group(1).strip() if m else None

    def state(self): return self.val("omcictl status 2>/dev/null | sed -n 's/^state: *//p'")

    def wait_state(self, want, t=30):
        end = time.time() + t; s = None
        while time.time() < end:
            s = self.state()
            if s and s.startswith(str(want)): return True
            time.sleep(0.5)
        return False

    def full(self):  # everything: the console and the kernel log
        return self.sh("dmesg", 30)

    def stop(self, hard=True):
        if self.q.poll() is None: self.q.kill() if hard else self.q.terminate()
        self.q.wait(); os.close(self.m)
        if self.olt: self.olt.run_ = False
        with open(self.logf, "w") as f:
            f.write(self.text())
            if self.olt: f.write("\n--- OLT\n" + "\n".join(f"{t} {s}" for t, s in self.olt.log))
        err = open(self.tmp + "/err").read()
        if err.strip(): open(self.logf + ".qemu", "w").write(err)
        shutil.rmtree(self.tmp)


def prepare(d, src, image, qemu, log):
    """First boots of a unit: make the overlay volume, let the first-boot scripts finish."""
    os.makedirs(d, exist_ok=True); make_nand(d + "/nand", image)
    v = Vm(d, src, qemu, log + ".1", olt=False)
    try:
        assert v.boot(), "no shell"
        o = v.sh("M=/dev/mtd$(sed -n 's/^mtd\\([0-9]*\\):.*\"data\".*/\\1/p' /proc/mtd); ubiformat $M -y -q && ubiattach -p $M && sleep 1; ubimkvol /dev/ubi0 -N rootfs_data -m && echo UBI_'OK'; sync", 60)
        assert "UBI_OK" in o, o
    finally: v.stop(hard=False)
    v = Vm(d, src, qemu, log + ".2", olt=False)
    try:
        assert v.boot(key=True, up=500), "no shell"
        v.sh("i=0; while [ \"$(readlink /overlay/.fs_state)\" != 2 ] && [ $i -lt 60 ]; do sleep 1; i=$((i+1)); done; sync", 70)
        assert "ubifs" in v.sh("grep overlay /proc/mounts"), "no overlay"
        v.sh("rm -f /etc/gpon/unfinished-boots; sync")   # as after a boot that lasted
    finally: v.stop()
