// SPDX-License-Identifier: GPL-2.0-only
/* A small OLT: discovery, ranging, OMCC, keys, loss of signal, Popup */

#include <linux/string.h>
#include <linux/unaligned.h>

#include "airoha_xpon.h"
#include "ponsim.h"

#define BCAST	PLOAM_ONU_BCAST

void olt_say_locked(u8 onu_id, u8 type, const u8 *c, size_t len, int times)
{
	struct olt *o = &sim.olt;
	struct ploam_msg msg;
	u8 b[12] = { onu_id, type };

	if (len)
		memcpy(b + 2, c, len);
	msg.value[0] = get_unaligned_be32(b);
	msg.value[1] = get_unaligned_be32(b + 4);
	msg.value[2] = get_unaligned_be32(b + 8);
	while (times--) {
		if ((u8)(o->head + 1) == o->tail)
			break;
		o->q[o->head++] = msg;
	}
}

void olt_say(u8 onu_id, u8 type, const u8 *c, size_t len, int times)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	olt_say_locked(onu_id, type, c, len, times);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

static void olt_go(enum olt_state state)
{
	sim.olt.state = state;
	sim.olt.t = 0;
	sim.olt.answers = 0;
}

void olt_start(void)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	olt_go(OLT_DISCOVER);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

/* The OLT forgets an ONU it disables, and looks for one it enables. */
void olt_disable_sn(u8 mode, bool own)
{
	unsigned long flags;
	u8 c[9] = { mode };

	raw_spin_lock_irqsave(&sim.lock, flags);
	memcpy(c + 1, own ? sim.serial : (const u8 *)"NONEnone", 8);
	olt_say_locked(BCAST, PLOAM_DOWN_DISABLE_SN, c, 9, 3);
	if (own || mode == PLOAM_DISABLE_DENIED_ALL ||
	    mode == PLOAM_DISABLE_PARTICIPATE_ALL)
		olt_go(mode == PLOAM_DISABLE_DENIED ||
		       mode == PLOAM_DISABLE_DENIED_ALL ?
		       OLT_OFF : OLT_DISCOVER);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

static void olt_deactivate(void)
{
	struct olt *o = &sim.olt;

	o->deactivations++;
	olt_say_locked(o->onu_id, PLOAM_DOWN_DEACTIVATE_ONU_ID, NULL, 0, 3);
	olt_go(OLT_DISCOVER);
}

static void olt_discover(void)
{
	/* 40 guard bits, no type 1 and 2, delimiter, 32 us pre-assigned */
	static const u8 overhead[] = {
		0x20, 0, 0, 0xaa, 0xab, 0x59, 0x83, 0x20, 0, 32
	};
	static const u8 extended[] = { 24, 16 };
	struct olt *o = &sim.olt;
	u8 c[9];

	if (o->t % 100 == 1) {
		olt_say_locked(BCAST, PLOAM_DOWN_UPSTREAM_OVERHEAD, overhead,
			       sizeof(overhead), 3);
		olt_say_locked(BCAST, PLOAM_DOWN_EXTENDED_BURST_LEN, extended,
			       sizeof(extended), 3);
	}
	if (o->t % 10 || !sim.phy_locked || sim.mac_reset ||
	    (sim.mac[GPON_ACTIVATION_ST / 4] & 7) != GPON_O3_SERIAL_NUMBER)
		return;

	sim.mac[GPON_INT_STATUS / 4] |= INT_SN_REQ_RECV;
	if (!ponsim_upstream_locked())
		return;
	sim.mac[GPON_INT_STATUS / 4] |= INT_SN_ONU_SEND_O3;
	if (o->needs_ext && !(sim.phy[0x0408 / 4] & 0xffff)) {
		o->sn_missed++;
		return;
	}
	put_unaligned_be32(sim.mac[GPON_VENDOR_ID / 4], o->sn);
	put_unaligned_be32(sim.mac[GPON_VS_SN / 4], o->sn + 4);
	o->sn_seen++;
	if (++o->answers < 2)
		return;

	c[0] = o->onu_id;
	memcpy(c + 1, o->sn, 8);
	olt_say_locked(BCAST, PLOAM_DOWN_ASSIGN_ONU_ID, c, 9, 3);
	olt_go(OLT_RANGE);
}

static void olt_range(void)
{
	struct olt *o = &sim.olt;
	u8 c[5] = {};

	if (o->t > 200) {
		olt_deactivate();
		return;
	}
	if (o->t % 4 || !sim.phy_locked || sim.mac_reset ||
	    (sim.mac[GPON_ACTIVATION_ST / 4] & 7) != GPON_O4_RANGING ||
	    sim.mac[GPON_ONU_ID / 4] != (ONU_ID_VLD | o->onu_id))
		return;

	sim.mac[GPON_INT_STATUS / 4] |= INT_RANGING_REQ_RECV;
	if (!ponsim_upstream_locked())
		return;
	sim.mac[GPON_INT_STATUS / 4] |= INT_SN_ONU_SEND_O4;
	if (++o->answers < 2)
		return;

	put_unaligned_be32(o->eqd, c + 1);
	olt_say_locked(o->onu_id, PLOAM_DOWN_RANGING_TIME, c, 5, 3);
	o->eqd_moved = false;
	o->lost = 0;
	o->omcc_acked = false;
	o->alloc_acked = false;
	o->key_parts = 0;
	o->key_wait = false;
	o->activations++;
	olt_go(OLT_OPER);
}

/* Bursts of this ONU arrive where the OLT expects them. */
static bool olt_hears(void)
{
	struct olt *o = &sim.olt;

	return sim.phy_locked && ponsim_upstream_locked() &&
	       (sim.mac[GPON_ACTIVATION_ST / 4] & 7) == GPON_O5_OPERATION &&
	       sim.mac[GPON_ONU_ID / 4] == (ONU_ID_VLD | o->onu_id) &&
	       (o->eqd_moved ||
		(sim.mac[GPON_EQD / 4] == (o->eqd & ~7u) &&
		 (sim.phy[0x433c / 4] & 0xff) == (o->eqd & 7)));
}

static void olt_oper(void)
{
	static const u8 ber[] = { 0, 0, 0x1f, 0x40 };	/* 8000 frames */
	struct olt *o = &sim.olt;
	u8 c[4] = {};

	if (olt_hears()) {
		o->lost = 0;
	} else if (++o->lost > 30) {
		o->losses++;
		if (o->popup == OLT_DEACTIVATES)
			olt_deactivate();
		else
			olt_go(OLT_POPUP);
		return;
	}

	if (o->t == 5)
		olt_say_locked(o->onu_id, PLOAM_DOWN_REQUEST_PASSWORD, NULL, 0,
			       1);
	if (o->t % 100 == 10 && !o->omcc_acked) {
		c[0] = 1;
		c[1] = SIM_OMCC >> 4;
		c[2] = (SIM_OMCC & 0xf) << 4;
		olt_say_locked(o->onu_id, PLOAM_DOWN_CONFIGURE_PORT_ID, c, 3,
			       3);
	}
	if (o->t % 100 == 30 && !o->alloc_acked) {
		c[0] = SIM_ALLOC >> 4;
		c[1] = (SIM_ALLOC & 0xf) << 4;
		c[2] = 1;
		olt_say_locked(o->onu_id, PLOAM_DOWN_ASSIGN_ALLOC_ID, c, 3, 3);
	}
	if (o->t == 50)
		olt_say_locked(o->onu_id, PLOAM_DOWN_BER_INTERVAL, ber, 4, 3);
	if (o->key_period && o->t % o->key_period == o->key_period / 2) {
		o->key_parts = 0;
		o->key_wait = true;
		olt_say_locked(o->onu_id, PLOAM_DOWN_REQUEST_KEY, NULL, 0, 3);
	}
}

static void olt_popup(void)
{
	struct olt *o = &sim.olt;

	if (olt_hears()) {
		olt_go(OLT_OPER);
		o->t = 1000;
		o->lost = 0;
		return;
	}
	if (o->popup == OLT_POPUP_ALL && sim.phy_locked && !sim.mac_reset &&
	    (sim.mac[GPON_ACTIVATION_ST / 4] & 7) == GPON_O4_RANGING) {
		olt_go(OLT_RANGE);
		return;
	}
	if (o->t > 2000) {
		olt_deactivate();
		return;
	}
	if (o->t % 10 == 1)
		olt_say_locked(o->popup == OLT_POPUP_ALL ? BCAST : o->onu_id,
			       PLOAM_DOWN_POPUP, NULL, 0, 3);
}

void olt_tick_locked(void)
{
	struct olt *o = &sim.olt;
	int i;

	o->t++;
	switch (o->state) {
	case OLT_DISCOVER:
		olt_discover();
		break;
	case OLT_RANGE:
		olt_range();
		break;
	case OLT_OPER:
		olt_oper();
		break;
	case OLT_POPUP:
		olt_popup();
		break;
	default:
		break;
	}

	/* Eight frames in a millisecond, one message in each */
	for (i = 0; i < 8 && o->tail != o->head; i++) {
		const struct ploam_msg *msg = &o->q[o->tail++];

		if (!sim.phy_locked || sim.mac_reset)
			continue;
		if (sim.drop_ploam && !(++sim.ploam_sent % sim.drop_ploam))
			continue;
		ponsim_mac_fifo_push_locked(msg);
	}
}

static void olt_check_key(void)
{
	struct olt *o = &sim.olt;
	int i;

	for (i = 0; i < 4; i++)
		if (sim.mac[GPON_AES_SHADOW_KEY0 / 4 + i] !=
		    get_unaligned_be32(o->key + (3 - i) * 4))
			break;
	if (i == 4)
		o->keys++;
	else
		o->keys_bad++;
}

void olt_hear_locked(const u32 words[3])
{
	static const u8 when[] = { 0, 0, 0x10, 0 };
	struct olt *o = &sim.olt;
	u8 b[12];

	put_unaligned_be32(words[0], b);
	put_unaligned_be32(words[1], b + 4);
	put_unaligned_be32(words[2], b + 8);

	if (b[0] != o->onu_id) {
		o->foreign++;
		return;
	}
	switch (b[1]) {
	case PLOAM_UP_ACK:
		o->acks[b[2]]++;
		memcpy(o->ack, b + 3, 9);
		if (b[2] == PLOAM_DOWN_CONFIGURE_PORT_ID)
			o->omcc_acked = true;
		if (b[2] == PLOAM_DOWN_ASSIGN_ALLOC_ID)
			o->alloc_acked = true;
		break;
	case PLOAM_UP_PASSWORD:
		o->passwords++;
		memcpy(o->password, b + 2, 10);
		break;
	case PLOAM_UP_DYING_GASP:
		o->gasps++;
		break;
	case PLOAM_UP_REI:
		o->reis++;
		o->rei_errors += get_unaligned_be32(b + 2);
		break;
	case PLOAM_UP_ENCRYPT_KEY:
		if (!o->key_wait || b[3] > 1)
			break;
		memcpy(o->key + b[3] * 8, b + 4, 8);
		o->key_parts |= BIT(b[3]);
		if (o->key_parts != 3)
			break;
		o->key_wait = false;
		olt_check_key();
		olt_say_locked(o->onu_id, PLOAM_DOWN_KEY_SWITCHING_TIME, when,
			       4, 3);
		break;
	}
}
