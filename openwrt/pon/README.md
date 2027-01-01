# PON (xPON + optical frontend) for vGP-42X6V1 -- route A

Source: the community tree
[`Sirherobrine23/airoha_kernel`](https://github.com/Sirherobrine23/airoha_kernel),
branch `airoha_en7523_all` (kernel 6.18.44). This is a *mainline-style
rewrite*, not vendor code. The vendor firmware's own `xpon.ko` is not a
shortcut: it targets kernel 4.4.115, so its ABI does not match 6.18.

**Route A in one paragraph:** the xPON stack is ported into OpenWrt as a
normal kernel patch series that OpenWrt applies by itself during the build.
`940-01`..`940-06` port the Ethernet/PCS glue and stay in the default series.
Everything else needs `--with-pon`: the driver sources in `files/`, the hooks
`930-53`..`930-60`, the EN7523 series `950-*`, the vGP-42X6V1 series
`970-*`, the symbol selection and kmod packages in `buildroot-patches/`, and the
service in `base-files/`. The board device tree describes the hardware
(`en7523-vgp42x6v1.dts` + `en7523-vgp42x6v1-pon.dtsi`).

**State:** tested in simulation and against the vendor firmware. A real
vGP-42X6V1 receives the OLT with it, laser off; nothing has been sent yet. The first use is described in
[docs/gpon-bringup.md](../../docs/gpon-bringup.md), the port itself in
[docs/pon-port.md](../../docs/pon-port.md).

## 1. Where everything lives

| Piece | Location | Applied/selected by |
|---|---|---|
| xPON Kconfig/Makefile hooks (`net/`, `drivers/net/`, `drivers/net/ethernet/airoha/`, `drivers/phy/airoha/`) | `patches-6.18/930-53`..`930-59` | `--with-pon` (two of them source `Kconfig` files that come from `files/`) |
| `MODULE_LICENSE` for `net/xpon/oam` | `patches-6.18/930-60` | `--with-pon` |
| xPON MAC/PHY, OMCI and optical driver sources | `files/` ([README](files/README.md) names the commit) | `apply-pon.sh --with-pon` |
| Ethernet/PCS port (`airoha_eth` hooks, NPU shim, PCS API, `airoha_wed.h` forward decl.) | `.../patches-6.18/940-01`..`940-06` + `overlay/drivers/net/ethernet/airoha/airoha_wed.h` (via `apply-pon.sh`) | OpenWrt + `scripts/apply-overlay.sh` |
| EN7523 bring-up and fixes, shared with the VNPT GW040-NS port, without its NPU and WED part (`950-43`, `47`, `52`, `53`) | `patches-6.18/950-*`, `963` | `--with-pon` |
| What the vGP-42X6V1 needs on top, standard conformance and fixes | `patches-6.18/970-*` | `--with-pon` |
| `/etc/init.d/gpon`, `gpon-report`, `gpon-test`, emergency-stop hook | `base-files/` | `apply-pon.sh --with-pon` |
| pinctrl + reset-pulse prerequisites | `.../patches-6.18/202-29`, `202-30` | OpenWrt, during the build |
| Symbol selection + kmod packages | `buildroot-patches/0007-target-airoha-enable-xpon.patch` (and `0006` for the optical frontend) | `scripts/apply-overlay.sh --with-pon` |
| Board device tree (GDM2, `xpon`, `xpon_phy`, `pon_pcs`, `scu_reg`, `bob` + `gpon_serial` cell) | `../overlay/target/linux/airoha/dts/en7523-vgp42x6v1{,-pon}.dtsi` | `scripts/apply-overlay.sh` |
| Kernel `.config` symbols (6× `=m`, written by `0006` and `0007`) | `buildroot-patches/` | nothing sets them without `--with-pon`; `scripts/build-firmware.sh` refuses a build that asks for them without it |
| OMCI userspace (`omci-agent`, `luci-app-omci`, canonical UAPI) | `../omci/` | `../omci/apply-omci.sh` (called by `scripts/apply-overlay.sh`) |

`0006` and `0007` are **buildroot** patches -- they write the six symbols into
`target/linux/airoha/en7523/config-6.18` and declare the kmod packages -- so they are
not part of the kernel patch series and they used not to be here: they were steps 6
and 7 of the *default* series, which meant an M2 build asked the kernel for `net/xpon/`
and `drivers/net/optical/` and died 18 seconds into `target/linux/compile`, after 44
minutes of toolchain work. An M2 image is defined by having no optical and no xPON
code at all, so they now live in `buildroot-patches/` and `--with-pon` is what applies
them. See [docs/ci.md](../../docs/ci.md), trap 10.

Without `--with-pon`, `apply-pon.sh` stages one file: the `airoha_wed.h` stub that
`airoha_eth.c` includes and that this kernel does not have. Run it through
`scripts/apply-overlay.sh`.

### The `970` series

One change per patch; the commit messages say why. Origin, scope and test state of every patch:
[docs/research/PATCHES.md](../../docs/research/PATCHES.md). In short:

| Patches | What |
|---|---|
| `01`..`03`, `27`, `39` | PHY: oscillators per board (`airoha,pma-ncpo`), downstream counters, interrupt, status dump without `0x021c`, restart in every state but ready |
| `04`..`15`, `25`, `26` | MAC and PLOAM: link loss, emergency stop, MPI around a reset, burst overhead, address checks, dying gasp, whole messages |
| `16`..`18`, `29` | EN7571: I2C errors, safety latches, optional software loop |
| `19`..`24`, `28` | OMCI against G.988: MIB sync, attributes, alarms, performance counters, untagged frames; KUnit tests; no transmission without a real serial number |
| `30` | emergency stop and listen-only mode as load-time options; listening only is the default |
| `31`, `32` | quieter log while waiting for the OLT; no impossible temperatures |
| `33`..`38` | OMCI: preview groups, multicast GEM ports, reset, partial Set; multicast, rate limits, filters, priorities and an IP host carried out |

Without `airoha,pma-ncpo` the PHY is programmed as before the series, so a
GW040-NS keeps its setup.

## 2. Apply-order rule that bit us

OpenWrt copies `target/linux/<target>/files/` into the kernel tree BEFORE
applying `patches-6.18`. Consequence: files a patch *creates* must not also
be overlaid (the build dies with "already exists"). `pcs-en7523.c` is the
example -- patch `930-46` creates it, so it is deliberately absent from any
overlay list.

## 3. Retired first-generation material

`reference/010`..`033` were the first-generation hook patches (hand-applied
to a prepared kernel tree). `930-55`..`930-58` (plus `930-53`/`930-54` for
optical) supersede them with the same hunks; all of those now live in
`patches-6.18/` behind `--with-pon`, and nothing applies the old ones
anymore. `reference/ref-*` are third-party comparison patches, kept for
evidence, never applied.

## 4. What this gives, and does not give

It builds the full xPON stack. `airoha-xpon` is loaded by `/etc/init.d/gpon`, by
default in `listen` mode: the laser stays off until you ask for it. So does the module
when something else loads it: only `gpon_listen_only=0` lets it send. It does
**not** give a proven PON link on this board. The last run on real hardware, with
the first eight `950` patches, went from O1 to O2 and received nothing; the causes
found since are listed in [docs/pon-port.md](../../docs/pon-port.md) section 22.

**Hazards.** Never drive **GPIO 16** (the laser TX-disable line) without
knowing the polarity, and never make it unavailable: an optical transmitter
that fires on a live PON when it should not is a physical hazard to the
operator's eyes and to the upstream network. Follow the order in
[docs/gpon-bringup.md](../../docs/gpon-bringup.md). The laser BOB calibration and the
GPON serial are per-unit data and must never be copied between devices or
committed here. Never write slot A, the factory block or the trailing raw
region of the SPI-NAND -- see
[docs/hardware.md](../../docs/hardware.md).
