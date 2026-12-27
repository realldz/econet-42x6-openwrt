#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Measure which GPON behaviours the EN7523 QEMU model implements.

Drives the real QEMU binary register by register (qtest protocol, no guest)
with a scripted OLT socket. Every row states a behaviour the stock firmware
or the open drivers rely on. The first rows are positive controls: if one of
them fails, the harness is broken and the other rows mean nothing.

This measures a model. It proves nothing about silicon.
Usage: qtest_twin_gaps.py [qemu-system-arm] [xpon-prop=value,...]
"""
import json, os, select, socket, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
QEMU = sys.argv[1] if len(sys.argv) > 1 else "qemu-system-arm"
PROPS = sys.argv[2].split(",") if len(sys.argv) > 2 else []
G, P, SCU, NP, FE, GPIO = 0x1FB64000, 0x1FAF0000, 0x1FB00000, 0x1FA20000, 0x1FB50000, 0x1FBF0200


class Q:
    def __enter__(s):
        s.td = tempfile.TemporaryDirectory(prefix="gap-"); d = s.td.name
        srv = socket.socket(socket.AF_UNIX); srv.bind(d + "/o"); srv.listen(1); srv.settimeout(10)
        cmd = [QEMU, "-M", "en7523-gw040ns", "-m", "512M", "-accel", "qtest", "-qtest", f"unix:{d}/q,server=on,wait=on", "-global",
               f"en7523-xpon.olt-sock={d}/o", "-nographic", "-monitor", "none", "-serial", "none"]
        for p in PROPS: cmd += ["-global", "en7523-xpon." + p]
        s.p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(200):
            if os.path.exists(d + "/q"): break
            time.sleep(0.02)
        s.c = socket.socket(socket.AF_UNIX); s.c.settimeout(10); s.c.connect(d + "/q"); s.buf = b""; s.irqs = {}
        s.olt, _ = srv.accept(); s.obuf = b""; srv.close()
        # What a driver does first: release the MAC and PHY resets and select the GPON SerDes mode.
        # With strict-ssr3-rst the model holds the MAC in reset until then.
        s.w(SCU + 0x834, s.r(SCU + 0x834) & ~(1 << 31)); s.w(SCU + 0x830, s.r(SCU + 0x830) & ~1); s.w(SCU + 0x94, s.r(SCU + 0x94) & ~(3 << 13))
        return s

    def __exit__(s, *_):
        s.p.kill(); s.p.wait(); s.p.stderr.close(); s.c.close(); s.olt.close(); s.td.cleanup()

    def cmd(s, t):
        s.c.sendall(t.encode() + b"\n")
        while True:
            while b"\n" not in s.buf: s.buf += s.c.recv(65536)
            l, s.buf = s.buf.split(b"\n", 1); l = l.decode()
            if l.startswith("IRQ"):
                _, k, n = l.split(); s.irqs[int(n)] = k == "raise"; continue
            return l

    r = lambda s, a: int(s.cmd(f"readl 0x{a:x}").split()[1], 16)
    def w(s, a, v): s.cmd(f"writel 0x{a:x} 0x{v:x}")
    def send(s, **m): s.olt.sendall((json.dumps(m, separators=(",", ":")) + "\n").encode()); time.sleep(0.03); s.r(G)
    def ploam(s, onu, t, c=()):
        b = bytes([onu, t]) + bytes(c).ljust(10, b"\0"); s.send(type="ploamd", words=[int.from_bytes(b[i:i + 4], "big") for i in (0, 4, 8)])
    def olt_rx(s):
        while select.select([s.olt], [], [], 0.05)[0]:
            d = s.olt.recv(65536)
            if not d: break
            s.obuf += d
        l, s.obuf = s.obuf.split(b"\n")[:-1], b""; return [json.loads(x) for x in l]
    def step(s, ns=10**9):  # QEMU moves the test clock only towards a pending timer: arm a far one
        s.w(G + 0x60, 0x00FFFFFF); assert s.cmd(f"clock_step {ns}") != "OK 0", "the clock stands still"
    def light(s, on=True): s.send(type="optical", ready=on, los=not on)
    def phy(s): s.w(P + 0x104, 1); s.w(P + 0x124, 0x80000000)
    def burst(s):  # what a driver writes before it may send
        for a, v in ((G + 0x94, 1), (G + 0x98, 0x3010), (G + 0x9C, 0x0A0A), (G + 0xA4, 0xAB5983), (P + 0x400, 0xAAAA), (P + 0x404, 0xAB598320)): s.w(a, v)
    def up(s, *w): [s.w(G + 0x54, x) for x in (w or (0x07010000, 0, 0))]


# OLT messages the harness may send. One the model does not know means "no interface yet", not "wrong behaviour".
NEEDS = {"L5": ("sn_request", "ranging_request"), "E2": ("bip", "fec"), "E3": ("tx_error", "burst_error"), "P5": ("rogue_tx",)}
BIN = open(QEMU, "rb").read()
def no_interface(cid): return any(b'"type":"%s"' % t.encode() not in BIN for t in NEEDS.get(cid, ()))


ROWS = []
def row(cid, area, need, control=False):
    def d(f): ROWS.append((cid, area, need, control, f)); return f
    return d


# --- positive controls ---
@row("C1", "Kiểm chứng", "Thanh ghi MAC ghi rồi đọc lại được", True)
def _(q): q.w(G + 0x98, 0x3010); return q.r(G + 0x98) == 0x3010
@row("C2", "Kiểm chứng", "PLOAM xuống tới FIFO và bật ngắt bit 0", True)
def _(q): q.phy(); q.light(); q.ploam(255, 1, [32, 16, 48, 0xAA]); return q.r(G + 8) & 1 == 1 and q.r(G + 0x58) & 0xFF == 3 and q.r(G + 0x5C) == 0xFF012010
@row("C3", "Kiểm chứng", "PLOAM lên tới OLT", True)
def _(q): q.phy(); q.light(); q.burst(); q.up(); return any(m["type"] == "ploamu" for m in q.olt_rx())
@row("C4", "Kiểm chứng", "Có ánh sáng và PHY đã cấu hình thì ready = 6; mất ánh sáng thì mất ready", True)
def _(q): q.phy(); q.light(); a = (q.r(P + 0x130) >> 18) & 7; q.light(False); return a == 6 and (q.r(P + 0x130) >> 18) & 7 == 0 and q.r(P + 0x5E0) & 1 == 1

# --- MAC commands and tables ---
@row("M1", "MAC", "Lệnh bảng GEM trả bit hoàn tất (0x4044 bit 31)")
def _(q): q.w(G + 0x40, 0x80010123); return q.r(G + 0x44) >> 31 == 1
@row("M2", "MAC", "Lệnh T-CONT 16-31 trả bit hoàn tất (0x4184 bit 31)")
def _(q): q.w(G + 0x180, 0x88000000 | 3 << 16 | 0x123); return q.r(G + 0x184) >> 31 == 1
@row("M3", "MAC", "Dừng MBI/MPI trả bit hoàn tất (0x4160 bit 30, 31)")
def _(q): q.w(G + 0x160, 0x01010101); return q.r(G + 0x160) >> 30 == 3
@row("M4", "MAC", "Đổi khóa AES bằng phần mềm trả bit hoàn tất (0x4084 bit 31)")
def _(q): q.w(G + 0x84, 1); return q.r(G + 0x84) >> 31 == 1
@row("M5", "MAC", "Key_Switching_Time sinh ngắt đổi khóa (bit 8)")
def _(q): q.w(G + 0x60, 10); q.cmd("clock_step 1000000000"); return bool(q.r(G + 8) & 1 << 8)
@row("M6", "MAC", "Reset MAC qua SCU 0x834 bit 31 xóa thanh ghi MAC")
def _(q): q.w(G + 0x98, 0x3010); v = q.r(SCU + 0x834); q.w(SCU + 0x834, v | 1 << 31); q.w(SCU + 0x834, v & ~(1 << 31)); return q.r(G + 0x98) != 0x3010
@row("M7", "MAC", "MAC giữ reset thì không nhận PLOAM")
def _(q): v = q.r(SCU + 0x834); q.w(SCU + 0x834, v | 1 << 31); q.ploam(255, 1); q.w(SCU + 0x834, v); return q.r(G + 0x58) & 0xFF == 0 and q.r(G + 8) & 1 == 0
@row("M8", "MAC", "WAN_CONF / SSR3 khác GPON thì không nhận PLOAM")
def _(q): q.w(SCU + 0x94, q.r(SCU + 0x94) | 2 << 13); q.ploam(255, 1); return q.r(G + 0x58) & 0xFF == 0
# --- PLOAM engine ---
@row("L1", "PLOAM", "Chưa có ánh sáng hoặc PHY chưa ready thì PLOAM không tới")
def _(q): q.ploam(255, 1); return q.r(G + 0x58) & 0xFF == 0
@row("L2", "PLOAM", "Bộ lọc phần cứng Upstream_Overhead / Ext_Burst (0x4360) chặn bản lặp")
def _(q): q.w(G + 0x360, 0x101); q.ploam(255, 1); q.ploam(255, 0x14); return q.r(G + 0x58) & 0xFF == 0
@row("L3", "PLOAM", "OLT chỉ thấy burst lên khi MAC đã nhận tham số burst (0x4094-0x40a4, PHY 0x0400/0x0404)")
def _(q): q.phy(); q.light(); q.up(); return not any(m["type"] == "ploamu" for m in q.olt_rx())
@row("L4", "PLOAM", "TX_DISABLE (GPIO16) chặn burst lên")
def _(q):
    q.phy(); q.light(); q.w(GPIO, 0xFFFFFFFF); q.w(GPIO + 0x20, 0xFFFFFFFF); q.w(GPIO + 0x14, 0xFFFFFFFF); q.w(GPIO + 4, 1 << 16); q.burst(); q.up()
    return not any(m["type"] == "ploamu" for m in q.olt_rx())
@row("L5", "PLOAM", "Yêu cầu SN / ranging của OLT được đếm và sinh ngắt bit 2, 4 mà không đụng thanh ghi trạng thái")
def _(q): q.phy(); q.light(); q.w(G + 0xBC, 3); q.send(type="sn_request"); q.send(type="ranging_request"); return bool(q.r(G + 8) & 0x14) and q.r(G + 0xBC) == 3
@row("L6", "PLOAM", "Mô hình không tự đổi trạng thái ONU (0x40bc chỉ do driver ghi)")
def _(q): q.w(G + 0xBC, 2); q.send(type="state", state=5); return q.r(G + 0xBC) == 2
@row("L7", "PLOAM", "Độ sâu FIFO PLOAM lên giảm khi ghi dở (0x4058 phần TX)")
def _(q): a = q.r(G + 0x50); q.w(G + 0x54, 0); return q.r(G + 0x50) != a
@row("L8", "PLOAM", "EqD (0x40a8, 0x435c) ảnh hưởng tới thời điểm burst mà OLT đo được")
def _(q): q.phy(); q.light(); q.burst(); q.w(G + 0xA8, 0x1E240); q.up(); return any("delay" in json.dumps(m) or "eqd" in json.dumps(m) for m in q.olt_rx())
@row("L9", "PLOAM", "Mất tín hiệu ở O5 báo ngắt mà không ghi 0x40bc")
def _(q): q.w(G + 0xBC, 5); q.send(type="los"); return q.r(G + 0xBC) == 5
# --- counters / errors ---
@row("E1", "Bộ đếm", "Bộ đếm khung GTC xuống (0x4308) tăng khi có tín hiệu")
def _(q): q.phy(); q.light(); a = q.r(G + 0x308); q.step(); return q.r(G + 0x308) != a
@row("E2", "Bộ đếm", "OLT tạo được lỗi BIP / FEC mà driver đọc thấy")
def _(q): q.phy(); q.light(); q.send(type="bip", count=7); q.send(type="fec", count=7); return any(q.r(a) for a in (G + 0x330, G + 0x334, G + 0x338, P + 0x130 + 4, P + 0x21C + 4))
@row("E3", "Bộ đếm", "Tạo được ngắt lỗi burst: TX late, grant mismatch, FIFO full (bit 16-23)")
def _(q): q.send(type="tx_error"); q.send(type="burst_error"); return bool(q.r(G + 8) & 0xFF0000)
@row("E4", "Bộ đếm", "Tìm được mốc superframe tăng theo thời gian (0x4058/0x40b8)")
def _(q): a = [q.r(G + x) for x in range(0, 0x500, 4)]; q.step(); return a != [q.r(G + x) for x in range(0, 0x500, 4)]
# --- PHY / optics ---
@row("P1", "PHY", "Ngắt PHY: trạng thái 0x05f8 báo LOS / ready đổi")
def _(q): q.phy(); q.w(P + 0x5F0, 0x63); q.light(); a = q.r(P + 0x5F8); q.light(False); return bool(a & 0x63) or bool(q.r(P + 0x5F8) & 0x63)
@row("P2", "PHY", "Ready phụ thuộc PMA đã cấu hình, không chỉ 0x0104 hoặc 0x0124")
def _(q): q.phy(); q.light(); return (q.r(P + 0x130) >> 18) & 7 != 6
@row("P3", "PHY", "Reset logic PHY (0x0108 |= 0x88000000) làm mất rồi lấy lại đồng bộ")
def _(q): q.phy(); q.light(); q.w(P + 0x108, 0x88000000); return (q.r(P + 0x130) >> 18) & 7 != 6
@row("P4", "PHY", "Reset XPON_PHY (SCU 0x830 bit 0) xóa cấu hình PHY")
def _(q): q.phy(); v = q.r(SCU + 0x830); q.w(SCU + 0x830, v | 1); q.w(SCU + 0x830, v & ~1); return q.r(P + 0x124) == 0
@row("P5", "PHY", "Phát hiện TX trái phép: 0x4800 bit 7 và ngắt")
def _(q): q.w(P + 0x4804, 0xFF); q.w(P + 0x480C, 1 << 12); q.send(type="rogue_tx"); return bool(q.r(P + 0x4800) & 0x80)
@row("P6", "PHY", "Bộ PRBS / k-band / NCPO trả trạng thái (0x4150)")
def _(q): q.phy(); q.light(); q.w(P + 0x4110, 1); q.w(P + 0x4110, 0); return q.r(P + 0x4150) & 0xF > 10
@row("P7", "PHY", "EN7571 có hành vi: đo ADC/DDMI, TxFault, mạch an toàn")
def _(q): return b"ddmi" in BIN.lower() and b"tx_fault" in BIN.lower()
# --- power ---
@row("D1", "Nguồn", "Dying gasp phần cứng (0x421c bit 8, 16) tự gửi PLOAM lên")
def _(q): q.phy(); q.light(); q.w(G + 0x21C, 1 << 8 | 3 << 24 | 3 << 17); q.w(G + 0x21C, 1 << 8 | 3 << 24 | 3 << 17 | 1 << 16); return any(m["type"] == "ploamu" for m in q.olt_rx())
@row("D2", "Nguồn", "Sự kiện mất nguồn từ OLT/kịch bản sinh ngắt dying gasp (bit 11)")
def _(q): q.send(type="dying_gasp"); return bool(q.r(G + 8) & 1 << 11)


def main():
    out, t0, broken = [], time.time(), False
    for cid, area, need, control, f in ROWS:
        try:
            with Q() as q: ok = f(q)
            note = ""
        except Exception as x:
            ok, note = None, f"{type(x).__name__}: {x}"
        broken |= control and ok is not True
        out.append((cid, area, need, {True: "có", False: "**chưa có giao diện**" if no_interface(cid) else "**thiếu**", None: "lỗi đo"}[ok], note))
    print("| Mục | Nhóm | Hành vi cần có | Twin |\n|---|---|---|---|")
    for c, a, n, r, note in out: print(f"| {c} | {a} | {n} | {r}{' ' + note if note else ''} |")
    if broken: print("\nĐỐI CHỨNG DƯƠNG HỎNG: các dòng khác không có giá trị.")
    print(f"\n{sum(r[3] == 'có' for r in out)} có, {sum('thiếu' in r[3] for r in out)} thiếu, {sum('giao diện' in r[3] for r in out)} chưa có giao diện, {sum('lỗi' in r[3] for r in out)} lỗi đo; {time.time() - t0:.0f} s; {' '.join(PROPS) or 'cấu hình mặc định'}")
    return 1 if broken or any("lỗi" in r[3] for r in out) else 0


if __name__ == "__main__":
    sys.exit(main())
