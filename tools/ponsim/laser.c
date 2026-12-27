// SPDX-License-Identifier: GPL-2.0-only
/*
 * EN7571 laser driver on a simulated I2C bus
 *
 * The bus answers after the time a transfer takes at 400 kHz and can fail
 * any transfer. The currents follow the set-points at once; how the real loops
 * settle is not modelled.
 */

#include <linux/delay.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/unaligned.h>

#include "en7571_regs.h"
#include "laser.h"

struct laser laser;

#define R(reg)		laser.regs[reg]
#define CAL(off)	laser.cal[(off) / 4]
#define R12(reg)	(get_unaligned_le16(&laser.regs[reg]) & 0xfff)

/* ADC codes at the default slope of 5.474 mV */
#define UV_TO_CODE(uv)	((uv) / 5474)

static bool laser_open_loop(void)
{
	return (R(EN7571_P0_PWR_CTRL_CS3) & 3) == EN7571_ERC_OPEN_LOOP;
}

bool laser_on(void)
{
	return R(EN7571_PWR_CTRL_0) & EN7571_PWR_CTRL_EN &&
	       R(EN7571_PWR_CTRL_0 + 1) & EN7571_DCL_RST_B;
}

/* Average power as the PWRADC sees it, in units of the Pav set-point */
static u32 laser_pav(u32 ibias, u32 imod)
{
	return (ibias + imod / 2) * laser.gain / 200;
}

static void laser_currents(u32 *ibias, u32 *imod)
{
	u32 sum = R12(EN7571_PWR_CTRL_D) * 200 / laser.gain;

	*ibias = *imod = 0;
	if (!laser_on())
		return;
	if (laser_open_loop()) {
		*ibias = R12(EN7571_P0_PWR_CTRL_CS2);
		*imod = R12(EN7571_P1_PWR_CTRL_CS2);
		return;
	}
	*imod = R12(EN7571_PWR_CTRL_9 + 2);
	*ibias = clamp_t(int, sum - *imod / 2, 0, 0xfff);
}

static void laser_reset(void)
{
	memset(laser.regs, 0, sizeof(laser.regs));
	R(EN7571_FT_ADC_CLK_CLR) = EN7571_ID1;
	R(EN7571_DUMMY) = EN7571_ID2_MIN;
	R(EN7571_RG_EFUSE_TEMP) = 0;
	laser.resets++;
}

void laser_defaults(void)
{
	memset(&laser, 0, offsetof(struct laser, adapter));
	laser.gain = 100;
	laser.temp_mc = 45000;
	laser_reset();
	laser.resets = 0;

	/* Made up; no real unit has these. */
	memset(laser.cal, 0xff, sizeof(laser.cal));
	CAL(EN7571_FL_IAV_IMOD) = cpu_to_le32(0x480 << 16 | 0x200);
	CAL(EN7571_FL_PAV_P1) = cpu_to_le32(0x300 << 16 | 0x100);
	CAL(EN7571_FL_OPEN_LOOP_SEED) = cpu_to_le32(0x480 << 16 | 0x200);
	CAL(EN7571_FL_T0CT1C) = cpu_to_le32(0x342200aa);
	CAL(EN7571_FL_DDMI_TX_P1) = cpu_to_le32(160 << 16 | 0x3000);
	CAL(EN7571_FL_DDMI_RX_P1) = cpu_to_le32(10000 << 16 | 20000);
	CAL(EN7571_FL_DDMI_RX_P2) = cpu_to_le32(1000 << 16 | 2000);
	CAL(EN7571_FL_DDMI_RX_P3) = cpu_to_le32(100 << 16 | 200);
	CAL(EN7571_FL_MAGIC) = cpu_to_le32(0x07050701);
}

static u16 laser_adc(void)
{
	/* degC = 495.8 - 3.44 - 327.5 * V */
	int temp_uv = div_s64((492360LL - laser.temp_mc) * 10000, 3275);

	if (laser.adc_dead)
		return 0;
	if (R(EN7571_SVADC_PD + 1) & 0x4c)
		return UV_TO_CODE(875000);
	switch (R(EN7571_SVADC_PD) & 0x1e) {
	case EN7571_ADC_SELECT_BG_1V76:
		return UV_TO_CODE(1760000);
	case EN7571_ADC_SELECT_TEMPERATURE:
		return UV_TO_CODE(temp_uv);
	case EN7571_ADC_RSSI_ENABLE:
		return R(EN7571_LA_PWD + 1) & EN7571_RSSI_VMODE_EN ? 200 : 230;
	default:
		return UV_TO_CODE(1650000);	/* half of 3.3 V */
	}
}

static u8 laser_read(u16 reg)
{
	u32 ibias, imod;

	laser_currents(&ibias, &imod);
	put_unaligned_le16(ibias, &R(EN7571_P0_PWR_CTRL_CS3 + 2));
	put_unaligned_le16(imod, &R(EN7571_P1_PWR_CTRL_CS3 + 2));
	put_unaligned_le16((ibias * 0x472 + imod * 0x200) >> 10,
			   &R(EN7571_RO_PWR_CTRL_3));
	return R(reg);
}

static void laser_accumulate(u16 reg, u32 sum, u8 valid)
{
	R(reg) = sum;
	R(reg + 1) = sum >> 8;
	R(reg + 2) = (sum >> 16 & 0xf) | valid;
}

static void laser_write(u16 reg, u8 val)
{
	u32 ibias, imod;

	R(reg) = val;
	switch (reg) {
	case EN7571_SW_RESET:
		if (val & 1)
			laser_reset();
		break;
	case EN7571_PROBE_CONTROL + 1:
		put_unaligned_le16(laser_adc(), &R(EN7571_ADC_PROBE_STATUS));
		break;
	case EN7571_RG_PWRADC_DATA2 + 3:
		if (!(val & EN7571_PWRADC_TRIG))
			break;
		R(reg) &= ~EN7571_PWRADC_TRIG;
		laser_currents(&ibias, &imod);
		/* The Pav set-point is the sum of 1024 samples over 256. */
		laser_accumulate(EN7571_RG_PWRADC_DATA2,
				 max(laser_pav(ibias, imod), 16U) << 8,
				 EN7571_PWRADC_VALID);
		break;
	case EN7571_RG_ADLCH_CTRL + 3:
		if (!(val & EN7571_ADLCH_TRIG))
			break;
		R(reg) &= ~EN7571_ADLCH_TRIG;
		laser_accumulate(EN7571_RG_ADLCH_CTRL, 120 << 10, 0x80);
		break;
	case EN7571_SAFE_PROTECT + 1:
		if (val & EN7571_SAFE_CIRCUIT_RESET)
			R(reg) &= ~(EN7571_SAFE_CIRCUIT_RESET | 0x80);
		break;
	case EN7571_ROGUE_ONU_DET_CTRL + 1:
		if (val & EN7571_ROGUE_ONU_CLEAR)
			R(reg) &= ~(EN7571_ROGUE_ONU_CLEAR | 0x04);
		break;
	}

	laser_currents(&ibias, &imod);
	laser.max_ibias = max(laser.max_ibias, ibias);
	laser.max_imod = max(laser.max_imod, imod);
	laser.max_apd = max(laser.max_apd, R(EN7571_APD_DAC_CODE));
}

static bool laser_fails(void)
{
	unsigned int n = laser.transfers++;

	if (laser.dead)
		return true;
	if (laser.glitch && !(n % laser.glitch))
		return true;
	return n >= laser.fail_at && n < laser.fail_at + laser.fail_count;
}

static int laser_xfer(struct i2c_adapter *adap, struct i2c_msg *msg, int num)
{
	unsigned int bytes = 0;
	bool fails;
	u16 reg;
	int i;

	for (i = 0; i < num; i++)
		bytes += msg[i].len + 1;
	usleep_range(bytes * 23, bytes * 23 + 10);

	if (msg->addr != 0x70 || msg->flags & I2C_M_RD || msg->len < 2)
		return -ENXIO;
	reg = get_unaligned_be16(msg->buf);
	if (WARN_ON_ONCE(reg + 4 > sizeof(laser.regs)))
		return -ENXIO;

	fails = laser_fails();
	/* A write can get through although the end of it went wrong. */
	if (fails && !(laser.late && num == 1))
		return -EIO;
	for (i = 2; i < msg->len; i++)
		laser_write(reg + i - 2, msg->buf[i]);
	if (num > 1)
		for (i = 0; i < msg[1].len; i++)
			msg[1].buf[i] = laser_read(reg + i);
	return fails ? -EIO : num;
}

static u32 laser_func(struct i2c_adapter *adap)
{
	return I2C_FUNC_I2C;
}

static const struct i2c_algorithm laser_algo = {
	.master_xfer = laser_xfer,
	.functionality = laser_func,
};

static int laser_probe(struct platform_device *pdev)
{
	laser_defaults();
	laser.adapter.owner = THIS_MODULE;
	laser.adapter.algo = &laser_algo;
	laser.adapter.dev.parent = &pdev->dev;
	laser.adapter.dev.of_node = pdev->dev.of_node;
	strscpy(laser.adapter.name, "ponsim");
	return devm_i2c_add_adapter(&pdev->dev, &laser.adapter);
}

static const struct of_device_id laser_match[] = {
	{ .compatible = "ponsim,i2c" },
	{}
};

static struct platform_driver laser_driver = {
	.probe = laser_probe,
	.driver = {
		.name = "ponsim-i2c",
		.of_match_table = laser_match,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(laser_driver);
