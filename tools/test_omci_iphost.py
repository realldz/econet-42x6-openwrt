#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""omci-iphost against a made-up MIB, netifd and nft: which interface it makes
from what the OLT sets, and what the OLT gets to read.

Needs the ucode interpreter; UCODE names it if it is not in the PATH, UCODE_LIB
the directory of its fs module.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

FILES = (pathlib.Path(__file__).resolve().parent.parent /
         "openwrt/omci/packages/omci-agent/files")
UCODE = os.environ.get("UCODE") or shutil.which("ucode")
MAC = "02000000ab01"

# One file holds the state of the world; each poll plays one step of the test.
MODULES = {
    "omci": """
import * as fs from 'fs';
const W = '@/world';
function world() { return json(fs.readfile(W)); }
function save(w) { fs.writefile(W, sprintf('%J', w)); }
export function error() { return { message: 'stub' }; };
export function status(d) { return { ifindex: world().ifindex }; };
export function mib_list(d) { return world().mib; };
export function mib_get(d, c, e) {
	for (let o in world().mib) if (o.class_id == c && o.entity_id == e) return o;
	return null;
};
const LEN = [ 1, 6, 25, 4, 4, 4, 4, 4, 4, 4, 4, 4, 4, 25, 25, 2 ];
export function mib_set(d, c, e, mask, data) {
	let w = world(), o = null, out = '', at = 0;
	for (let x in w.mib) if (x.class_id == c && x.entity_id == e) o = x;
	if (!o) { o = { class_id: c, entity_id: e, data: '' }; push(w.mib, o); }
	for (let i, len in LEN) {
		let from = (mask & (0x8000 >> i)) ? data : o.data;
		let part = substr(from, at * 2, len * 2) || '';
		while (length(part) < len * 2) part += '0';
		out += part; at += len;
	}
	o.data = out;
	push(w.log, `mib ${mask}`);
	save(w);
	return true;
};
export function mib_delete(d, c, e) {
	let w = world();
	w.mib = filter(w.mib, o => o.class_id != c || o.entity_id != e);
	save(w);
	return true;
};
""",
    "ubus": """
import * as fs from 'fs';
function world() { return json(fs.readfile('@/world')); }
let failed = null;
export function connect() { return {
	error: () => { let e = failed; failed = null; return e; },
	list: () => [ 'network' ],
	call: (object, method, args) => {
		let w = world(), ret = null;
		failed = null;
		if (method == 'status') { ret = w.iface; if (!ret) failed = 'Not found'; }
		if (method == 'add_dynamic') {
			w.config = args; w.iface = { up: false }; push(w.log, 'add');
		}
		if (method == 'remove') { w.config = null; w.iface = null; push(w.log, 'remove'); }
		fs.writefile('@/world', sprintf('%J', w));
		return ret;
	} };
};
""",
    "uci": """
import * as fs from 'fs';
export function cursor() { return {
	get: () => '0',
	get_all: () => json(fs.readfile('@/world')).settings };
};
""",
    # poll once per run; the program is asked to quit when the world says so
    "uloop": """
import * as fs from 'fs';
let quit;
export function init() {};
export function end() {};
export function signal(name, f) { quit = f; };
export function interval(ms, f) {
	if (fs.readfile('@/ready') == 'done') return;
	for (let n = 1; ; n++) {
		fs.writefile('@/ready', `${n}`);
		let w = fs.popen('read line; echo "$line"', 'r');
		let line = trim(w.read('all'));
		w.close();
		if (line != 'poll') { quit(); fs.writefile('@/ready', 'done'); return; }
		f();
	}
};
export function run() {};
""",
}

NFT = r"""#!/usr/bin/env python3
import json, re, sys
path = "@/nft"
sets = json.load(open(path))
if sys.argv[1] == "-j":
    name = sys.argv[-1]
    if name not in sets:
        sys.exit(1)
    elem = {"elem": sets[name]} if sets[name] else {}
    print(json.dumps({"nftables": [{"metainfo": {}}, {"set": {"name": name, **elem}}]}))
else:
    for line in sys.stdin:
        w = line.split()
        if w[0] == "flush":
            sets[w[4]] = []
        else:
            sets[w[4]].append(w[6])
    json.dump(sets, open(path, "w"))
"""

failed = 0


def check(what, got, want):
    global failed
    good = got == want
    print(("ok   " if good else "FAIL ") + what + ("" if good else f": {got!r}, not {want!r}"))
    failed += not good


class Board:
    def __init__(self, root, **settings):
        self.root = root
        (root / "lib").mkdir(parents=True)
        (root / "bin").mkdir()
        for name, body in MODULES.items():
            (root / "lib" / f"{name}.uc").write_text(body.replace("@", str(root)))
        nft = root / "bin/nft"
        nft.write_text(NFT.replace("@", str(root)))
        nft.chmod(0o755)
        for name, index in ("lo", 1), ("pon", 7):
            d = root / "sys/class/net" / name
            d.mkdir(parents=True)
            (d / "ifindex").write_text(f"{index}\n")
            (d / "address").write_text(":".join(MAC[i:i + 2] for i in range(0, 12, 2)) + "\n")
        self.world = {"ifindex": 7, "mib": [], "log": [], "iface": None,
                      "config": None, "settings": settings}
        self.sets(omci_host=[], omci_ping=[], omci_trace=[])
        self.save()
        program = (FILES / "usr/sbin/omci-iphost").read_text()
        (root / "omci-iphost").write_text(program.replace("/sys/", f"{root}/sys/"))
        lib = ["-L", os.environ["UCODE_LIB"]] if "UCODE_LIB" in os.environ else []
        self.run = subprocess.Popen(
            [UCODE, "-L", str(root / "lib"), *lib, str(root / "omci-iphost")],
            stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env={**os.environ, "PATH": f"{root}/bin:{os.environ['PATH']}"})
        self.turn = 0
        self.wait()

    def wait(self):
        self.turn += 1
        ready = self.root / "ready"
        def is_ready():
            return ready.exists() and ready.read_text() in (str(self.turn), "done")
        while not is_ready():
            # it may have written "done" and left since the last look
            if self.run.poll() is not None and not is_ready():
                sys.exit("omci-iphost ended: " + self.run.stderr.read())
        self.world = json.loads((self.root / "world").read_text())

    def save(self):
        (self.root / "world").write_text(json.dumps(self.world))

    def poll(self, line="poll"):
        self.world["log"] = []
        self.save()
        self.run.stdin.write(line + "\n")
        self.run.stdin.flush()
        self.wait()

    def quit(self):
        self.poll("quit")
        self.run.wait(5)
        check("no messages", self.run.stderr.read(), "")

    def sets(self, **sets):
        (self.root / "nft").write_text(json.dumps(sets))

    def nft(self):
        return json.loads((self.root / "nft").read_text())

    @property
    def host(self):
        return next((o for o in self.world["mib"] if o["class_id"] == 134), None)

    def olt(self, offset, value):
        """The OLT sets an attribute of the IP host."""
        d = self.host["data"]
        self.host["data"] = d[:offset * 2] + value + d[offset * 2 + len(value):]
        self.save()

    def me(self, class_id, entity_id, data="", **more):
        self.world["mib"].append({"class_id": class_id, "entity_id": entity_id,
                                  "data": data, **more})


def rule(outer, inner, pbit, vid):
    return {"filter_outer_pbit": outer, "filter_inner_pbit": inner,
            "treat_inner_pbit": pbit, "treat_inner_vid": vid}


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = pathlib.Path(tmp)

        b = Board(tmp / "a", enabled="1")
        check("the host is there with the MAC address", b.host["data"][:14], "00" + MAC)
        b.poll()
        check("no stack, no interface", b.world["config"], None)

        # Ping, and a static address behind the filter of the host's bridge
        b.me(47, 0x21, "000201040000" + "00" * 17)
        b.me(47, 0x22, "000202030031" + "00" * 17)
        b.me(47, 0x12, "000102030030" + "00" * 17)
        b.me(84, 0x22, vlan_filter={"entries": [{"vid": 46}]})
        b.me(84, 0x12, vlan_filter={"entries": [{"vid": 100}]})
        b.olt(0, "0a")
        b.poll()
        check("no address, no interface", b.world["config"], None)
        b.olt(32, "0a0a0a02" "ffffff00" "0a0a0a01")
        b.poll()
        static = {"name": "omci_iphost", "device": "pon.46", "ip4table": "134",
                  "peerdns": False, "delegate": False, "proto": "static",
                  "ipaddr": ["10.10.10.2"], "netmask": "255.255.255.0",
                  "gateway": "10.10.10.1"}
        check("static address in the VLAN of the bridge", b.world["config"], static)
        b.world["iface"] = {"up": True, "ipv4-address": [{"address": "10.10.10.2", "mask": 24}]}
        b.poll()
        check("ping, no traceroute", b.nft(),
              {"omci_host": ["10.10.10.2"], "omci_ping": ["10.10.10.2"], "omci_trace": []})
        check("nothing done twice", b.world["log"], [])
        b.sets(omci_host=[], omci_ping=[], omci_trace=[])
        b.poll()
        check("after a reload of the firewall", b.nft()["omci_ping"], ["10.10.10.2"])
        b.sets()
        b.poll()
        check("without a firewall", b.nft(), {})
        b.sets(omci_host=[], omci_ping=[], omci_trace=[])
        b.world["iface"] = None
        b.poll()
        check("after a restart of netifd", b.world["config"], static)

        # DHCP, with an identifier and the VLAN from class 171
        b.me(171, 1, extended_vlan={"association_type": 2, "associated_me": 0,
                                    "rules": [rule(15, 15, 0, 99)]})
        b.me(171, 2, extended_vlan={"association_type": 3, "associated_me": 0,
                                    "rules": [rule(14, 14, 15, 0), rule(15, 14, 15, 0),
                                              rule(15, 15, 6, 47)]})
        b.olt(0, "0d")
        b.olt(7, b"ONU 10".hex() + "00" * 19)
        b.poll()
        check("DHCP", (b.world["log"][:2], b.world["config"]),
              (["remove", "add"], {
                  "name": "omci_iphost", "device": "pon.47", "ip4table": "134",
                  "peerdns": False, "delegate": False, "proto": "dhcp",
                  "hostname": "*", "clientid": b"ONU 10".hex()}))
        check("no address yet", b.host["data"][104:144], "00" * 20)
        b.world["iface"] = {
            "up": True, "ipv4-address": [{"address": "172.16.5.9", "mask": 20}],
            "route": [{"target": "0.0.0.0", "mask": 0, "nexthop": "172.16.0.1"}],
            "inactive": {"dns-server": ["9.9.9.9", "8.8.4.4"], "dns-search": ["olt.example"]},
            "data": {"hostname": "a-name-that-is-longer-than-25"}}
        b.poll()
        d = b.host["data"]
        check("addresses for the OLT", d[104:144], "ac100509" "fffff000" "ac100001" "09090909" "08080404")
        check("domain", bytes.fromhex(d[144:194]), b"olt.example" + bytes(14))
        check("host name", bytes.fromhex(d[194:244]), b"a-name-that-is-longer-tha")
        check("what the OLT set stays", d[64:88], "0a0a0a02" "ffffff00" "0a0a0a01")
        check("traceroute, no ping", (b.nft()["omci_ping"], b.nft()["omci_trace"]), ([], ["172.16.5.9"]))
        b.poll()
        check("told once", b.world["log"], [])
        b.world["iface"]["up"] = False
        b.world["iface"]["ipv4-address"] = []
        b.poll()
        check("lease lost", (b.host["data"][104:112], b.nft()["omci_host"]), ("00" * 4, []))

        # The driver goes and comes back
        b.world["mib"] = []
        b.poll()
        check("a new MIB", (b.world["config"], b.host["data"][:14]), (None, "00" + MAC))
        b.olt(0, "09")
        b.poll()
        check("without a VLAN", b.world["config"]["device"], "pon")
        b.quit()
        check("nothing left", (b.world["config"], b.host), (None, None))

        b = Board(tmp / "b", enabled="1", vlan="30")
        b.olt(0, "09")
        b.poll()
        check("VLAN of the user", b.world["config"]["device"], "pon.30")
        b.quit()

    print(f"{failed} failed")
    return failed != 0


if __name__ == "__main__":
    if not UCODE:
        sys.exit("test_omci_iphost: needs ucode, which is not in the PATH")
    sys.exit(main())
