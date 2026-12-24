#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Offline regression & negative-control test for platform.sh sysupgrade validation.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PLAT="$ROOT/openwrt/overlay/target/linux/airoha/base-files/lib/upgrade/platform.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# 1. REQUIRE_IMAGE_METADATA=1 must be set (OpenWrt fwtool metadata/board/integrity gate).
grep -q '^REQUIRE_IMAGE_METADATA=1$' "$PLAT" || {
  echo "[FAIL] REQUIRE_IMAGE_METADATA=1 missing in $PLAT" >&2
  exit 1
}

# Helper to execute platform_check_image with stubbed OpenWrt helpers.
run_check() {
  local board="$1" img="$2" part_sz="$3"
  (
    board_name() { echo "$board"; }
    get_magic_long() { od -An -tx1 -N4 "$1" | tr -d ' \n'; }
    mtd_get_part_size() { echo "$part_sz"; }
    # shellcheck disable=SC1090
    . "$PLAT"
    platform_check_image "$img" >/dev/null 2>&1
  )
}

# Synthetic valid FIT image (magic 0xd00dfeed, 64 bytes)
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"\xd0\x0d\xfe\xed" + b"\x00" * 60)' "$TMP/valid_fit.bin"
# Random non-FIT file (like /dev/urandom)
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"\xde\xad\xbe\xef" + b"\xaa" * 60)' "$TMP/bad_magic.bin"
# Valid magic but oversized vs 40 MiB (41943040 bytes) — test with small stubbed part_size=32
python3 -c 'import sys; open(sys.argv[1], "wb").write(b"\xd0\x0d\xfe\xed" + b"\x00" * 60)' "$TMP/too_big.bin"

# Positive control
run_check "econet,vgp-42x6v1" "$TMP/valid_fit.bin" 41943040 || {
  echo "[FAIL] Valid FIT rejected for econet,vgp-42x6v1" >&2; exit 1;
}

# Negative controls
if run_check "econet,vgp-42x6v1" "$TMP/bad_magic.bin" 41943040; then
  echo "[FAIL] NC-1: non-FIT magic accepted!" >&2; exit 1;
fi
if run_check "econet,vgp-42x6v1" "$TMP/too_big.bin" 32; then
  echo "[FAIL] NC-2: oversized image accepted!" >&2; exit 1;
fi
if run_check "other,board" "$TMP/valid_fit.bin" 41943040; then
  echo "[FAIL] NC-3: wrong board accepted!" >&2; exit 1;
fi
if run_check "econet,vgp-42x6v1" "$TMP/missing.bin" 41943040; then
  echo "[FAIL] NC-4: missing file accepted!" >&2; exit 1;
fi

# Optional check against a real sysupgrade image passed via SYSUPGRADE_TEST_IMG
if [ -n "${SYSUPGRADE_TEST_IMG:-}" ] && [ -f "$SYSUPGRADE_TEST_IMG" ]; then
  run_check "econet,vgp-42x6v1" "$SYSUPGRADE_TEST_IMG" 41943040 || {
    echo "[FAIL] Real sysupgrade image rejected: $SYSUPGRADE_TEST_IMG" >&2; exit 1;
  }
  echo "[PASS] Real sysupgrade image (FIT d00dfeed, <= 40 MiB) accepted"
fi

echo "[PASS] platform_check_image + REQUIRE_IMAGE_METADATA=1 + 4/4 negative controls OK"
