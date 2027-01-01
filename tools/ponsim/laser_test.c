// SPDX-License-Identifier: GPL-2.0-only
/* The EN7571 driver on simulated hardware, alone and under the GPON drivers */

#include <kunit/test.h>
#include <linux/delay.h>
#include <linux/moduleparam.h>
#include <linux/of.h>

#include "airoha_xpon.h"
#include "en7571.h"
#include "laser.h"
#include "ponsim.h"

#define KUNIT_EXPECT_NEAR(test, value, want, off) do {			\
	s64 __v = (value);						\
									\
	KUNIT_EXPECT_GE(test, __v, (s64)(want) - (off));		\
	KUNIT_EXPECT_LE(test, __v, (s64)(want) + (off));		\
} while (0)

static struct i2c_client *client;
static struct device *phy_dev, *xpon_dev;

static void sim_sleep(unsigned int ms)
{
	usleep_range(ms * 1000, ms * 1000);
}

static struct en7571_priv *chip(void)
{
	return i2c_get_clientdata(client);
}

static struct optical_frontend *fe(void)
{
	return chip()->lddla.frontend;
}

static u32 reg(u16 off)
{
	return get_unaligned_le32(&laser.regs[off]);
}

static void set_sw_loop(bool on)
{
	extern const struct kernel_param __start___param[], __stop___param[];
	const struct kernel_param *kp;

	for (kp = __start___param; kp < __stop___param; kp++)
		if (!strcmp(kp->name, "airoha_lddla.en7571_sw_loop"))
			kp->ops->set(on ? "1" : "0", kp);
}

static struct optical_frontend_state state(struct kunit *test)
{
	struct optical_frontend_state st = {};

	KUNIT_EXPECT_EQ(test, optical_frontend_get_state(fe(), &st), 0);
	return st;
}

static void start(struct kunit *test)
{
	KUNIT_ASSERT_EQ(test, device_attach(&client->dev), 1);
	KUNIT_EXPECT_FALSE(test, laser_on());
}

static void stop(void)
{
	if (client->dev.driver)
		device_release_driver(&client->dev);
}

/* What the MAC does to switch the light on. */
static int light(void)
{
	return optical_frontend_tx_enable(fe(), true) ?:
	       optical_frontend_tx_rearm(fe());
}

/* The set-points of the calibration are in the chip. */
static void check_programmed(struct kunit *test)
{
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_CTRL_9), 0x02000480);
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_CTRL_D), 0x01000300);
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_LIMITER_0) >> 16, 0x80);
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_LIMITER_2) >> 16, 0x32);
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_CTRL_6), 0x0fff0000);
	KUNIT_EXPECT_EQ(test, reg(EN7571_PWR_CTRL_C) >> 24, 3);
	KUNIT_EXPECT_EQ(test, reg(EN7571_T1DELAY) & 0xffffff, 0x2234aa);
	KUNIT_EXPECT_EQ(test, reg(EN7571_T1DELAY) >> 24 & 0x28, 0x08);
}

/* 40 degC at the optics: 35 V + 15 * 0.1 V. The driver starts with 20 degC. */
#define APD_COLD	0x31
#define APD_WARM	0x45

/* ---- The chip alone ---- */

static void test_bring_up(struct kunit *test)
{
	struct optical_frontend_telemetry t;

	start(test);
	check_programmed(test);
	KUNIT_EXPECT_TRUE(test, state(test).ready);
	KUNIT_EXPECT_TRUE(test, state(test).calibrated);
	KUNIT_EXPECT_FALSE(test, state(test).tx_enabled);

	KUNIT_EXPECT_EQ(test, light(), 0);
	KUNIT_EXPECT_TRUE(test, laser_on());
	KUNIT_EXPECT_TRUE(test, state(test).tx_enabled);
	KUNIT_EXPECT_NEAR(test, laser.regs[EN7571_APD_DAC_CODE], APD_COLD, 2);
	sim_sleep(90000);
	KUNIT_EXPECT_NEAR(test, laser.regs[EN7571_APD_DAC_CODE], APD_WARM, 2);

	KUNIT_ASSERT_EQ(test, optical_frontend_get_telemetry(fe(), &t), 0);
	KUNIT_EXPECT_NEAR(test, t.temperature_mc, 40000, 2000);
	KUNIT_EXPECT_NEAR(test, t.voltage_uv, 3300000, 20000);
	KUNIT_EXPECT_NEAR(test, t.tx_power_nw, 1600000, 40000);
	KUNIT_EXPECT_NEAR(test, t.bias_ua, 0x500 * 24, 1000);
	KUNIT_EXPECT_EQ(test, t.alarms, 0);
	KUNIT_EXPECT_LE(test, laser.max_ibias, 0x500);

	KUNIT_EXPECT_EQ(test, optical_frontend_tx_enable(fe(), false), 0);
	KUNIT_EXPECT_FALSE(test, laser_on());
	/* No light, no power to report */
	sim_sleep(11000);
	KUNIT_ASSERT_EQ(test, optical_frontend_get_telemetry(fe(), &t), 0);
	KUNIT_EXPECT_LE(test, t.tx_power_nw, 100);
}

/* Without the calibration of the unit the laser stays off. */
static void test_uncalibrated(struct kunit *test)
{
	memset(laser.cal, 0xff, sizeof(laser.cal));
	if (device_attach(&client->dev) == 1) {
		KUNIT_EXPECT_FALSE(test, state(test).calibrated);
		KUNIT_EXPECT_NE(test, light(), 0);
	}
	KUNIT_EXPECT_FALSE(test, laser_on());
	KUNIT_EXPECT_EQ(test, laser.max_ibias, 0);
}

/* Single errors on the bus must not be seen at all. */
static void test_glitches(struct kunit *test)
{
	int i;

	laser.glitch = 3;
	start(test);
	check_programmed(test);
	for (i = 0; i < 20; i++) {
		laser.late = i & 1;
		KUNIT_EXPECT_EQ(test, light(), 0);
		KUNIT_EXPECT_TRUE(test, laser_on());
		sim_sleep(1700);
		KUNIT_EXPECT_EQ(test, optical_frontend_tx_enable(fe(), false), 0);
		KUNIT_EXPECT_FALSE(test, laser_on());
	}
	KUNIT_EXPECT_EQ(test, chip()->lddla.i2c_errors, 0);
	check_programmed(test);
}

/*
 * The bus fails for good at every single step of an operation. Either the
 * operation reports it and the frontend is not ready, or everything is in order.
 */
static void test_failures(struct kunit *test)
{
	unsigned int op, k, n, i;
	int ret;

	start(test);
	for (op = 0; op < 3; op++) {
		for (k = 0, n = 1; k < n; k++) {
			if (op)
				KUNIT_ASSERT_EQ(test, light(), 0);
			laser.late = k & 1;
			laser.fail_at = laser.transfers + k;
			laser.fail_count = op == 2 ? 6 : 3;
			n = laser.transfers;
			ret = op == 0 ? optical_frontend_tx_enable(fe(), true) :
			      op == 1 ? optical_frontend_tx_rearm(fe()) :
			      optical_frontend_tx_enable(fe(), false);
			n = laser.transfers - n;
			laser.fail_count = 0;
			KUNIT_ASSERT_LT(test, n, 200);

			KUNIT_EXPECT_EQ_MSG(test, !!ret, state(test).tx_fault,
					    "operation %u, transfer %u: %d", op,
					    k, ret);
			if (op == 2 && !ret)
				KUNIT_EXPECT_FALSE(test, laser_on());
			if (!ret) {
				optical_frontend_tx_enable(fe(), false);
				continue;
			}
			KUNIT_EXPECT_FALSE(test, state(test).ready);
			for (i = 0; state(test).tx_fault && i < 200; i++)
				sim_sleep(100);
			KUNIT_ASSERT_TRUE_MSG(test, state(test).ready,
					      "operation %u, transfer %u", op, k);
			KUNIT_EXPECT_FALSE(test, laser_on());
			check_programmed(test);
		}
		kunit_info(test, "operation %u: %u transfers\n", op, n);
	}
}

/*
 * The chip resets by itself and answers on. The receiver must get its APD bias
 * back and the laser must not come on by itself, but not without end.
 */
static void test_silent_reset(struct kunit *test)
{
	unsigned int i, resets;

	start(test);
	for (i = 0; i < 5; i++) {
		if (i & 1)
			KUNIT_EXPECT_EQ(test, light(), 0);
		sim_sleep(20000);
		resets = laser.resets;
		laser_reset();
		KUNIT_ASSERT_EQ(test, laser.regs[EN7571_APD_DAC_CODE + 1], 0);
		sim_sleep(3000);
		KUNIT_EXPECT_EQ(test, laser.resets, resets + 1 + (i < 3));
		KUNIT_EXPECT_EQ(test, laser.regs[EN7571_APD_DAC_CODE + 1], i < 3);
		KUNIT_EXPECT_FALSE(test, laser_on());
		if (i < 3) {
			check_programmed(test);
			KUNIT_EXPECT_TRUE(test, state(test).ready);
			KUNIT_EXPECT_FALSE(test, state(test).tx_enabled);
		}
		optical_frontend_tx_enable(fe(), false);
	}
	KUNIT_EXPECT_EQ(test, chip()->lddla.i2c_errors, 0);
}

/* A chip that is not programmed completely must not light up. */
static void test_bad_start(struct kunit *test)
{
	unsigned int k, n, i;

	start(test);
	n = laser.transfers;
	kunit_info(test, "%u transfers to start\n", n);
	stop();
	for (k = 0; k < n; k += 1 + k / 40) {
		laser_defaults();
		laser.fail_at = k;
		laser.fail_count = 3;
		if (device_attach(&client->dev) != 1) {
			KUNIT_EXPECT_FALSE(test, laser_on());
			continue;
		}
		laser.fail_count = 0;
		if (light()) {
			KUNIT_EXPECT_FALSE(test, laser_on());
			for (i = 0; state(test).tx_fault && i < 200; i++)
				sim_sleep(100);
			KUNIT_ASSERT_EQ_MSG(test, light(), 0, "transfer %u", k);
		}
		check_programmed(test);
		if (test->status == KUNIT_FAILURE) {
			kunit_err(test, "transfer %u of %u\n", k, n);
			break;
		}
		stop();
	}
}

/* Failing measurements must not turn into currents, voltages or readings. */
static void test_bad_readings(struct kunit *test)
{
	struct optical_frontend_telemetry t;
	unsigned int i;

	start(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
	for (i = 0; i < 400; i++) {
		laser.fail_at = laser.transfers + get_random_u32_below(120);
		laser.fail_count = 3 + get_random_u32_below(20);
		sim_sleep(1000);
		if (state(test).tx_fault || optical_frontend_get_telemetry(fe(), &t))
			continue;
		if (t.valid & OPTICAL_FRONTEND_TELEMETRY_F_TEMPERATURE)
			KUNIT_EXPECT_NEAR(test, t.temperature_mc, 40000, 2000);
		if (t.valid & OPTICAL_FRONTEND_TELEMETRY_F_VOLTAGE)
			KUNIT_EXPECT_NEAR(test, t.voltage_uv, 3300000, 20000);
		if (t.valid & OPTICAL_FRONTEND_TELEMETRY_F_BIAS)
			KUNIT_EXPECT_NEAR(test, t.bias_ua, 0x500 * 24, 1000);
		if (t.valid & OPTICAL_FRONTEND_TELEMETRY_F_TX_POWER)
			KUNIT_EXPECT_NEAR(test, t.tx_power_nw, 1600000, 40000);
	}
	KUNIT_EXPECT_GT(test, chip()->lddla.i2c_errors, 20);
	KUNIT_EXPECT_LE(test, laser.max_apd, APD_WARM + 2);
	KUNIT_EXPECT_LE(test, laser.max_ibias, 0x500);
	KUNIT_EXPECT_FALSE(test, chip()->lddla.tx_fault_latched);
}

/* A dead ADC reads 492 degC. That must reach neither the APD nor the OLT. */
static void test_dead_adc(struct kunit *test)
{
	struct optical_frontend_telemetry t;
	unsigned int i;

	start(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
	sim_sleep(3000);
	KUNIT_ASSERT_EQ(test, optical_frontend_get_telemetry(fe(), &t), 0);
	KUNIT_EXPECT_TRUE(test, t.valid & OPTICAL_FRONTEND_TELEMETRY_F_TEMPERATURE);
	laser.adc_dead = true;
	for (i = 0; i < 60; i++) {
		sim_sleep(1000);
		KUNIT_ASSERT_EQ(test, optical_frontend_get_telemetry(fe(), &t), 0);
		KUNIT_EXPECT_FALSE(test, t.valid & OPTICAL_FRONTEND_TELEMETRY_F_TEMPERATURE);
		KUNIT_EXPECT_NEAR(test, chip()->bosa_temp_mc, 40000, 2000);
	}
	KUNIT_EXPECT_LE(test, laser.max_apd, APD_WARM + 2);
	laser.adc_dead = false;
	sim_sleep(3000);
	KUNIT_ASSERT_EQ(test, optical_frontend_get_telemetry(fe(), &t), 0);
	KUNIT_EXPECT_TRUE(test, t.valid & OPTICAL_FRONTEND_TELEMETRY_F_TEMPERATURE);
}

/* The bus is gone for a while and comes back. */
static void test_dead_bus(struct kunit *test)
{
	start(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
	laser.dead = true;
	KUNIT_EXPECT_NE(test, optical_frontend_tx_enable(fe(), false), 0);
	KUNIT_EXPECT_TRUE(test, state(test).tx_fault);
	sim_sleep(60000);
	KUNIT_EXPECT_NE(test, light(), 0);
	laser.dead = false;
	sim_sleep(8000);
	KUNIT_EXPECT_TRUE(test, state(test).ready);
	KUNIT_EXPECT_FALSE(test, laser_on());
	check_programmed(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
}

/* Light outside a burst: twice is an accident, three times within an hour not. */
static void test_rogue(struct kunit *test)
{
	int i;

	start(test);
	for (i = 0; i < 6; i++) {
		/* the last strike is more than an hour old */
		KUNIT_EXPECT_EQ(test, light(), 0);
		laser.regs[EN7571_ROGUE_ONU_DET_CTRL + 1] |= 0x04;
		sim_sleep(1500);
		KUNIT_EXPECT_EQ(test, light(), 0);
		KUNIT_EXPECT_EQ(test, reg(EN7571_ROGUE_ONU_DET_CTRL) &
				EN7571_ROGUE_ONU_STATUS_MASK, 0);
		chip()->rogue_last -= 3700 * HZ;
		sim_sleep(1500);
	}
	for (i = 0; i < 2; i++) {
		laser.regs[EN7571_ROGUE_ONU_DET_CTRL + 1] |= 0x04;
		KUNIT_EXPECT_EQ(test, light(), 0);
	}
	laser.regs[EN7571_ROGUE_ONU_DET_CTRL + 1] |= 0x04;
	KUNIT_EXPECT_NE(test, light(), 0);
	KUNIT_EXPECT_FALSE(test, laser_on());
	KUNIT_EXPECT_TRUE(test, state(test).tx_fault);
	/* for good */
	chip()->rogue_last -= 3700 * HZ;
	sim_sleep(3000);
	KUNIT_EXPECT_NE(test, light(), 0);
	KUNIT_EXPECT_FALSE(test, laser_on());
}

/* A worn laser needs more and more current; the driver gives up in time. */
static void test_high_bias(struct kunit *test)
{
	start(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
	sim_sleep(20000);
	KUNIT_EXPECT_TRUE(test, laser_on());
	laser.gain = 30;
	sim_sleep(25000);
	KUNIT_EXPECT_FALSE(test, laser_on());
	KUNIT_EXPECT_TRUE(test, state(test).tx_fault);
	KUNIT_EXPECT_NE(test, light(), 0);
}

/* The optional loop in software */
static void test_sw_loop(struct kunit *test)
{
	unsigned int i;
	u32 pav;

	set_sw_loop(true);
	start(test);
	KUNIT_EXPECT_EQ(test, light(), 0);
	sim_sleep(5000);
	KUNIT_EXPECT_FALSE(test, chip()->sw_loop);
	optical_frontend_set_in_service(fe(), true);
	sim_sleep(3000);
	KUNIT_EXPECT_TRUE(test, chip()->sw_loop);
	KUNIT_EXPECT_TRUE(test, laser_on());

	/* follows a slow change of the laser, never far above */
	laser.max_ibias = 0;
	for (i = 0; i < 20; i++) {
		laser.gain--;
		sim_sleep(20000);
	}
	pav = (get_unaligned_le16(&laser.regs[EN7571_P0_PWR_CTRL_CS2]) % 4096 +
	       get_unaligned_le16(&laser.regs[EN7571_P1_PWR_CTRL_CS2]) % 4096 /
	       2) * laser.gain / 200;
	KUNIT_EXPECT_NEAR(test, pav, 0x300, 24);
	KUNIT_EXPECT_LE(test, laser.max_ibias, 0x680);

	/* the bus fails now and then */
	for (i = 0; i < 100; i++) {
		laser.fail_at = laser.transfers + get_random_u32_below(60);
		laser.fail_count = 3 + get_random_u32_below(9);
		sim_sleep(1000);
	}
	KUNIT_EXPECT_LE(test, laser.max_ibias, 0x6a0);
	KUNIT_EXPECT_LE(test, laser.max_imod, 0x300);
	laser.fail_count = 0;
	sim_sleep(20000);

	optical_frontend_set_in_service(fe(), false);
	sim_sleep(3000);
	KUNIT_EXPECT_FALSE(test, chip()->sw_loop);
	KUNIT_EXPECT_EQ(test, reg(EN7571_P0_PWR_CTRL_CS3) & 3, 0);
	KUNIT_EXPECT_EQ(test, optical_frontend_tx_enable(fe(), false), 0);
	KUNIT_EXPECT_FALSE(test, laser_on());
	set_sw_loop(false);
}

/* Removed at any moment, the laser is off. */
static void test_removal(struct kunit *test)
{
	int i;

	for (i = 0; i < 40; i++) {
		start(test);
		KUNIT_EXPECT_EQ(test, light(), 0);
		sim_sleep(get_random_u32_below(3000));
		stop();
		KUNIT_EXPECT_FALSE(test, laser_on());
	}
}

/* ---- Under the GPON drivers ---- */

static bool in_service(void)
{
	return (ponsim_mac(GPON_ACTIVATION_ST) & 7) == 5 &&
	       sim.olt.state == OLT_OPER && sim.olt.omcc_acked &&
	       sim.olt.alloc_acked;
}

static void wait_service(struct kunit *test, unsigned int ms)
{
	while (!in_service()) {
		KUNIT_ASSERT_NE_MSG(test, ms, 0, "no service: O%u, OLT %u",
				    ponsim_mac(GPON_ACTIVATION_ST) & 7,
				    sim.olt.state);
		ms--;
		sim_sleep(1);
	}
}

static void link_start(struct kunit *test)
{
	if (!sim.en7571)
		kunit_skip(test, "needs the tree with optical-frontends = <&laser>");
	start(test);
	ponsim_run(true);
	KUNIT_ASSERT_EQ(test, device_attach(phy_dev), 1);
	*ponsim_param_listen = false;	/* the driver only listens otherwise */
	KUNIT_ASSERT_EQ(test, device_attach(xpon_dev), 1);
}

static void test_link(struct kunit *test)
{
	int i;

	link_start(test);
	wait_service(test, 6000);
	kunit_info(test, "service after %llu ms\n", sim.ms);
	KUNIT_EXPECT_TRUE(test, laser_on());
	for (i = 0; i < 30; i++) {
		sim.light = SIM_DARK;
		sim_sleep(1 + get_random_u32_below(4000));
		sim.light = SIM_LIGHT;
		wait_service(test, 15000);
	}
}

/* Faults of the bus delay the service, but it always comes back. */
static void test_link_bus_faults(struct kunit *test)
{
	int i;

	/* The rearm runs with TX_DISABLE released; retries make it longer. */
	sim.rearm_ms = 25;
	link_start(test);
	for (i = 0; i < 40; i++) {
		laser.fail_at = laser.transfers + get_random_u32_below(100);
		laser.fail_count = 3 + get_random_u32_below(30);
		laser.late = i & 1;
		if (i & 2)
			sim.light = SIM_DARK;
		sim_sleep(get_random_u32_below(3000));
		sim.light = SIM_LIGHT;
	}
	laser.dead = true;
	sim.light = SIM_DARK;
	sim_sleep(20000);
	sim.light = SIM_LIGHT;
	sim_sleep(20000);
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	laser.dead = false;
	laser.fail_count = 0;
	wait_service(test, 90000);
	KUNIT_EXPECT_LE(test, laser.max_ibias, 0x500);
}

/* The chip resets by itself while the link carries traffic. */
static void test_link_silent_reset(struct kunit *test)
{
	int i;

	link_start(test);
	wait_service(test, 6000);
	for (i = 0; i < 3; i++) {
		/* Deactivated twice soon after O5, the MAC stays dark for 60 s. */
		sim_sleep(60000 + get_random_u32_below(3000));
		laser_reset();
		KUNIT_EXPECT_FALSE(test, laser_on());
		sim_sleep(3000);
		wait_service(test, 90000);
		KUNIT_EXPECT_TRUE(test, laser_on());
		KUNIT_EXPECT_EQ(test, laser.regs[EN7571_APD_DAC_CODE + 1], 1);
	}
}

/* Three times light at the wrong moment, and the ONU stays dark. */
static void test_link_rogue(struct kunit *test)
{
	int i;

	link_start(test);
	wait_service(test, 6000);
	for (i = 0; i < 2; i++) {
		laser.regs[EN7571_ROGUE_ONU_DET_CTRL + 1] |= 0x04;
		sim.light = SIM_DARK;
		sim_sleep(500);
		sim.light = SIM_LIGHT;
		wait_service(test, 20000);
	}
	laser.regs[EN7571_ROGUE_ONU_DET_CTRL + 1] |= 0x04;
	sim.light = SIM_DARK;
	sim_sleep(500);
	sim.light = SIM_LIGHT;
	sim_sleep(60000);
	KUNIT_EXPECT_FALSE(test, in_service());
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_FALSE(test, laser_on());
}

/* ---- Suite ---- */

static int suite_init(struct kunit_suite *suite)
{
	struct device_node *np, *fe_np;

	wait_for_device_probe();
	np = of_find_compatible_node(NULL, NULL, "airoha,en7571");
	client = of_find_i2c_device_by_node(np);
	phy_dev = ponsim_dev("airoha,en7523-xpon-phy");
	xpon_dev = ponsim_dev("airoha,en7523-xpon");
	if (!client || !phy_dev || !xpon_dev)
		return -ENODEV;
	fe_np = of_parse_phandle(xpon_dev->of_node, "optical-frontends", 0);
	sim.en7571 = fe_np == np;
	of_node_put(fe_np);
	of_node_put(np);
	return 0;
}

static void stop_all(void)
{
	if (xpon_dev->driver)
		device_release_driver(xpon_dev);
	if (phy_dev->driver)
		device_release_driver(phy_dev);
	stop();
}

static int test_init(struct kunit *test)
{
	stop_all();
	ponsim_reset();
	laser_defaults();
	return 0;
}

static void test_exit(struct kunit *test)
{
	laser.dead = false;
	laser.glitch = laser.fail_count = 0;
	stop_all();
	KUNIT_EXPECT_FALSE(test, laser_on());
	KUNIT_EXPECT_TRUE(test, sim.tx_disable);
	KUNIT_EXPECT_EQ(test, sim.bad_light, 0);
	KUNIT_EXPECT_EQ(test, sim.stalls, 0);
	ponsim_run(false);
}

static struct kunit_case cases[] = {
	KUNIT_CASE(test_bring_up),
	KUNIT_CASE(test_uncalibrated),
	KUNIT_CASE(test_glitches),
	KUNIT_CASE_SLOW(test_failures),
	KUNIT_CASE_SLOW(test_silent_reset),
	KUNIT_CASE_SLOW(test_bad_start),
	KUNIT_CASE_SLOW(test_bad_readings),
	KUNIT_CASE_SLOW(test_dead_adc),
	KUNIT_CASE(test_dead_bus),
	KUNIT_CASE(test_rogue),
	KUNIT_CASE(test_high_bias),
	KUNIT_CASE_SLOW(test_sw_loop),
	KUNIT_CASE(test_removal),
	KUNIT_CASE(test_link),
	KUNIT_CASE(test_link_bus_faults),
	KUNIT_CASE(test_link_silent_reset),
	KUNIT_CASE(test_link_rogue),
	{}
};

static struct kunit_suite suite = {
	.name = "en7571",
	.suite_init = suite_init,
	.init = test_init,
	.exit = test_exit,
	.test_cases = cases,
};
kunit_test_suite(suite);
