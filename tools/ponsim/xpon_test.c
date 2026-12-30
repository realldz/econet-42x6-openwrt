// SPDX-License-Identifier: GPL-2.0-only
/* Life of the GPON drivers on simulated hardware */

#include <kunit/test.h>
#include <linux/platform_device.h>
#include <linux/console.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/prandom.h>
#include <linux/unaligned.h>

#include "airoha_xpon.h"
#include "ponsim.h"

static struct device *phy_dev, *xpon_dev;
static bool listen_default;

/* msleep() rounds up to jiffies. */
static void sim_sleep(unsigned int ms)
{
	usleep_range(ms * 1000, ms * 1000);
}

static unsigned int mac_state(void)
{
	return ponsim_mac(GPON_ACTIVATION_ST) & 7;
}

static bool __wait(struct kunit *test, unsigned int state, unsigned int ms)
{
	while (mac_state() != state) {
		if (!ms--)
			return false;
		sim_sleep(1);
	}
	return true;
}

#define WAIT(test, state, ms)						\
	KUNIT_ASSERT_TRUE_MSG(test, __wait(test, state, ms),		\
			      "O%u instead of O%u after %u ms",		\
			      mac_state(), state, ms)

/* Waits until the OLT has the OMCI channel and the Alloc-ID confirmed. */
static void wait_service(struct kunit *test, unsigned int ms)
{
	while (!(mac_state() == 5 && sim.olt.state == OLT_OPER &&
		 sim.olt.omcc_acked && sim.olt.alloc_acked)) {
		KUNIT_ASSERT_NE_MSG(test, ms--, 0,
				    "no service: O%u, OLT %u, OMCC %u, alloc %u",
				    mac_state(), sim.olt.state,
				    sim.olt.omcc_acked, sim.olt.alloc_acked);
		sim_sleep(1);
	}
}

static void start(struct kunit *test)
{
	ponsim_run(true);
	KUNIT_ASSERT_EQ(test, device_attach(phy_dev), 1);
	KUNIT_ASSERT_EQ(test, device_attach(xpon_dev), 1);
}

static void stop(void)
{
	if (xpon_dev->driver)
		device_release_driver(xpon_dev);
	if (phy_dev->driver)
		device_release_driver(phy_dev);
}

static void show(const struct device_attribute *attr, char *buf)
{
	attr->show(xpon_dev, (struct device_attribute *)attr, buf);
}

/* Sends a baseline OMCI request and returns the answer, or NULL. */
static u8 *omci(struct kunit *test, u8 action, u16 class_id, u16 entity_id,
		const u8 *data, size_t len)
{
	static u16 tid;
	u8 pdu[44] = {};
	struct sk_buff *skb;
	int ms = 1000;
	u8 *answer;

	skb_queue_purge(&sim.tx);
	put_unaligned_be16(++tid | 0x100, pdu);
	pdu[2] = 0x40 | action;
	pdu[3] = 0x0a;
	put_unaligned_be16(class_id, pdu + 4);
	put_unaligned_be16(entity_id, pdu + 6);
	if (len)
		memcpy(pdu + 8, data, len);
	pdu[43] = 40;
	if (!ponsim_omci(pdu, sizeof(pdu)))
		return NULL;
	while (ms--) {
		while ((skb = skb_dequeue(&sim.tx))) {
			if (skb->len < 44 || memcmp(skb->data, pdu, 2)) {
				kfree_skb(skb);
				continue;
			}
			answer = kunit_kzalloc(test, skb->len, GFP_KERNEL);
			if (answer)
				memcpy(answer, skb->data, skb->len);
			kfree_skb(skb);
			return answer;
		}
		sim_sleep(1);
	}
	return NULL;
}

#define OMCI_OK(test, ...) do {						\
	u8 *__a = omci(test, __VA_ARGS__);				\
	KUNIT_ASSERT_NOT_NULL(test, __a);				\
	KUNIT_EXPECT_EQ(test, __a[8], 0);				\
} while (0)

/* ---- Tests ---- */

static void test_activation(struct kunit *test)
{
	u8 mask[2] = { 0x80, 0 };
	u8 *a;

	sim.olt.key_period = 2000;
	start(test);
	WAIT(test, 5, 3000);
	kunit_info(test, "O5 after %llu ms\n", sim.ms);
	wait_service(test, 1000);
	KUNIT_EXPECT_MEMEQ(test, sim.olt.sn, sim.serial, 8);
	KUNIT_EXPECT_EQ(test, sim.olt.activations, 1);
	KUNIT_EXPECT_TRUE(test, sim.fe_service);

	/* OMCC: T-CONT 0 with the ONU-ID, its GEM port in the clear */
	KUNIT_EXPECT_EQ(test, sim.tcont[0], BIT(15) | sim.olt.onu_id);
	KUNIT_EXPECT_TRUE(test, test_bit(SIM_OMCC, sim.gem_valid));
	KUNIT_EXPECT_FALSE(test, test_bit(SIM_OMCC, sim.gem_encrypt));
	a = omci(test, 9, 256, 0, mask, 2);	/* Get ONU-G vendor */
	KUNIT_ASSERT_NOT_NULL(test, a);
	KUNIT_EXPECT_EQ(test, a[8], 0);
	KUNIT_EXPECT_MEMEQ(test, a + 11, sim.serial, 4);

	sim_sleep(10000);
	KUNIT_EXPECT_EQ(test, sim.olt.passwords, 3);
	KUNIT_EXPECT_GE(test, sim.olt.reis, 8);
	KUNIT_EXPECT_GE(test, sim.olt.keys, 4);
	KUNIT_EXPECT_EQ(test, sim.olt.keys_bad, 0);
	KUNIT_EXPECT_EQ(test, sim.olt.foreign, 0);
	KUNIT_EXPECT_EQ(test, sim.olt.losses, 0);
	KUNIT_EXPECT_EQ(test, sim.mac_resets, 1);
}

/*
 * Without interrupts the poll moves things along, but not in the time an OLT
 * gives for ranging. It must recover with the interrupts.
 */
static void test_no_interrupt(struct kunit *test)
{
	sim.irq_dead = true;
	start(test);
	sim_sleep(20000);
	KUNIT_EXPECT_GT(test, sim.olt.sn_seen, 0);
	sim.irq_dead = false;
	wait_service(test, 15000);
	sim.fifo_drops = 0;
}

static void test_popup(struct kunit *test)
{
	int mode, i;

	for (mode = OLT_POPUP_ALL; mode <= OLT_POPUP_ONE; mode++) {
		ponsim_reset();
		sim.olt.popup = mode;
		start(test);
		wait_service(test, 4000);
		for (i = 0; i < 20; i++) {
			sim.light = SIM_DARK;
			sim_sleep(20 + i);
			sim.light = SIM_LIGHT;
			sim_sleep(200);
			WAIT(test, 5, 1000);
			sim_sleep(1000);
			KUNIT_EXPECT_EQ(test, mac_state(), 5);
		}
		KUNIT_EXPECT_GT(test, sim.olt.losses, 0);
		KUNIT_EXPECT_EQ(test, sim.olt.deactivations, 0);
		kunit_info(test, "Popup %d: %u losses, %u activations, %u MAC resets\n",
			   mode, sim.olt.losses, sim.olt.activations,
			   sim.mac_resets);
		stop();
	}
}

static void test_fibre_pulls(struct kunit *test)
{
	unsigned int worst = 0;
	int i;

	start(test);
	wait_service(test, 4000);
	for (i = 0; i < 100; i++) {
		unsigned int dark = get_random_u32_inclusive(1, 3000);
		u64 since;

		sim.light = i % 5 ? SIM_DARK : SIM_NOISE;
		sim_sleep(dark);
		if (dark > 60)
			KUNIT_EXPECT_NE(test, mac_state(), 5);
		sim.light = SIM_LIGHT;
		since = sim.ms;
		sim_sleep(60);
		wait_service(test, 10000);
		worst = max_t(unsigned int, worst, sim.ms - since);
		sim_sleep(get_random_u32_below(500));
	}
	kunit_info(test, "worst recovery %u ms, %u MAC resets, %u activations\n",
		   worst, sim.mac_resets, sim.olt.activations);
	KUNIT_EXPECT_NOT_NULL(test, omci(test, 9, 256, 0, "\x80\0", 2));
}

/* Light that comes and goes faster than a lock lasts */
static void test_flapping(struct kunit *test)
{
	int i;

	start(test);
	wait_service(test, 4000);
	for (i = 0; i < 3000; i++) {
		sim.light = i & 1 ? SIM_LIGHT : SIM_DARK;
		sim_sleep(get_random_u32_inclusive(1, 40));
	}
	sim.light = SIM_LIGHT;
	wait_service(test, 130000);
}

static void test_dark_start(struct kunit *test)
{
	sim.light = SIM_DARK;
	start(test);
	sim_sleep(300000);
	KUNIT_EXPECT_EQ(test, mac_state(), 1);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ(test, sim.mac_resets, 1);
	sim.light = SIM_LIGHT;
	WAIT(test, 5, 3000);
}

/*
 * A vGP-42X6V1 without a fibre, 66 s of its kernel log (issue #3 of the
 * repository): the times at which PHYSTA1 was seen to change between
 * 0x03000000 and 0x03080000. Only the input is recorded, what the driver makes
 * of it is what the test looks at.
 */
static const struct sim_hunt vgp_dark[] = {
	{ 0, 0 }, { 1040, 2 }, { 13020, 0 }, { 17200, 2 },
	{ 22240, 0 }, { 23040, 2 }, { 23110, 0 }, { 24160, 2 },
	{ 28080, 0 }, { 28110, 2 }, { 31280, 0 }, { 32320, 2 },
	{ 44400, 0 }, { 45440, 2 }, { 48380, 0 }, { 49440, 2 },
	{ 56560, 0 }, { 57600, 2 }, { 58400, 0 }, { 58430, 2 },
	{ 61600, 0 }, { 62650, 2 }, { 63520, 0 }, { 63550, 2 },
	{ 65680, 0 }, { 66720, 2 },
};

static struct {
	unsigned int lines;
	char last[256];
} wait_log;

static void wait_log_write(struct console *con, const char *s, unsigned int n)
{
	if (!strnstr(s, "xPON PHY wait: ", n))
		return;
	wait_log.lines++;
	strscpy(wait_log.last, s, min_t(size_t, n + 1, sizeof(wait_log.last)));
}

static struct console wait_console = {
	.name = "waitlog",
	.write = wait_log_write,
	.flags = CON_ENABLED,
	.index = -1,
};

static void vgp_dark_board(void)
{
	sim.light = SIM_DARK;
	sim.hunt = vgp_dark;
	sim.hunt_len = ARRAY_SIZE(vgp_dark);
	sim.hunt_from = sim.ms;
	sim.sta1_high = BIT(25) | BIT(24);
	sim.pma_level = 0x18;
}

/* No fibre: not ready, dark, quiet, and still there when the light comes. */
static void test_vgp_dark(struct kunit *test)
{
	u32 state, sta1, fw, irq, pma, ctrl0, serdes0;
	unsigned int reads;

	vgp_dark_board();
	memset(&wait_log, 0, sizeof(wait_log));
	register_console(&wait_console);
	start(test);
	sim_sleep(10000);
	reads = sim.sta1_reads;
	sim_sleep(600000);
	reads = sim.sta1_reads - reads;
	console_lock();		/* everything has been printed */
	console_unlock();
	unregister_console(&wait_console);

	KUNIT_EXPECT_EQ(test, mac_state(), 1);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ(test, sim.tx_changes, 0);
	KUNIT_EXPECT_EQ(test, sim.mac_resets, 1);

	/* the registers as the driver has set and reported them */
	kunit_info(test, "%u lines, %u reads, last: %s", wait_log.lines, reads,
		   wait_log.last);
	KUNIT_ASSERT_GT(test, wait_log.lines, 0);
	KUNIT_ASSERT_EQ(test, sscanf(strstr(wait_log.last, "wait: "),
				     "wait: state=%u sta1=%x fw=%u int=%x pma_int=%x ctrl0=%x serdes0=%x",
				     &state, &sta1, &fw, &irq, &pma, &ctrl0,
				     &serdes0), 7);
	KUNIT_EXPECT_TRUE(test, state == 0 || state == 2);
	KUNIT_EXPECT_EQ(test, sta1, 0x03000000 | state << 18);
	KUNIT_EXPECT_EQ(test, fw, 1);
	KUNIT_EXPECT_EQ(test, irq, 0);
	KUNIT_EXPECT_EQ(test, pma, 0x18);
	KUNIT_EXPECT_EQ(test, ctrl0, 0x70000000);
	KUNIT_EXPECT_EQ(test, serdes0, 0x00100381);

	/* one a minute, and no polling at the rate of the timer */
	KUNIT_EXPECT_LE(test, wait_log.lines, 12);
	KUNIT_EXPECT_LE(test, reads, 600 * 25);

	sim.light = SIM_LIGHT;
	WAIT(test, 5, 6000);
}

/* Bits 25:24 say nothing about the lock: all of these were seen on boards. */
static void test_sta1_high(struct kunit *test)
{
	unsigned int i;

	for (i = 0; i < 4; i++) {
		ponsim_reset();
		sim.light = SIM_DARK;
		sim.sta1_high = i << 24;
		start(test);
		sim_sleep(20000);
		KUNIT_EXPECT_EQ_MSG(test, mac_state(), 1, "bits %u", i);
		KUNIT_EXPECT_EQ(test, sim.tx_changes, 0);
		sim.light = SIM_LIGHT;
		WAIT(test, 5, 6000);
		stop();
	}
}

/*
 * There is light, but the receiver hangs in one state until its restart. Only
 * the PHY driver can help while the MAC listens.
 */
static void test_receiver_stuck(struct kunit *test)
{
	static const struct sim_hunt in[] = { { 0, 0 }, { 0, 2 } };
	unsigned int i, reads;

	for (i = 0; i < ARRAY_SIZE(in); i++) {
		ponsim_reset();
		*ponsim_param_listen = true;
		sim.hunt = &in[i];
		sim.hunt_len = 1;
		sim.stuck = true;
		start(test);
		/* power-on restarts the receiver as well: hang after it */
		sim_sleep(1000);
		KUNIT_ASSERT_TRUE(test, sim.phy_locked);
		sim.phy_locked = false;
		sim.stuck = true;
		sim.phy[0x05f8 / 4] |= BIT(1);
		reads = sim.sta1_reads;
		sim_sleep(20000);
		reads = sim.sta1_reads - reads;
		kunit_info(test, "state %u: %u reads, stuck %u\n",
			   in[i].state, reads, sim.stuck);
		KUNIT_EXPECT_FALSE_MSG(test, sim.stuck,
				       "receiver never restarted in state %u",
				       in[i].state);
		KUNIT_EXPECT_LE(test, reads, 20 * 25);
		stop();
		KUNIT_EXPECT_EQ(test, sim.tx_changes, 0);
		*ponsim_param_listen = false;
	}
}

static void test_emergency_stop(struct kunit *test)
{
	char *buf = (char *)kunit_kzalloc(test, PAGE_SIZE, GFP_KERNEL);
	int i;

	KUNIT_ASSERT_NOT_NULL(test, buf);
	start(test);
	wait_service(test, 4000);
	olt_disable_sn(PLOAM_DISABLE_DENIED, false);
	sim_sleep(100);
	KUNIT_EXPECT_EQ(test, mac_state(), 5);

	for (i = 0; i < 2; i++) {
		olt_disable_sn(i ? PLOAM_DISABLE_DENIED_ALL :
				   PLOAM_DISABLE_DENIED, !i);
		WAIT(test, 7, 100);
		sim_sleep(5);
		KUNIT_EXPECT_TRUE(test, sim.tx_disable);
		show(ponsim_attr_emergency, buf);
		KUNIT_EXPECT_STREQ(test, buf, "1\n");

		/* Dark and light again must not end it. */
		sim.light = SIM_DARK;
		sim_sleep(5000);
		sim.light = SIM_LIGHT;
		sim_sleep(200000);
		KUNIT_EXPECT_EQ(test, mac_state(), 7);
		KUNIT_EXPECT_TRUE(test, sim.tx_disable);

		olt_disable_sn(i ? PLOAM_DISABLE_PARTICIPATE_ALL :
				   PLOAM_DISABLE_PARTICIPATE, !i);
		wait_service(test, 4000);
		show(ponsim_attr_emergency, buf);
		KUNIT_EXPECT_STREQ(test, buf, "0\n");
	}

	/* The OLT stops it, then the driver starts anew: still stopped */
	olt_disable_sn(PLOAM_DISABLE_DENIED, true);
	WAIT(test, 7, 100);
	KUNIT_EXPECT_TRUE(test, *ponsim_param_emergency);
	stop();
	ponsim_reset();
	start(test);
	sim_sleep(200000);
	KUNIT_EXPECT_EQ(test, mac_state(), 7);
	KUNIT_EXPECT_EQ(test, sim.tx_changes, 0);
	KUNIT_EXPECT_EQ(test, sim.olt.sn_seen, 0);
	olt_disable_sn(PLOAM_DISABLE_PARTICIPATE, true);
	wait_service(test, 4000);
	KUNIT_EXPECT_FALSE(test, *ponsim_param_emergency);
}

/* The receiver alone, for the first fibre on a new board: what the driver does
 * when nobody told it anything
 */
static void test_listen_only(struct kunit *test)
{
	char *buf = (char *)kunit_kzalloc(test, PAGE_SIZE, GFP_KERNEL);
	char *said = (char *)kunit_kzalloc(test, PAGE_SIZE, GFP_KERNEL);
	unsigned int messages, dropped, types;

	KUNIT_ASSERT_NOT_NULL(test, buf);
	KUNIT_ASSERT_NOT_NULL(test, said);
	KUNIT_EXPECT_TRUE(test, listen_default);
	*ponsim_param_listen = listen_default;
	start(test);
	sim_sleep(130000);
	olt_disable_sn(PLOAM_DISABLE_PARTICIPATE_ALL, false);
	sim_sleep(5000);
	show(ponsim_attr_ploam_rx, buf);
	show(ponsim_attr_discovery, said);
	*ponsim_param_listen = false;
	KUNIT_EXPECT_EQ(test, mac_state(), 7);
	KUNIT_EXPECT_EQ(test, sim.tx_changes, 0);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ(test, sim.olt.sn_seen, 0);
	KUNIT_ASSERT_EQ(test, sscanf(buf, "messages=%u dropped=%u types=%x",
				     &messages, &dropped, &types), 3);
	KUNIT_EXPECT_GT(test, messages, 100);
	KUNIT_EXPECT_EQ(test, dropped, 0);
	KUNIT_EXPECT_EQ(test, types, BIT(PLOAM_DOWN_UPSTREAM_OVERHEAD) |
				     BIT(PLOAM_DOWN_DISABLE_SN) |
				     BIT(PLOAM_DOWN_EXTENDED_BURST_LEN));
	/* It does not act on them, but tells what they said. */
	kunit_info(test, "%s", said);
	KUNIT_ASSERT_EQ(test, sscanf(said, "type=0x01 count=%u", &messages), 1);
	KUNIT_EXPECT_GT(test, messages, 10);
	KUNIT_EXPECT_NOT_NULL(test, strstr(said, "type=0x14 count="));
	KUNIT_EXPECT_NULL(test, strstr(said, "count=0 "));
}

/*
 * An OLT that asks for extended bursts and does not hear others. Without the
 * register the ONU stays in O3, as a GW040-NS did on hardware; with it O5. The
 * register answers only while the receiver is locked: an access too early counts
 * as a stall, and those fail every test.
 */
static void test_extended_bursts(struct kunit *test)
{
	int i;

	for (i = 0; i < 2; i++) {
		*ponsim_param_ext = i;
		ponsim_reset();
		sim.ext_works = true;
		sim.olt.needs_ext = true;
		start(test);
		if (i) {
			wait_service(test, 6000);
			sim.light = SIM_DARK;
			sim_sleep(3000);
			sim.light = SIM_LIGHT;
			wait_service(test, 20000);
			KUNIT_EXPECT_EQ(test, sim.olt.sn_missed, 0);
			KUNIT_EXPECT_NE(test, sim.phy[0x0408 / 4] & 0xffff, 0);
		} else {
			sim_sleep(8000);
			KUNIT_EXPECT_EQ(test, mac_state(), 3);
			KUNIT_EXPECT_GT(test, sim.olt.sn_missed, 2);
		}
		KUNIT_EXPECT_EQ(test, sim.stalls, 0);
		stop();
	}
	*ponsim_param_ext = false;
	/* listening does not need it and does not write it */
	*ponsim_param_listen = true;
	start(test);
	sim_sleep(3000);
	KUNIT_EXPECT_EQ(test, sim.phy[0x0408 / 4], 0);
	*ponsim_param_listen = false;
}

static void test_deactivate(struct kunit *test)
{
	int i;

	start(test);
	wait_service(test, 4000);
	sim_sleep(61000);
	olt_say(sim.olt.onu_id, PLOAM_DOWN_DEACTIVATE_ONU_ID, NULL, 0, 3);
	olt_start();
	sim_sleep(100);
	wait_service(test, 6000);

	/* Twice soon after O5: dark for a minute, then again */
	for (i = 0; i < 2; i++) {
		olt_say(PLOAM_ONU_BCAST, PLOAM_DOWN_DEACTIVATE_ONU_ID, NULL, 0,
			3);
		olt_start();
		sim_sleep(100);
		if (!i)
			wait_service(test, 6000);
	}
	KUNIT_EXPECT_EQ(test, mac_state(), 7);
	sim_sleep(50000);
	KUNIT_EXPECT_EQ(test, mac_state(), 7);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	wait_service(test, 20000);
}

static void test_rogue(struct kunit *test)
{
	unsigned long flags;

	*ponsim_param_rogue_ns = 40000;
	start(test);
	wait_service(test, 4000);
	raw_spin_lock_irqsave(&sim.lock, flags);
	KUNIT_EXPECT_TRUE(test, sim.phy[0x480c / 4] & BIT(12));
	sim.phy[0x4800 / 4] |= BIT(7);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	sim_sleep(3);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	sim_sleep(200000);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ(test, mac_state(), 7);
	*ponsim_param_rogue_ns = 0;
}

static void test_phy_irq_storm(struct kunit *test)
{
	start(test);
	wait_service(test, 4000);
	sim.phy_irq_stuck = true;
	sim_sleep(20000);
	kunit_info(test, "%u PHY interrupts\n", sim.irq_count[SIM_IRQ_PHY]);
	KUNIT_EXPECT_LT(test, sim.irq_count[SIM_IRQ_PHY], 20000);
	sim.phy_irq_stuck = false;
	wait_service(test, 130000);
}

static void test_uncalibrated(struct kunit *test)
{
	int i;

	for (i = 0; i < 3; i++) {
		ponsim_reset();
		sim.fe_calibrated = i != 0;
		sim.fe_unreadable = i == 1;
		if (i == 2)
			memset(sim.serial, 0xff, 8);
		start(test);
		/* longer than the registration watchdog, once */
		sim_sleep(i ? 5000 : 130000);
		KUNIT_EXPECT_TRUE(test, sim.tx_disable);
		KUNIT_EXPECT_EQ_MSG(test, sim.tx_changes, 0, "round %d", i);
		KUNIT_EXPECT_EQ(test, sim.olt.sn_seen, 0);
		stop();
	}
}

static void test_frontend_fault(struct kunit *test)
{
	start(test);
	wait_service(test, 4000);
	sim.fe_fault = true;
	sim.fe_tx = false;
	sim_sleep(130000);
	KUNIT_EXPECT_NE(test, mac_state(), 5);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	sim.fe_fault = false;
	wait_service(test, 1000000);
}

/* What the OLT tells another ONU on the same fibre changes nothing here */
static void test_other_onu(struct kunit *test)
{
	static const u8 other_sn[10] = { PLOAM_DISABLE_DENIED, 'T', 'E', 'S',
					 'T', 1, 2, 3, 4 };
	u8 delay[5] = {}, onu[] = { 0, PLOAM_ONU_BCAST };
	u32 eqd, bits;
	int i;

	start(test);
	wait_service(test, 4000);
	sim_sleep(200);
	eqd = ponsim_mac(GPON_EQD);
	bits = sim.phy[0x433c / 4];
	onu[0] = sim.olt.onu_id + 1;
	put_unaligned_be32(sim.olt.eqd + 8000, delay + 1);
	for (i = 0; i < ARRAY_SIZE(onu); i++) {
		olt_say(onu[i], PLOAM_DOWN_RANGING_TIME, delay, 5, 3);
		sim_sleep(300);
		KUNIT_EXPECT_EQ_MSG(test, ponsim_mac(GPON_EQD), eqd,
				    "sent to ONU %u", onu[i]);
		KUNIT_EXPECT_EQ(test, sim.phy[0x433c / 4], bits);
	}
	olt_say(onu[0], PLOAM_DOWN_DEACTIVATE_ONU_ID, NULL, 0, 3);
	olt_say(PLOAM_ONU_BCAST, PLOAM_DOWN_DISABLE_SN, other_sn, 10, 3);
	sim_sleep(1000);
	KUNIT_EXPECT_EQ(test, mac_state(), 5);
	KUNIT_EXPECT_FALSE(test, *ponsim_param_emergency);

	/* the same delay for this ONU does move it */
	sim.olt.eqd_moved = true;
	olt_say(sim.olt.onu_id, PLOAM_DOWN_RANGING_TIME, delay, 5, 3);
	sim_sleep(300);
	KUNIT_EXPECT_NE(test, ponsim_mac(GPON_EQD), eqd);
	KUNIT_EXPECT_EQ(test, mac_state(), 5);
}

static void test_lost_messages(struct kunit *test)
{
	int i;

	for (i = 2; i < 8; i++) {
		ponsim_reset();
		sim.drop_ploam = i;
		start(test);
		wait_service(test, 60000);
		stop();
	}
}

/* An interrupt in the middle of a message read by the poll */
static void test_fifo_race(struct kunit *test)
{
	int i;

	start(test);
	wait_service(test, 4000);
	sim_sleep(200);
	for (i = 0; i < 40; i++) {
		unsigned int acks = sim.olt.acks[PLOAM_DOWN_BER_INTERVAL];
		u8 ber[4] = { 0, 0, 0x10, i };

		sim.irq_race = 1;
		sim.irq_dead = true;
		olt_say(sim.olt.onu_id, PLOAM_DOWN_BER_INTERVAL, ber, 4, 1);
		sim_sleep(300);
		sim.irq_dead = false;
		sim_sleep(50);
		KUNIT_EXPECT_EQ_MSG(test, sim.olt.acks[PLOAM_DOWN_BER_INTERVAL],
				    acks + 3, "round %d", i);
		KUNIT_EXPECT_MEMEQ(test, sim.olt.ack + 2, ber, 4);
	}
}

static void test_stuck_hardware(struct kunit *test)
{
	int i;

	for (i = 0; i < 3; i++) {
		ponsim_reset();
		sim.mpi_stuck = i == 0;
		sim.gem_stuck = i == 1;
		sim.ploamu_stuck = i == 2;
		start(test);
		if (i == 0) {
			wait_service(test, 4000);
			stop();
			continue;
		}
		sim_sleep(30000);
		KUNIT_EXPECT_FALSE(test, sim.olt.omcc_acked);
		sim.gem_stuck = sim.ploamu_stuck = false;
		wait_service(test, 10000);
		stop();
	}
}

static void test_dying_gasp(struct kunit *test)
{
	start(test);
	wait_service(test, 4000);
	skb_queue_purge(&sim.tx);
	ponsim_gasp();
	sim_sleep(20);
	KUNIT_EXPECT_EQ(test, sim.irq_count[SIM_IRQ_GASP], 1);
	KUNIT_EXPECT_EQ(test, sim.olt.gasps, 3);
	KUNIT_EXPECT_EQ(test, skb_queue_len(&sim.tx), 1);
}

/* GEM ports get in each other's way when the index table is wrong. */
static void test_gem_counters(struct kunit *test)
{
	static const u16 gems[] = { 17, 100, 101, 1000, 4094 };
	u8 gem[14] = {}, tcont[4] = {}, mask[2] = { 0xff, 0xff };
	int i;

	start(test);
	wait_service(test, 4000);
	/* T-CONT 0x8001 gets the Alloc-ID of the PLOAM message */
	put_unaligned_be16(0x8000, tcont);
	put_unaligned_be16(SIM_ALLOC, tcont + 2);
	OMCI_OK(test, 8, 262, 0x8001, tcont, 4);
	for (i = 0; i < ARRAY_SIZE(gems); i++) {
		put_unaligned_be16(gems[i], gem);
		put_unaligned_be16(0x8001, gem + 2);
		gem[4] = 3;
		OMCI_OK(test, 4, 268, 0x100 + i, gem, 14);
		OMCI_OK(test, 4, 341, 0x100 + i, "\0\0", 2);
	}
	sim_sleep(500);
	for (i = 0; i < ARRAY_SIZE(gems); i++) {
		KUNIT_EXPECT_TRUE_MSG(test, test_bit(gems[i], sim.gem_valid),
				      "GEM port %u", gems[i]);
		ponsim_traffic(gems[i], false, 10 + i, 1000);
		ponsim_traffic(gems[i], true, 20 + i, 2000);
	}
	mask[0] = 0x3c;		/* attributes 3 to 6 */
	mask[1] = 0;
	for (i = 0; i < ARRAY_SIZE(gems); i++) {
		/* Get current data */
		u8 *a = omci(test, 28, 341, 0x100 + i, mask, 2);

		KUNIT_ASSERT_NOT_NULL(test, a);
		KUNIT_EXPECT_EQ(test, a[8], 0);
		KUNIT_EXPECT_EQ(test, get_unaligned_be32(a + 11), 20 + i);
		KUNIT_EXPECT_EQ(test, get_unaligned_be32(a + 15), 10 + i);
	}
}

static bool serves(u16 gem)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(sim.services); i++)
		if (sim.services[i].valid && sim.services[i].gem_port_id == gem)
			return true;
	return false;
}

/*
 * Internet on GEM port 100 and IPTV on 200 and 201 of one multicast GEM IWTP,
 * which some OLTs create as bidirectional. All of it is still there after the
 * fibre was out.
 */
static void test_iptv(struct kunit *test)
{
	u8 bridge[12] = { 0, 1, 0, 0x80, 0, 20, 0, 2, 0, 15 };
	u8 port[12] = { 0, 1, 1, 1, 1, 1 };
	u8 gem[14] = { 0, 100, 0x80, 0x01, 3 };
	u8 iwtp[14] = { 0, 0x20, 1 };
	u8 table[14] = { 0, 0x80, 0, 201, 0, 0, 0xef, 1, 1, 1, 0xef, 1, 1, 9 };
	u8 tcont[4] = { 0x80, 0 }, policy[3] = { 0x20, 0, 2 };
	u8 weight[3] = { 1, 0, 7 };
	char *buf = (char *)get_zeroed_page(GFP_KERNEL);
	int i;

	start(test);
	wait_service(test, 4000);
	show(ponsim_attr_drops, buf);
	KUNIT_EXPECT_STREQ(test, buf,
			   "policed=0 filtered=0 multicast=0 joins=0 reports=0\n");
	free_page((unsigned long)buf);
	put_unaligned_be16(SIM_ALLOC, tcont + 2);
	OMCI_OK(test, 8, 262, 0x8001, tcont, 4);
	OMCI_OK(test, 4, 45, 1, bridge, 12);
	OMCI_OK(test, 4, 47, 0x11, port, 12);
	OMCI_OK(test, 4, 268, 0x20, gem, 14);
	OMCI_OK(test, 4, 266, 0x20, iwtp, 14);
	memcpy(port + 2, "\x02\x05\x00\x20", 4);
	OMCI_OK(test, 4, 47, 0x12, port, 12);
	KUNIT_EXPECT_TRUE(test, serves(100));

	gem[1] = 200;
	OMCI_OK(test, 4, 268, 0x21, gem, 14);
	iwtp[1] = 0x21;
	OMCI_OK(test, 4, 281, 0x21, iwtp, 10);
	memcpy(port + 2, "\x03\x06\x00\x21", 4);
	OMCI_OK(test, 4, 47, 0x13, port, 12);
	OMCI_OK(test, 8, 281, 0x21, table, 14);
	/* Queues of T-CONT 0x8001 by weight; the first one gets 7. */
	OMCI_OK(test, 8, 277, 0x8008, weight, 3);
	OMCI_OK(test, 8, 262, 0x8001, policy, 3);

	for (i = 0; i < 2; i++) {
		int channel, weighted = 0;

		sim_sleep(500);
		KUNIT_EXPECT_TRUE(test, serves(100));
		KUNIT_EXPECT_FALSE(test, serves(200));
		KUNIT_EXPECT_TRUE(test, test_bit(200, sim.gem_valid));
		KUNIT_EXPECT_TRUE(test, test_bit(201, sim.gem_valid));
		for (channel = 0; channel < ARRAY_SIZE(sim.weights); channel++)
			if (memchr(sim.weights[channel], 7, 8)) {
				weighted++;
				KUNIT_EXPECT_EQ(test, sim.tcont[channel] & 0xfff,
						SIM_ALLOC);
			}
		KUNIT_EXPECT_EQ(test, weighted, 1);
		if (i)
			break;
		/* Long enough for the OLT to start all over */
		memset(sim.weights, 0, sizeof(sim.weights));
		sim.light = SIM_DARK;
		sim_sleep(5000);
		sim.light = SIM_LIGHT;
		wait_service(test, 10000);
	}
}

/* The vGP setup programs the oscillators, others keep the reset values. */
static void test_oscillators(struct kunit *test)
{
	int i;

	for (i = 0; i < 2; i++) {
		ponsim_reset();
		sim.xtal_25m = i;
		sim.needs_ncpo = true;
		start(test);
		wait_service(test, 4000);
		stop();
	}
	ponsim_reset();
	sim.needs_ncpo = true;
	*ponsim_param_ncpo = 0;
	start(test);
	sim_sleep(30000);
	KUNIT_EXPECT_EQ(test, mac_state(), 1);
	stop();
	*ponsim_param_ncpo = -1;
}

/* Remove and start at any moment of the activation */
static void test_restart(struct kunit *test)
{
	int i;

	for (i = 0; i < 60; i++) {
		start(test);
		sim_sleep(get_random_u32_below(700));
		if (i % 3 == 1)
			sim.light = SIM_DARK;
		stop();
		KUNIT_ASSERT_TRUE(test, sim.tx_disable);
		KUNIT_ASSERT_FALSE(test, sim.datapath);
		KUNIT_ASSERT_FALSE(test, sim.control);
		sim.light = SIM_LIGHT;
	}
	start(test);
	wait_service(test, 6000);
}

/*
 * Reboot: the drivers are shut down but stay, with their works and interrupts,
 * and the OLT goes on. Any state may be the one in which it happens.
 */
static void test_shutdown(struct kunit *test)
{
	unsigned int ms, on = 0, changes;
	int i;

	for (i = 0; i < 24; i++) {
		start(test);
		sim_sleep(i & 1 ? get_random_u32_below(1500) : 4000);
		xpon_dev->bus->shutdown(xpon_dev);
		KUNIT_EXPECT_TRUE(test, sim.tx_disable);
		changes = sim.tx_changes;
		sim.light = i % 3 ? SIM_LIGHT : SIM_DARK;
		for (ms = 0; ms < 8000; ms++) {
			if (ms == 2000)
				sim.light = SIM_LIGHT;
			if (ms == 6000)
				phy_dev->bus->shutdown(phy_dev);
			sim_sleep(1);
			on += !sim.tx_disable;
		}
		KUNIT_ASSERT_EQ_MSG(test, on, 0, "sends after shutdown, round %d", i);
		KUNIT_ASSERT_EQ_MSG(test, sim.tx_changes, changes,
				    "a pulse after shutdown, round %d", i);
		stop();
	}
	start(test);
	wait_service(test, 6000);
}

/* A panic and an emergency restart do not call .shutdown. */
static void test_panic(struct kunit *test)
{
	unsigned int changes;
	int i;

	for (i = 0; i < 2; i++) {
		start(test);
		wait_service(test, 6000);
		KUNIT_ASSERT_FALSE(test, sim.tx_disable);
		ponsim_last_off(to_platform_device(phy_dev), i);
		KUNIT_EXPECT_TRUE(test, sim.tx_disable);
		changes = sim.tx_changes;
		sim.light = SIM_DARK;
		sim_sleep(3000);
		sim.light = SIM_LIGHT;
		sim_sleep(8000);
		KUNIT_EXPECT_EQ(test, sim.tx_changes, changes);
		stop();
	}
}

/* Everything at once, for a while; it has to come back in the end. */
static void test_chaos(struct kunit *test)
{
	int i;

	start(test);
	wait_service(test, 4000);
	for (i = 0; i < 1500; i++) {
		u8 c[10];

		get_random_bytes(c, sizeof(c));
		switch (get_random_u32_below(8)) {
		case 0:
			sim.light = get_random_u32_below(3);
			break;
		case 1:
			sim.irq_dead = !sim.irq_dead;
			break;
		case 2:
			sim.gem_stuck = !sim.gem_stuck;
			break;
		case 3:
			sim.olt.popup = get_random_u32_below(3);
			break;
		case 4:
			sim.bip_per_ms = get_random_u32_below(5);
			break;
		default:
			/* any message but an emergency stop */
			olt_say(c[9] & 1 ? 0xff : sim.olt.onu_id,
				c[8] % 0x19 == 6 ? 9 : c[8] % 0x19, c, 10,
				1 + c[7] % 3);
		}
		sim_sleep(get_random_u32_below(300));
	}
	sim.irq_dead = sim.gem_stuck = false;
	sim.light = SIM_LIGHT;
	sim.olt.popup = OLT_DEACTIVATES;
	kunit_info(test, "%u activations, %u MAC resets, O%u\n",
		   sim.olt.activations, sim.mac_resets, mac_state());
	wait_service(test, 200000);
	sim.fifo_drops = 0;
}

/* ---- Suite ---- */

static int suite_init(struct kunit_suite *suite)
{
	wait_for_device_probe();
	phy_dev = ponsim_dev("airoha,en7523-xpon-phy");
	xpon_dev = ponsim_dev("airoha,en7523-xpon");
	if (!phy_dev || !xpon_dev)
		return -ENODEV;
	stop();
	return 0;
}

static int test_init(struct kunit *test)
{
	ponsim_reset();
	/* sending is an opt-in, also here */
	if (*ponsim_param_listen)
		listen_default = true;
	*ponsim_param_listen = false;
	return 0;
}

static void test_exit(struct kunit *test)
{
	stop();
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ_MSG(test, sim.stalls, 0,
			    "registers that hang the SoC");
	KUNIT_EXPECT_EQ_MSG(test, sim.bad_light, 0,
			    "transmitter on outside an activation");
	KUNIT_EXPECT_EQ(test, sim.fifo_drops, 0);
	ponsim_run(false);
}

static struct kunit_case cases[] = {
	KUNIT_CASE(test_activation),
	KUNIT_CASE(test_no_interrupt),
	KUNIT_CASE(test_popup),
	KUNIT_CASE_SLOW(test_fibre_pulls),
	KUNIT_CASE(test_flapping),
	KUNIT_CASE_SLOW(test_dark_start),
	KUNIT_CASE_SLOW(test_vgp_dark),
	KUNIT_CASE_SLOW(test_sta1_high),
	KUNIT_CASE(test_receiver_stuck),
	KUNIT_CASE_SLOW(test_emergency_stop),
	KUNIT_CASE_SLOW(test_listen_only),
	KUNIT_CASE_SLOW(test_extended_bursts),
	KUNIT_CASE(test_deactivate),
	KUNIT_CASE(test_rogue),
	KUNIT_CASE(test_phy_irq_storm),
	KUNIT_CASE_SLOW(test_uncalibrated),
	KUNIT_CASE_SLOW(test_frontend_fault),
	KUNIT_CASE(test_other_onu),
	KUNIT_CASE(test_lost_messages),
	KUNIT_CASE(test_fifo_race),
	KUNIT_CASE(test_stuck_hardware),
	KUNIT_CASE(test_dying_gasp),
	KUNIT_CASE(test_gem_counters),
	KUNIT_CASE(test_iptv),
	KUNIT_CASE(test_oscillators),
	KUNIT_CASE(test_restart),
	KUNIT_CASE_SLOW(test_shutdown),
	KUNIT_CASE_SLOW(test_panic),
	KUNIT_CASE_SLOW(test_chaos),
	{}
};

static struct kunit_suite suite = {
	.name = "xpon",
	.suite_init = suite_init,
	.init = test_init,
	.exit = test_exit,
	.test_cases = cases,
};
kunit_test_suite(suite);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("KUnit tests of the GPON drivers on simulated hardware");
