#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline regression for vGP bring-up guards (950-02, 950-03, 950-05, 950-08).

Never accesses MMIO or hardware.
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHES = ROOT / 'openwrt/pon/patches-6.18'


def guard_errors(ext, fec, los, stop):
    checks = {
        'preamble guard enabled (950-02)': '+\t.no_ext_preamble_reg = true' in ext,
        'preamble read guarded (950-02)': '+\tif (priv->soc->no_ext_preamble_reg)\n+\t\treturn 0;' in ext,
        'preamble write guarded (950-02)': '+\tif (priv->soc->no_ext_preamble_reg) {' in ext,
        'FEC status guard enabled (950-03)': '+\t.no_fec_status_reg = true' in fec,
        'FEC status read returns -EOPNOTSUPP (950-03)': (
            '+\tif (priv->soc->no_fec_status_reg) {' in fec
            and '+\t\treturn -EOPNOTSUPP;' in fec
        ),
        'LOS avoids legacy register (950-08)': '+\tif (priv->soc->no_fec_status_reg)\n+\t\treturn !airoha_xpon_phy_ready(priv);' in los,
        'stop before PLOAM defaults on (950-05)': 'xpon_stop_before_ploam = true' in stop,
    }
    return [name for name, present in checks.items() if not present]


class Guards(unittest.TestCase):
    def setUp(self):
        def read(prefix):
            matches = list(PATCHES.glob(prefix + '*.patch'))
            self.assertEqual(len(matches), 1)
            return matches[0].read_text(encoding='utf-8')
        self.ext = read('950-02')
        self.fec = read('950-03')
        self.los = read('950-08')
        self.stop = read('950-05')

    def test_existing_guards(self):
        self.assertEqual(guard_errors(self.ext, self.fec, self.los, self.stop), [])

    def test_negative_controls(self):
        for original, changed in [
            ('+\t.no_ext_preamble_reg = true', '+\t.no_ext_preamble_reg = false'),
            ('+\tif (priv->soc->no_ext_preamble_reg)\n+\t\treturn 0;', ''),
            ('+\tif (priv->soc->no_ext_preamble_reg) {', ''),
        ]:
            self.assertTrue(
                guard_errors(self.ext.replace(original, changed), self.fec, self.los, self.stop),
                f'950-02 negative control missed: {original!r}',
            )
        for original, changed in [
            ('+\t.no_fec_status_reg = true', '+\t.no_fec_status_reg = false'),
            ('+\t\treturn -EOPNOTSUPP;', '+\t\treturn 0;'),
        ]:
            self.assertTrue(
                guard_errors(self.ext, self.fec.replace(original, changed), self.los, self.stop),
                f'950-03 negative control missed: {original!r}',
            )
        self.assertTrue(
            guard_errors(self.ext, self.fec, self.los.replace('return !airoha_xpon_phy_ready(priv);', 'return false;'), self.stop),
            '950-08 negative control missed',
        )
        self.assertTrue(
            guard_errors(self.ext, self.fec, self.los, self.stop.replace('xpon_stop_before_ploam = true', 'xpon_stop_before_ploam = false')),
            '950-05 negative control missed',
        )


if __name__ == '__main__':
    unittest.main()
