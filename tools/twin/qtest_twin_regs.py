#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Registers of the EN7523 model that the GPON drivers use, driven without a guest.

Each check states what the stock driver relies on. This measures a model, not silicon.
Usage: qtest_twin_regs.py QEMU [xpon-prop=value,...]   (strict-regs=on for the strict rows)
"""
import sys, time
from qtest_twin_gaps import Q, G, P, SCU, PROPS
strict = "strict-regs=on" in PROPS
T = []
def t(f): T.append(f); return f
gem = lambda q, i, on=True: q.w(G + 0x40, 1 << 31 | on << 16 | i)
start = lambda q, g, n: q.w(G + 0x140, 1 << 31 | g << 16 | n)

@t
def gasp_event_is_latched_in_the_scu(q):
    q.send(type="dying_gasp"); a = q.r(SCU + 0x84) >> 16 & 1; q.w(SCU + 0x84, 1 << 16); return a == 1 and q.r(SCU + 0x84) >> 16 & 1 == 0
@t
def gasp_mac_ack_alone_is_not_enough(q):  # strict only: the MAC status bit is another latch
    q.send(type="dying_gasp"); q.w(G + 8, 1 << 11); return (q.r(SCU + 0x84) >> 16 & 1 == 1) == strict
@t
def gasp_other_bits_of_the_register_stay(q):
    q.w(SCU + 0x84, 0x1234); q.send(type="dying_gasp"); q.w(SCU + 0x84, 0x1234 | 1 << 16); return q.r(SCU + 0x84) == 0x1234
@t
def gem_counter_command_completes(q):
    gem(q, 100); q.w(G + 0x120, 100); return q.r(G + 0x120) >> 30 & 1 == 1 and q.r(G + 0x124) == 0
@t
def gem_index_command_completes(q):
    start(q, 5, 7); return q.r(G + 0x144) >> 31 == 1
@t
def counter_table_init_completes(q):
    q.w(G + 0x134, 1); return q.r(G + 0x134) >> 8 & 1 == 1
@t
def bip_is_seen_only_after_the_latch_command(q):
    q.phy(); q.light(); q.send(type="bip", count=7); a = q.r(P + 0x24C); q.w(P + 0x234, 4); b = q.r(P + 0x24C); q.w(P + 0x234, 8); q.w(P + 0x234, 4); return (a, b, q.r(P + 0x24C)) == (0, 7, 0)
@t
def fec_counters_split_corrected_and_lost(q):
    q.phy(); q.light(); q.send(type="fec", count=3, bytes=9, uncorrectable=2); q.w(P + 0x234, 1); return [q.r(P + 0x238 + 4 * i) for i in range(5)] == [9, 3, 2, 5, 1]
@t
def fec_counters_keep_counting(q):
    q.phy(); q.light()
    for _ in range(2): q.send(type="fec", count=3); q.w(P + 0x234, 1)
    return q.r(P + 0x23C) == 6
@t
def frames_run_at_8000_per_second_with_light(q):
    q.phy(); q.light(); q.w(P + 0x234, 0x20); q.step(); q.w(P + 0x234, 0x10); return q.r(P + 0x250) == 8000
@t
def frames_stand_still_in_the_dark(q):
    q.phy(); q.light(); q.w(P + 0x234, 0x20); q.light(False); q.step(); q.w(P + 0x234, 0x10); return q.r(P + 0x250) == 0
@t
def loss_of_light_counts_one_lof(q):
    q.phy(); q.light(); q.light(False); q.w(P + 0x234, 0x10); return q.r(P + 0x258) == 1
@t
def tx_bursts_are_counted(q):
    q.phy(); q.light(); q.burst(); q.up(); q.w(P + 0x424, 8); a = q.r(P + 0x438); q.w(P + 0x424, 4); q.w(P + 0x424, 8); return (a, q.r(P + 0x438)) == (1, 0)
@t
def rogue_status_clears_through_0x4808(q):
    q.w(P + 0x480C, 1 << 12); q.w(P + 0x4804, 0x80); q.send(type="rogue_tx"); a = q.r(P + 0x4800) >> 7 & 1; q.w(P + 0x4808, 0x80); return a == 1 and q.r(P + 0x4800) == 0
@t
def rogue_needs_the_detector_enabled(q):  # strict only
    q.send(type="rogue_tx"); return (q.r(P + 0x4800) >> 7 & 1 == 0) == strict
@t
def rogue_does_not_stop_the_laser_by_itself(q):  # strict only: the driver has to
    q.phy(); q.light(); q.burst(); q.w(P + 0x480C, 1 << 12); q.send(type="rogue_tx"); q.olt_rx(); q.up(); return any(m["type"] == "ploamu" for m in q.olt_rx()) == strict

def ident(q, st): q.phy(); q.light(); q.burst(); q.w(G + 0xC0, 0); q.w(G + 0xBC, st)
def answers(q): return [m for m in q.olt_rx() if m["type"] == "ploamu" and m.get("hw")]
@t
def serial_number_answer_comes_from_the_mac(q):  # strict only
    ident(q, 3); q.send(type="sn_request"); a = answers(q); return (len(a) == 1 and a[0]["words"][0] >> 16 == 0xFF01 and bool(q.r(G + 8) & 1 << 3)) == strict
@t
def no_serial_number_answer_outside_o3(q):
    ident(q, 2); q.send(type="sn_request"); return not answers(q)
@t
def no_answer_without_burst_overhead(q):
    q.phy(); q.light(); q.w(G + 0xBC, 3); q.send(type="sn_request"); return not answers(q)
@t
def ranging_answer_needs_a_valid_onu_id(q):  # strict only
    ident(q, 4); q.w(G, 7); q.send(type="ranging_request"); a = answers(q); q.w(G, 1 << 15 | 7); q.send(type="ranging_request"); b = answers(q); return (not a and len(b) == 1 and b[0]["onu_id"] == 7) == strict
@t
def grant_is_used_only_by_its_owner_in_o5(q):  # strict only
    ident(q, 5); q.w(G, 1 << 15 | 7); q.send(type="grant", onu_id=8); a = [m for m in q.olt_rx() if m["type"] == "burst"]
    q.send(type="grant", onu_id=7); b = [m for m in q.olt_rx() if m["type"] == "burst"]; return (not a and len(b) == 1) == strict
@t
def preamble_type_1_and_2_may_be_empty(q):  # strict only: OLTs do send T1 = T2 = 0
    ident(q, 3); q.w(G + 0x98, 0); q.send(type="sn_request"); return (len(answers(q)) == 1) == strict
@t
def delimiter_length_has_its_reset_value(q): return q.r(G + 0xA0) == 0x18

@t
def band_search_reports_a_result(q):
    a = q.r(P + 0x4154); q.w(P + 0x4614, 0x60); q.w(P + 0x461C, 1 << 27); q.w(P + 0x461C, 0); return a == 0 and q.r(P + 0x4154) >> 16 == 1
@t
def oscillator_follows_its_setting(q): q.w(P + 0x4130, 0x3E353F7C); return q.r(P + 0x415C) == 0x3E353F7C

bad = 0; t0 = time.time()
for f in T:
    try:
        with Q() as q: ok = f(q)
    except Exception as x: ok = f"{type(x).__name__}: {x}"
    bad += ok is not True; print("ok  " if ok is True else "FAIL", f.__name__, "" if isinstance(ok, bool) else ok)
print(f"{len(T) - bad}/{len(T)} ok, {time.time() - t0:.0f} s, {' '.join(PROPS) or 'default'}"); sys.exit(bool(bad))
