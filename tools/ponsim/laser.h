/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef PONSIM_LASER_H
#define PONSIM_LASER_H

#include <linux/i2c.h>
#include <linux/types.h>

struct laser {
	u8 regs[0x310];
	__le32 cal[100];
	unsigned int gain;	/* light for the current, percent */
	int temp_mc;		/* of the chip */

	/* faults */
	unsigned int transfers;
	unsigned int fail_at, fail_count;
	unsigned int glitch;	/* every n-th transfer fails */
	bool late;		/* failed writes arrive all the same */
	bool dead;
	bool adc_dead;

	/* what happened */
	u32 max_ibias, max_imod;
	u8 max_apd;
	unsigned int resets;

	struct i2c_adapter adapter;	/* last: survives laser_defaults() */
};

extern struct laser laser;

void laser_defaults(void);
void laser_reset(void);
bool laser_on(void);

#endif
