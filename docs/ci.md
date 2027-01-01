# CI/CD

Everything the project publishes is built on GitHub. No release asset is uploaded
by hand, and none of the checks below need an OpenWrt tree to run except the build
itself.

## What runs, and when

| Workflow | Trigger | Wall clock |
|---|---|---|
| [`lint.yml`](../.github/workflows/lint.yml) | every push, every pull request, manual | ~25 s |
| [`kernel-patches.yml`](../.github/workflows/kernel-patches.yml) | every push, every pull request, manual | ~3 min |
| [`gpon.yml`](../.github/workflows/gpon.yml) | push to `research/**`, pull requests that touch the PON part, manual | about 30 min; except for pull requests also a complete RAM image, 2-3 h |
| [`build.yml`](../.github/workflows/build.yml) | `workflow_call` from `release.yml`, or manual: one variant, one kind of image | 2-2.5 h |
| [`release.yml`](../.github/workflows/release.yml) | a `v*` tag, or manual with the inputs below | resolve 5 s, then two builds in parallel, then release + `gh-pages` |

`build.yml` has no `push` trigger on purpose: it produces the artifacts, and
`release.yml` decides what they mean and whether they are published.

The runners are pinned to `ubuntu-24.04` rather than `ubuntu-latest`. GitHub
announced on 2026-10-14 that the `ubuntu-latest` label starts moving to Ubuntu 26
on 2026-10-19; a build here takes two and a half hours, and a host distribution
that silently changes the compiler or the autotools underneath it produces a
failure nobody would connect to the runner. The label change is then a deliberate
commit, not a surprise in the middle of a release.

## Why a release is two builds, not one

An image whose kernel carries the initramfs embedded cannot be the persistent
image, because of how the split works: `mtdsplit_fit` derives the kernel partition
as `round_up(FIT totalsize, erase block)` and then finds the rootfs after the FIT.
This board's kernel partition (`mtd4`) is `0x3A0000` = 3801088 bytes. Measured on
such a build: the squashfs landed at `0x760000` and the image was 12,058,913 bytes
instead of 9,437,473 with the squashfs at `0x3A0000` -- an image `sysupgrade`
cannot split correctly.

`--initramfs` changes the kernel, so one build cannot yield both kinds. `release.yml`
therefore runs `build.yml` twice, in parallel, on separate runners: one for
`initramfs`, one for `sysupgrade`. The wall-clock cost is one build.

The Image Builder belongs to the *sysupgrade* job for the same reason: the tarball
bundles the kernel that was just built, so a tarball from the initramfs tree would
hand every image it produces an initramfs-embedded kernel.

## The gates, in the order they run

| Gate | What it catches |
|---|---|
| `tools/check_workflows.py` | Invalid YAML, a `run:` block that does not parse, and an expression that uses a context GitHub does not allow there. The last one is why this exists: `env:` at job level cannot use `runner`, and GitHub cancels the *entire file* for it -- no job, no line number, just "This run likely failed because of a workflow file issue". |
| `tools/check_patches.py` | A hunk header that disagrees with its body. `git apply` reads exactly as many body lines as the header promised and exits 0 for the remainder, so an under-counting header drops the tail of a hunk silently: that is how `CONFIG_I2C_MT7621=y` once went missing from an image while every check stayed green. |
| `tools/check_patches_apply.py` | The series not applying to a clean tree at the pinned revision -- well-formed and applicable are different properties. It fetches every file the series touches from `raw.githubusercontent.com` at `OPENWRT_COMMIT`, applies the patches in the order `apply-overlay.sh` uses, and stops at the first refusal. About ten seconds, against hours for a build. If the network is unavailable it prints `SKIPPED` and exits 0: that is not a patch problem, but it is never silent. |
| `tools/test_check_patches_apply.sh` | The gate above failing to fail. It plants a patch whose context does not exist and one shaped like the patch that broke this pipeline, and asserts both are refused by name. |
| `tools/test_publish_packages.sh` | The package publisher's failure paths and both source layouts. 42 checks, no OpenWrt tree. It covers the case a real tree found and no fixture had: one kernel published under several version strings (`6.18.54`, `6.18.54.7.2`, `6.18.54.2026.09.01~be5ce791`), which an earlier publisher refused as "more than one kernel". |
| `tools/test_build_firmware.sh` | `set_cfg`/`set_cfg_off`, the option parser, including `-jN`, the `--kmods` seeds and the `--kmods-exclude` that turns one off, the post-defconfig effect checks, the failure report itself -- including the top-level form of its re-run, checked against a fake `make`, because nothing before a failure exercises it -- and `check_target_kernel_config`. |
| `tools/check_kernel_sources.py` | A `source` line in the prepared kernel's Kconfig that points at a path the tree does not have. It resolves every `source` in the prepared kernel, skips the kernel's own `$(SRCARCH)` lines, and fails naming the file and the line: 1888 Kconfig files, about one second. `kernel-patches.yml` runs it in a step named "Every Kconfig source in the prepared kernel resolves", immediately after `target/linux/prepare`. The config-symbol check above cannot see this class -- it inspects the contents of `config-6.18`, and a dangling `source` line is not a symbol. |
| `tools/test_check_kernel_sources.sh` | The checker above failing to fail: 11 checks, including a planted dangling source that must be named by file and line, the kernel's own `$(SRCARCH)` line that must be left alone, and an OpenWrt tree with no prepared kernel, which is a usage error rather than a pass. `lint.yml` runs it. |
| `tools/check_kmods.py` | The module archive being narrower than the release promises. An archive can only hold what the build selected, and this target is `source-only`, so there is no OpenWrt feed to fall back on: `v0.1.0-m2` published 46 modules and no `kmod-wireguard`, which a user meets as a 404 from a repository that was built correctly (trap 12). It reads `.config`, and the kernel's `.config.override` when the kernel stage has run. `kernel-patches.yml` runs it after a `--kmods all` defconfig on a *fresh* configuration, which is what a release build starts from: MEASURED, run `39219228917`, 45 kmod packages `=y` and 1110 `=m`, against `--min-kmods 1000`. `build.yml` runs it after the publisher, before anything reaches `gh-pages`. |
| `tools/test_check_kmods.sh` | The checker above failing to fail, against fake trees: 28 checks, including the two mistakes its first draft made -- counting `# CONFIG_PACKAGE_kmod-wireguard is not set` as selected, and looking for the kernel symbol in `target/linux/airoha/en7523/config-6.18`, which does not list it and must not (trap 12). `lint.yml` runs it. |
| `tools/check_dts_mac.py` | The board reading its own identity from flash: the U-Boot environment at 0x7C000 declared as an `nvmem-cells` + `fixed-layout` partition, so the nvmem device mtdcore attaches to the MTD partition itself carries a `ethaddr@19f` `mac-base` cell read straight from the flash dump (the `u-boot,env` platform-driver form loses the of_node lookup to that very nvmem device -- proven on hardware), GDM1/lan1-4/the two Wi-Fi bands each asking the cell for a distinct documented index, no `mac-address` left in the DTS, and no `u-boot,env` compatible left on the partition. With `--dump mtd0.bin` it recomputes the CRC32 and prints the address every interface would end up with. |
| `tools/test_check_dts_mac.sh` | The checker above failing to fail: 18 cases on a copy of the real DTS -- an erase-block sized window, a partition appended after it, a cell node the lookup cannot find, a renamed cell that no longer matches its reg, a cell that cannot take an index, a cell without the `mac-base` fixup, a binary-sized cell, two consumers on one index, a `mac-address` baked in again, no Wi-Fi device node, and five dumps (right CRC32, a bare 16 KiB window, wrong CRC32, moved `ethaddr`, no `ethaddr`). `lint.yml` runs it. |
| `kernel-patches.yml` | The kernel patch series not applying, and a target kernel config that asks for modules this repository does not carry. This is the one gate that needs an OpenWrt tree and the one no check in this repository can replace: the series is applied *inside* the kernel build, against kernel sources, so `check_patches_apply.py` is blind to it by construction -- which is how nine patches that modified files the repository does not carry reached a release build. The job clones the tree, applies the overlay, and runs `BUILD_TARGET=target/linux/prepare`, which reaches the patches in about twenty seconds instead of forty minutes. Since the M2 fix it also runs the config check above, which is what would have caught the six xPON/optical symbols that made an M2 build ask for `net/xpon/`: 59 seconds on run 38931301958, against 44 minutes and an 18-second failure with no log. It then runs the Kconfig source check above on the prepared tree, in about a second, which is what the config check could not see (trap 11). Since the module archive became part of what a release promises, it also re-runs `make defconfig` with `--kmods all` and checks that the modules the archive is meant to hold were really selected (trap 12), and a second time with `--kmods release` and the feeds on, requiring every package name in `scripts/kmods-release.txt` -- that one is what turns a typo in the shipped list into a five-minute failure instead of a two-hour one. It does not compile the kernel, so it cannot catch a compile error, and it cannot see the FIT grow: only a release build's flash gate measures that (trap 16). |
| `tools/verify_build.py` | Run after the build: the FIT load and entry addresses must match where the kernel is linked, and the image must carry no debug breadcrumbs. |
| `tools/verify_image.py` | Run after the build on the persistent image: a squashfs superblock must exist and start inside the kernel partition. This is the gate that keeps an unsplittable image out of a release. |

The lint workflow also runs `bash -n` over every shell file, `py_compile` over
every Python file, `shellcheck` (advisory), a CRLF scan and an advisory non-ASCII
report. CRLF is worth its own line: a patch file converted to CRLF stops matching
every LF context in the tree it is applied to.

## The package repository

Kernel modules cannot come from OpenWrt for this board: `airoha/en7523` is
`FEATURES:=source-only`, which is how OpenWrt's builders decide not to publish a
package feed for a target, and a module loads only into the exact kernel it was
built against. Userspace packages are unaffected and install from the generic
`arm_cortex-a7` feeds.

`scripts/publish-packages.sh` assembles a repository per release tag:

```
<tag>/kmods/<kernel>/packages.adb + *.apk
<tag>/packages/<arch>/<feed>/...            only with --with-feeds
<tag>/metadata.json  <tag>/install.md
releases.json  index.html  .nojekyll
```

and `release.yml` pushes it to the `gh-pages` branch, which is also what GitHub
Pages serves. Two properties are deliberate:

* **Keyed by tag.** A module from one release is refused by the kernel of another
  ("Invalid module format"), which is the tag in the URL doing its job.
* **Published whole.** The index beside a package directory lists every file in it,
  so copying a subset would publish an index pointing at packages that are not
  there. The source directory itself is *discovered* -- `kmods/<kernel>/` in a
  builder's tree, `packages/` in a plain local build of this target -- and a tree
  with more than one *kernel* under it is refused.
* **One kernel, several version strings, is normal.** A real build of this board
  writes 53 modules named `6.18.54`, 2 named `6.18.54.7.2` (mac80211/cfg80211, which
  append their own backports version) and 5 named `6.18.54.2026.09.01~be5ce791`
  (mt76), all inside the same minute. The kernel is what those names share, it comes
  from the `kernel-*` package in the same directory, and apk tells modules apart by
  their dependency on `kernel (=<version>)` rather than by file name. The publisher
  used to require one name for the whole directory, which no real tree satisfies --
  the refusal below is about the kernel, not about that.

The packages are unsigned; installing them needs `apk add --allow-untrusted`. That
is a deliberate trade: signing means keeping a private key in CI secrets for an
artifact that anybody can rebuild from `scripts/pin.env`. See
[packages.md](packages.md) for the install commands, the raw-host fallback if Pages
is disabled, and how to prove the repository on a board.

## Releasing

```powershell
gh workflow run release.yml --ref main `
  -f tag=v0.1.0-m2 -f variant=m2 -f feeds=false `
  -f publish_release=true -f publish_pages=true
```

| Input | Meaning |
|---|---|
| `tag` | the release tag, created if it does not exist. The tag is what somebody clones to rebuild the images, so it is pinned to the commit the run built. |
| `variant` | `m2` (4x GbE, Wi-Fi 6, LuCI, apk) or `full` (adds the optical frontend and xPON/OMCI). `m2` is what leaves this machine; `full` needs the per-unit BOB calibration blob, see [hardware.md](hardware.md). |
| `kmods` | which kernel modules the release builds and publishes: `all` (the default) selects every module this kernel config can build, `image` only what the image itself needs, and a comma-separated list selects those packages. Either form selects them as `=m`, so they are packaged into the archive and **not** installed into the image. This is what decides whether `apk add kmod-wireguard` works against the release -- see [packages.md](packages.md). |
| `feeds` | publish the userspace feeds to `gh-pages` as well. Off by default: the modules are a few megabytes, the full userspace set hundreds. This does not affect what goes into the image -- the build always installs the feeds. |
| `publish_release` | create or update the GitHub Release (both builds must have succeeded). |
| `publish_pages` | push the package repository to `gh-pages`. |

A tag push (`git push origin v0.1.0-m2`) runs the same thing with the defaults, so
the tag and the release always agree.

Then check what the run actually published, rather than that it went green:

```sh
python3 tools/verify_publish.py v0.1.0-m2
```

It reads the release and its assets, the `gh-pages` branch and the live Pages URLs a
board would fetch, and exits non-zero on any missing piece. On `v0.1.0-m2` (run
`38939207748`) that is 20 checks: the four release assets, the sysupgrade image at
9,437,480 B, the Image Builder at 47,340,172 B, `releases.json` listing the tag,
`install.md` naming the kmod directory, and 46 `kmod-*.apk` beside
`kernel-6.18.54~ba6507fb3e4420e857c74d5e042e6c5e-r1.apk` on the branch.

The last of those is the check that matters and the one that is easy to get wrong:
an apk index on main is the binary ADB format (it begins `ADBd`), not text with
`P: name` lines. The first version of this tool parsed it as text and reported zero
kernel modules for a repository holding 46 of them, so the count now comes from the
branch listing and from `metadata.json`.

The branch listing has its own limit: the contents API returns at most 1000 entries
per directory, and a full `--kmods all` archive publishes about 1150 files into one,
so the listing comes from the git tree of the branch and a truncated answer is a
failure rather than a smaller count. That limit was found by reading the tool against
the 46-module release, not by a release failing on it -- the arithmetic is the only
thing that made it visible.

## What has gone wrong here

Each of these cost a run before it was fixed, and each has a check above that now
catches it locally:

1. `git clone <openwrt> openwrt` inside the checkout: this repository has an
   `openwrt/` directory, so the clone always failed. The tree is fetched outside
   the workspace instead.
2. No step ran `./scripts/feeds update/install`. A freshly cloned tree has no
   `feeds/`, so `make defconfig` dropped `CONFIG_PACKAGE_luci` without a word and
   the image shipped with no web UI.
3. The Image Builder was built by the initramfs job, giving every image it produced
   an initramfs-embedded kernel.
4. `--no-initramfs` unset the symbol instead of writing `# ... is not set`, so a
   stale `=y` survived `make defconfig`.
5. The Image Builder tarball was collected from `dist/`, where only
   `build-imagebuilder.sh` copies it.
6. `runner` in a job-level `env:` (see the gate table above).
7. The workflow and the documentation both passed `-j4`, and the script accepted
   only `-j 4`. Both sides were wrong in the same direction, which is why neither
   caught it.
8. Patch 0006 was refused by `git apply` although every context line it searched
   for was present in the tree, byte for byte. Its hunk inserted at the end of a
   context block that, in a clean tree, is the middle of another block: a position
   from the tree the patch was written in. `tools/check_patches_apply.py` exists
   because of this one.
9. Nine patches of the kernel series modified files this repository does not carry
   -- `net/xpon/**`, `airoha_xpon.[ch]`, `phy-airoha-xpon.c`, `airoha_gpon_omci.c`
   -- which live in the community `airoha_en7523_all` branch and were in the
   author's local tree. Nothing failed at the overlay step; the failure came
   twenty seconds into `make target/linux/prepare`, as

   ```
   can't find file to patch at input line 4
   No file to patch.  Skipping patch.
   1 out of 1 hunk ignored
   Patch failed!  Please fix .../950-01-...patch!
   ```

   and it cost three runs, because the reason was in `logs/` rather than the
   terminal (see the next section) and because the local gate covers
   `openwrt/patches/`, which is applied to upstream files, and not the kernel
   series. Those nine patches now live in `openwrt/pon/patches-6.18/` and need
   `--with-pon`, see trap 11. (The sources they patch are in `openwrt/pon/files/`
   by now.)

10. An M2 build asked the kernel to build the xPON and optical modules. The package
    list was right -- `packages-m2.append` seeds fifteen packages and no `kmod-xpon`
    -- and the *kernel* config was not: `0006` and `0007` were steps 6 and 7 of the
    default series, and they write six symbols into
    `target/linux/airoha/en7523/config-6.18`:

    ```
    CONFIG_XPON=m
    CONFIG_XPON_OMCI=m
    CONFIG_XPON_OAM=m
    CONFIG_PHY_AIROHA_XPON=m
    CONFIG_AIROHA_XPON_V1=m
    CONFIG_OPTICAL_FRONTEND=m
    ```

    so every build, M2 included, needed `net/xpon/` and `drivers/net/optical/`,
    which only exist in the community branch. `make target/linux/compile` died on
    run 38635021287 after **18 seconds** -- 21:30:50.71 to 21:31:08.74, following 44
    minutes of toolchain work -- and the runner's log held no reason at all: 18
    seconds is too short to compile anything, which is what points at the kernel's
    own configure step. Both patches are buildroot patches (they edit `config-6.18`
    and declare the kmod packages) and now live in
    `openwrt/pon/buildroot-patches/`, applied only with `--with-pon`.
    `build-firmware.sh` refuses to start when a build without `--with-pon` asks for
    any of those six symbols, naming them, so the failure costs seconds instead of
    three quarters of an hour. The lesson is the same shape as 9: "no PON in this
    image" is a claim about the *kernel config*, and a correct package list does not
    make it true.

11. The default series made kconfig `source` two directories this repository does not
    carry. Trap 10's fix removed the six symbols and the next run died the same way:
    about twenty seconds into the kernel's configure step, after the toolchain was
    built, with no reason in the log (run 38931458568, 38 minutes in). What had
    changed was two lines in the kernel's own Kconfig:

    ```
    net/Kconfig:90:              source "net/xpon/Kconfig"
    drivers/net/Kconfig:29:      source "drivers/net/optical/Kconfig"
    ```

    `930-55` adds the first and `930-53` the second, and `net/xpon/` and
    `drivers/net/optical/` exist only in the community `airoha_en7523_all` branch, so
    kconfig stopped at the first of them -- which is what twenty seconds of a kernel
    stage means. Trap 10's check cannot see this class: it inspects the contents of
    `config-6.18`, and a dangling `source` line is not a config symbol. Seven patches
    therefore moved to the xPON set -- `930-53`..`930-59`, applied only with
    `--with-pon` -- which leaves the default series at 22 patches, every one of them
    touching a file that exists upstream, and takes the xPON symbols out of the
    default tree, so an M2 build cannot select them even by accident. The gate that
    fails on this input in about a second, naming the file and the line, is
    `tools/check_kernel_sources.py`, run by `kernel-patches.yml` right after
    `target/linux/prepare` (see the gate table above).

12. A release published a module archive that was missing the modules people ask
    for by name. `v0.1.0-m2` went out with 46 `kmod-*.apk`, every one of them
    correct, and no `kmod-wireguard` -- because an archive holds what the *image*
    selected, and nothing in the M2 package list needs WireGuard. Nothing was
    broken: `apk update` succeeded, the index was valid, and `apk add
    --allow-untrusted kmod-wireguard` came back as a 404 from a repository that had
    been built exactly as asked. The fix is to select more than the image
    needs -- `--kmods all` sets
    `CONFIG_ALL_KMODS=y`: every non-hidden `kmod-*` package then defaults to `=m`
    (`config/Config-build.in:42` declares it, `scripts/package-metadata.pl:371-383`
    gives each generated package `default m if ALL||ALL_NONSHARED||ALL_KMODS`), so
    the module is built and published without being installed into the image. Two
    things about that mechanism are easy to get wrong, and the first draft of the
    checker got both: a kmod package's kernel symbol does **not** have to be added
    to `target/linux/airoha/en7523/config-6.18` (`scripts/package-metadata.pl:83-85`
    writes it into `.config.override`, and `include/kernel-defaults.mk:123-124`
    merges that over the target config, replacing even an explicit
    `# CONFIG_WIREGUARD is not set` in `target/linux/generic/config-6.18`), and that
    merge happens in `make target/linux/compile`, **not** in prepare -- so a tree
    that has only been through prepare has no kernel `.config` at all, and
    `tools/check_kmods.py --require-override` reports a usage error rather than
    passing for lack of evidence. A module selected as `=m` also stays out of the
    image, which is what keeps the 46-module image inside its `0x3A0000` of mtd4
    while the archive grows to the 1110 modules a fresh `--kmods all`
    configuration selects (run `39219228917`).

    The same mechanism has a second half, and it cost a run of its own. `make
    defconfig` keeps the values the `.config` it reads already carries, so
    seeding `CONFIG_ALL_KMODS=y` into a tree an earlier build had configured is
    both present and ineffective: MEASURED, run `39218437654`, which ran
    `build-firmware.sh` twice in one job -- 45 kmod packages `=y`, **0 `=m`**,
    `kmod-wireguard` not set, the flag in `.config` and the seed gate green.
    `build-firmware.sh` now counts the selection after defconfig and refuses one
    that did not happen, and the gate above removes `.config` first, the way a
    fresh clone starts.

13. `--kmods all` reached a kernel module that lives inside a feed *package*
    directory, and the directory built more than the module.
    `CONFIG_ALL_KMODS=y` defaults every non-hidden `kmod-*` package to `=m`
    wherever it is declared, and `feeds/telephony/net/rtpengine` declares
    `kmod-ipt-rtpengine` alongside telephony daemons this board has no use for.
    Selecting the module put the whole directory into `make world`, and run
    `39219693393` died there, fifty minutes into the sysupgrade build:

    ```
    make[3] -C feeds/telephony/net/rtpengine compile
        ERROR: package/feeds/telephony/rtpengine failed to build (build variant: no-transcode).
    ```

    The image and the selection were fine -- the effect check had printed `46
    kernel module(s) =y (in the image), 1149 =m (built and published)` -- and the
    archive that run would have published was complete. What failed is a feed
    package the release never needed. `--kmods-exclude` now names such packages,
    writing them as `# CONFIG_PACKAGE_<name> is not set` before `defconfig`:
    kconfig keeps a value the `.config` already carries, which is trap 12's
    mechanism used in the other direction, and the post-defconfig check refuses a
    selection that kept an excluded package on. The default list holds the one
    measured case, `kmod-ipt-rtpengine` -- a name earns its place by failing a run,
    because excluding a module somebody could have used is a real loss. The
    alternative, restricting `--kmods all` to modules declared in the tree rather
    than in the feeds, was rejected for that reason: it would also drop the ones
    that build (`kmod-v4l2loopback`, `kmod-jool` and `kmod-ovpn-dco` all completed
    in that same run).

14. The failure report printed a reason that was not the reason. `logs/` does not
    exist in a release build (trap 9), so `report_build_failure` re-runs the
    failing directory by hand -- but a feed package path is a symlink into
    `feeds/`, and `make -C package/feeds/telephony/rtpengine` runs that feed's
    Makefile with no `$(INCLUDE_DIR)`, so the re-run died on

    ```
    Makefile:37: /nls.mk: No such file or directory
    ```

    and printed it under "re-running ... with V=s" as though it were the error that
    stopped the release. It is not: `/nls.mk` is what `$(TOPDIR)/rules.mk` expands
    to when `INCLUDE_DIR` is empty, and rtpengine's real compile error was never
    produced -- so trap 13's failure is still unexplained, and what makes it not
    matter is the exclusion rather than a diagnosis. The re-run goes through the
    top-level Makefile now (`make <dir>/compile V=s`), which is what a person would
    type. `tools/test_build_firmware.sh` checks that invocation against a fake
    `make`, because the code only runs after something else has already failed.

15. The exclusion above was written and never applied. Its first version read
    `${KMODS_EXCLUDE-$DEFAULT}` against a header that had already initialised the
    variable to the empty string, and `${VAR-default}` asks "is VAR set?", not "is
    it empty?" -- so the default branch was unreachable and `kmod-ipt-rtpengine`
    was never turned off, in the commit written to turn it off. Gate run
    `39230757790` is the evidence: its log goes from `CONFIG_ALL_KMODS=y` to `all
    8 symbol(s) present`, with no `minus` line, and it exits **green** -- nothing
    in the gate knew what the exclusion was supposed to do. The tests did not
    catch it either: they set `KMODS_EXCLUDE` themselves before sourcing the
    block, which reproduces a state the script is never in. "Not given" and
    "given empty" are now two variables (`KMODS_EXCLUDE_GIVEN`), and the test
    checks all three states against the script's own initial values. The general
    rule this list keeps earning: a test that supplies the input the code under
    test is supposed to derive is testing the test.

16. The archive would have been keyed to a kernel the image does not run. The
    release job used `--kmods all`, the shape OpenWrt's own builders use for a
    kmods feed, and run `39231907469` built it cleanly: `46 kernel module(s) =y (in
    the image), 1148 =m (built and published)`, an hour and forty-two minutes of
    compiling with no error in it. What came out of the same tree cannot be
    flashed. The FIT totalsize is 3,986,924 B where mtd4 `kernel` is 3,801,088 B,
    so the squashfs starts at `0x3E0000` -- and the published v0.1.0-m2 image
    already sits at exactly `0x3A0000`, which is to say this board had 31 KB of
    headroom and the all-kmods selection spends 185 too many. The flash gate
    caught it: `--warn-only` inside the Build step, hard in the Verify step, where
    the run stopped and published nothing. Nothing was wrong with the build; the
    image is 256 KiB bigger because the kernel is.

    The half that survives the fix is why there is no version of this where the
    archive comes from a wider tree. `include/kernel-defaults.mk:132` hashes every
    `=y` and `=m` line of the kernel config into `.vermagic`, and
    `include/kernel.mk:214` makes every module depend on
    `kernel (=6.18.54~<that md5>-r1)`. A module from a different selection is
    refused by `apk` instead of being loaded and crashing, which is the right
    failure -- and it means the published archive is the image's own configuration
    or it is nothing. Two shipped releases make it concrete: `v0.1.0-m2` names
    `kernel-6.18.54~ba6507fb3e4420e857c74d5e042e6c5e-r1.apk` and `v0.1.1-m2` names
    `kernel-6.18.54~143bce488b8f95c4cfd2004defd35cd5-r1.apk`, because 46 modules
    became 83 -- while both sysupgrade images are 9,437,480 B. A module from one tag
    does not install on the other; flash the image from the same tag first. So the release ships `--kmods release`, a list in
    `scripts/kmods-release.txt`: what fits, tested by the gate that seeds that exact
    file with the feeds present, and by the flash gate on the next release run.

17. A release died because a *feed* moved under it. Run `39248180026` (`v0.1.1-m2`,
    `kmods=release`) failed both firmware jobs 69 minutes in, in `python3`:

    ```
    ./Modules/_ctypes/_ctypes.c:119:10: fatal error: ffi.h: No such file or directory
    ERROR: package/feeds/packages/python3 failed to build.
    ```

    `openwrt/packages` HEAD at that moment was `70ac3a84406c`, "libffi: move to core
    repo", committed `2026-10-19T10:45Z` -- six minutes before the run was
    dispatched. The core this repository pins (`9b95be917b28`, 2026-10-02) predates
    the move, so the assembled tree had `libffi` in neither half while the feed's
    `python3` still depends on `libffi` and `libffi/host`. Nothing in this
    repository had changed since the previous day's build, which had got past that
    point. `scripts/pin.env` pinned OpenWrt and said, in as many words, that the
    feeds "follow their own branch heads" -- so the fix is
    [`scripts/feeds.conf`](../scripts/feeds.conf): the five feeds pinned by commit,
    copied into the tree before `./scripts/feeds update -a`, and printed. The pins
    are the feed state six minutes before the move.

    The lesson is not "pin your feeds", which was already known and written down;
    it is that a documented risk is not a mitigated one. The comment describing
    the exposure survived three release runs, and the run that finally collected on
    it did so 69 minutes in, twice, in a package that has nothing to do with
    kernels or archives.

    The fix then failed too, 4 minutes in and in both jobs, which is the cheap half
    of the same trap: run `39258558695` printed

    ```
    ==> Feeds pinned by feeds.conf:
          packages 3b7cdf03a6f22e91ae485e1ffdda1062da7a3431
          ...
    Syntax error in feeds.conf, line 2
    ```

    Line 2 was a bare `#`. `scripts/feeds`' `parse_file()` runs `s/#.+$//` before
    its own `/\S/` check, and that pattern needs at least one character after the
    `#`: a separator line stays `#`, counts as content, and then fails the
    `src-git <word> <url>` match. `tools/test_build_firmware.sh` now rejects a bare
    `#` line in that file, next to the check that every `src-git` carries a commit.

## When a build fails

An OpenWrt parallel build writes each sub-build's output to `logs/` instead of the
terminal, so the top level reports a directory and nothing else:

```
make[3] -C target/linux compile
    ERROR: target/linux failed to build.
make -r world: build failed. Please re-run make with -j1 V=s ...
```

That line is true and useless, and it was the only thing three runs had to show
for 47 to 81 minutes of work each. Three things now make the reason reach the log:
`scripts/build-firmware.sh` keeps the make output, reads the failing directory out
of that line, and prints the last 80 lines of the matching file in `logs/`; because
OpenWrt writes `logs/` only when `CONFIG_BUILD_LOG=y` -- a prompt that is
`bool "..." if DEVEL`, so a release image cannot set it -- it also re-runs that one
directory through the top-level Makefile, `make <dir>/compile V=s`, under
`timeout 900`, and prints the last 80 lines of that. The form matters: `make -C
<dir>` looks equivalent and is not, because a feed package path is a symlink into
`feeds/` and a feed Makefile run on its own has no `$(INCLUDE_DIR)` -- which is how
a re-run came to print a fake `/nls.mk` error as the reason a release failed (trap
14). The build job uploads `logs/` and `.config` as an artifact when it fails. The function that does the printing is `report_build_failure`, and
`tools/test_build_firmware.sh` checks it against a fake tree; `BUILD_LOG_RERUN=0` in
the environment turns the re-run off, which is what that test does.

## Limits

* The kernel patch series in `openwrt/overlay/` is **not** covered by
  `check_patches_apply.py`, which can only check the patches applied to upstream
  files. `kernel-patches.yml` closes that gap with a real OpenWrt tree and
  `make target/linux/prepare`, at about three minutes -- and, since the Kconfig
  check was added, it also resolves every `source` path the prepared tree points at,
  which is where trap 11 was found. Trap 9 above is what the gap in that gate cost:
  three runs of 47 to 81 minutes each.
* `scripts/pin.env` pins OpenWrt and `scripts/feeds.conf` pins the feeds, both
  by commit, and the build prints every feed revision it installed. Before the
  feeds were pinned they floated with their branch heads, and that is trap 17:
  a feed that moved `libffi` into the core repository broke both firmware jobs
  of a release run with no change of ours in between.
* A release does **not** ship `--kmods all`: that selection builds a kernel this
  board cannot hold (trap 16). It ships the list in `scripts/kmods-release.txt`,
  and the list is the whole budget -- each name is compiled into the archive only
  while kconfig keeps it a module. Adding one is a gate run and a release run,
  not a doc edit.
* `--kmods all` still builds modules this board has never compiled before, which
  is the configuration in which an exotic one fails to build -- trap 13 is that
  happening in a feed package directory, and `--kmods-exclude` is the answer to
  it: a stop list of measured failures, not a promise that there are none. The
  list applies unless the option is given at all -- an empty value turns it off,
  and telling those two states apart is one variable of its own (trap 15). No gate
  can see a compile error without compiling the kernel, so the risk is a failed
  release run rather than a wrong published archive: `build.yml` checks the
  directory it is about to publish, and `gh-pages` is only pushed at the end.
* A build is 2-2.5 hours on a GitHub runner. The gates above are cheap on purpose:
  they run in seconds and cover the mistakes that would otherwise be found at the
  end of that build.
