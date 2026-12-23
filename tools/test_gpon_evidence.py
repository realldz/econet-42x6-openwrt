#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline regression for vGP bring-up guards. Never accesses MMIO."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PATCHES = ROOT / 'openwrt/pon/patches-6.18'


def guard_errors(ext, los, stop):
    checks = {
        'preamble guard enabled': '+\t.no_ext_preamble_reg = true' in ext,
        'preamble read guarded': '+\tif (priv->soc->no_ext_preamble_reg)\n+\t\treturn 0;' in ext,
        'preamble write guarded': '+\tif (priv->soc->no_ext_preamble_reg) {' in ext,
        'LOS avoids legacy register': '+\tif (priv->soc->no_fec_status_reg)\n+\t\treturn !airoha_xpon_phy_ready(priv);' in los,
        'stop before PLOAM defaults on': 'xpon_stop_before_ploam = true' in stop,
    }
    return [name for name, present in checks.items() if not present]


class Guards(unittest.TestCase):
    def setUp(self):
        def read(prefix):
            matches = list(PATCHES.glob(prefix + '*.patch'))
            self.assertEqual(len(matches), 1)
            return matches[0].read_text(encoding='utf-8')
        self.ext, self.los, self.stop = read('950-02'), read('950-08'), read('950-05')

    def test_existing_guards(self):
        self.assertEqual(guard_errors(self.ext, self.los, self.stop), [])

    def test_negative_controls(self):
        for original, changed in [
            ('+\t.no_ext_preamble_reg = true', '+\t.no_ext_preamble_reg = false'),
            ('+\tif (priv->soc->no_ext_preamble_reg)\n+\t\treturn 0;', ''),
            ('+\tif (priv->soc->no_ext_preamble_reg) {', ''),
        ]:
            self.assertTrue(guard_errors(self.ext.replace(original, changed), self.los, self.stop))
        self.assertTrue(guard_errors(self.ext, self.los.replace('return !airoha_xpon_phy_ready(priv);', 'return false;'), self.stop))
        self.assertTrue(guard_errors(self.ext, self.los, self.stop.replace('xpon_stop_before_ploam = true', 'xpon_stop_before_ploam = false')))


if __name__ == '__main__':
    unittest.main()
