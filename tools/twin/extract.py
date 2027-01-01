#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""extract.py IMAGE OUTDIR: header, FIT parts, kernel Image, DTB (dtb and dts), rootfs of a vGP-42X6V1 image.
Reads only. The rootfs of the initramfs image is the cpio inside the kernel."""
import sys, os, lzma, subprocess, hashlib, json, re, struct
src, out = sys.argv[1:3]; os.makedirs(out)
d = open(src, "rb").read(); info = {"file": os.path.basename(src), "size": len(d), "sha256": hashlib.sha256(d).hexdigest()}
o = d.find(b"\xd0\x0d\xfe\xed"); info["fit_offset"] = o
H = struct.unpack(">10I", d[o:o + 40]); b = d[o:o + H[1]]; st = b[H[3]:H[3] + H[8]]; q = H[2]; path = []; nodes = {}
while True:                                                     # flattened device tree, structure block
    t, = struct.unpack(">I", b[q:q + 4]); q += 4
    if t == 1: e = b.index(b"\0", q); path.append(b[q:e].decode()); nodes["/".join(path)] = {}; q = (e + 4) & ~3
    elif t == 2: path.pop()
    elif t == 3:
        l, k = struct.unpack(">2I", b[q:q + 8]); nodes["/".join(path)][st[k:st.index(b"\0", k)].decode()] = b[q + 8:q + 8 + l]; q = (q + 11 + l) & ~3
    elif t == 9: break
info["fit_size"] = H[1]; sha = lambda x: hashlib.sha256(x).hexdigest(); u32 = lambda v: int.from_bytes(v, "big")
if "timestamp" in nodes[""]: info["timestamp"] = u32(nodes[""]["timestamp"])
parts = {}
for path_, n in nodes.items():
    if not re.fullmatch("/images/[^/]+", path_): continue
    name = path_.split("/")[2]
    if "data" in n: data = n["data"]
    elif "data-size" in n:
        pos = o + (u32(n["data-position"]) if "data-position" in n else ((H[1] + 3) & ~3) + u32(n["data-offset"])); data = d[pos:pos + u32(n["data-size"])]
    else: continue
    comp = n.get("compression", b"none\0").rstrip(b"\0").decode()
    raw = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(data) if comp == "lzma" else data
    parts[name] = {"size": len(data), "compression": comp, "sha256": sha(data), "raw_size": len(raw), "raw_sha256": sha(raw), **{k: hex(u32(n[k])) for k in ("load", "entry") if k in n}}
    if name.startswith("kernel"): kern = raw; open(out + "/Image", "wb").write(raw)
    if name.startswith("fdt"):
        open(out + "/board.dtb", "wb").write(raw); subprocess.run(["dtc", "-q", "-s", "-I", "dtb", "-O", "dts", "-o", out + "/board.dts", out + "/board.dtb"], check=True)
info["parts"] = parts; m = re.search(rb"Linux version [^\0\n]*", kern); info["linux"] = m.group().decode() if m else None
sq = d.find(b"hsqs", o + 64) if "squashfs" in src else -1
if sq > 0:
    info["squashfs_offset"] = sq; open(out + "/rootfs.sqfs", "wb").write(d[sq:])
    r = subprocess.run(["unsquashfs", "-q", "-n", "-d", out + "/rootfs", out + "/rootfs.sqfs"], stderr=subprocess.PIPE, text=True)
    # /dev/console cannot be made without the right to; nothing here needs it
    bad = [x for x in r.stderr.splitlines() if x.strip() and "failed to create character device" not in x]
    if bad or r.returncode not in (0, 2): sys.exit("\n".join(bad) or f"unsquashfs: {r.returncode}")
else:
    for magic, dec in ((b"070701", None), (b"\xfd7zXZ\0", lzma.FORMAT_XZ), (b"\x28\xb5\x2f\xfd", "zstd"), (b"\x5d\0\0", lzma.FORMAT_ALONE)):
        for m in re.finditer(re.escape(magic), kern):
            try: c = kern[m.start():] if dec is None else lzma.LZMADecompressor(format=dec).decompress(kern[m.start():]) if dec != "zstd" else subprocess.run(["zstd", "-dcq"], input=kern[m.start():], capture_output=True).stdout
            except lzma.LZMAError: continue
            if c[:6] == b"070701" and len(c) > 1 << 20:
                info["cpio"] = {"at": m.start(), "size": len(c)}; os.mkdir(out + "/rootfs")
                subprocess.run(["cpio", "-idm", "--quiet", "--no-absolute-filenames", "--no-preserve-owner"], input=c, cwd=out + "/rootfs", stderr=subprocess.DEVNULL); break
        if "cpio" in info: break
json.dump(info, open(out + "/info.json", "w"), indent=1); print(json.dumps(info, indent=1))
