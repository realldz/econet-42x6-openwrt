// SPDX-License-Identifier: GPL-2.0-only
/* Registers, interrupts, resets, GPIO, serial number and optics */

#include <linux/bitfield.h>
#include <linux/gpio/driver.h>
#include <linux/hardirq.h>
#include <linux/interrupt.h>
#include <linux/irq.h>
#include <linux/irqdomain.h>
#include <linux/logic_iomem.h>
#include <linux/module.h>
#include <linux/nvmem-provider.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/optical_frontend.h>
#include <linux/platform_device.h>
#include <linux/reset-controller.h>

#include "airoha_xpon.h"
#include "laser.h"
#include "ponsim.h"

#define DEAD		0xdeadbeef
#define LOCK_MS		15
/* what two boards show around the bits that the driver writes */
#define SERDES_CTRL0_RESET	0x00100380

#define PHY(reg)	sim.phy[(reg) / 4]
#define MAC(reg)	sim.mac[(reg) / 4]
#define SCU(reg)	sim.scu[(reg) / 4]

struct ponsim sim;

/* ---- Interrupts ---- */

static bool sim_line(int n)
{
	switch (n) {
	case SIM_IRQ_PHY:
		return !sim.phy_reset &&
		       ((PHY(0x05f8) & PHY(0x05f0)) ||
			(PHY(0x4800) & PHY(0x4804)));
	case SIM_IRQ_MAC:
		return !sim.mac_reset &&
		       (MAC(GPON_INT_STATUS) & MAC(GPON_INT_ENABLE));
	default:
		return SCU(XPON_SCU_DYING_GASP) & XPON_SCU_DYING_GASP_STATUS;
	}
}

static bool sim_pending(int n)
{
	unsigned long flags;
	bool on;

	raw_spin_lock_irqsave(&sim.lock, flags);
	on = !sim.irq_dead && !sim.masked[n] && sim_line(n);
	if (on)
		sim.irq_count[n]++;
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	return on;
}

static enum hrtimer_restart sim_kick(struct hrtimer *timer)
{
	bool again = false;
	int n;

	for (n = 0; n < SIM_IRQS; n++)
		if (sim_pending(n)) {
			generic_handle_domain_irq(sim.domain, n);
			again = true;
		}
	if (!again)
		return HRTIMER_NORESTART;
	hrtimer_forward_now(timer, us_to_ktime(5));
	return HRTIMER_RESTART;
}

static void sim_wake(void)
{
	int n;

	for (n = 0; n < SIM_IRQS; n++)
		if (!sim.irq_dead && !sim.masked[n] && sim_line(n) &&
		    !hrtimer_active(&sim.kick)) {
			hrtimer_start(&sim.kick, 0, HRTIMER_MODE_REL_HARD);
			return;
		}
}

static void sim_irq_mask(struct irq_data *d)
{
	sim.masked[d->hwirq] = true;
}

static void sim_irq_unmask(struct irq_data *d)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	sim.masked[d->hwirq] = false;
	sim_wake();
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

static struct irq_chip sim_irq_chip = {
	.name = "ponsim",
	.irq_mask = sim_irq_mask,
	.irq_unmask = sim_irq_unmask,
};

static int sim_irq_map(struct irq_domain *d, unsigned int virq,
		       irq_hw_number_t hw)
{
	irq_set_chip_and_handler(virq, &sim_irq_chip, handle_level_irq);
	return 0;
}

static const struct irq_domain_ops sim_irq_ops = {
	.map = sim_irq_map,
	.xlate = irq_domain_xlate_onecell,
};

/* ---- Light ---- */

static bool sim_phy_set_up(void)
{
	u32 ncpo = sim.xtal_25m ? 0x63886595 : 0x3e353f7c;

	return !sim.phy_reset && (PHY(0x0104) & BIT(0)) &&
	       (PHY(0x0124) & BIT(31)) && !(SCU(0x94) & GENMASK(14, 13)) &&
	       !(SCU(0x70) & 0xff) && (sim.np_scu[0x218 / 4] & BIT(0)) &&
	       (!sim.needs_ncpo ||
		(PHY(0x4130) == ncpo && PHY(0x4148) == ncpo));
}

/* A receiver without a signal does not stay in one state. */
static u32 sim_hunt_state(void)
{
	unsigned int t, i;
	u32 state = 2;

	if (!sim.hunt)
		return state;
	t = sim.ms - sim.hunt_from;
	if (sim.hunt[sim.hunt_len - 1].ms)	/* the recording, again and again */
		t %= sim.hunt[sim.hunt_len - 1].ms;
	for (i = 0; i < sim.hunt_len && sim.hunt[i].ms <= t; i++)
		state = sim.hunt[i].state;
	return state;
}

static void sim_update_light(void)
{
	bool can = sim.light == SIM_LIGHT && !sim.stuck && sim_phy_set_up();
	u32 state;

	if (!can) {
		sim.lock_at = 0;
		if (sim.phy_locked) {
			sim.phy_locked = false;
			PHY(0x05f8) |= sim.light == SIM_NOISE ? BIT(6) | BIT(1) :
								BIT(0) | BIT(1);
		}
	} else if (!sim.phy_locked) {
		if (!sim.lock_at)
			sim.lock_at = sim.ms + LOCK_MS;
		if (sim.ms >= sim.lock_at) {
			sim.phy_locked = true;
			PHY(0x05f8) |= BIT(5);
		}
	}
	state = sim.phy_locked ? 6 : sim_hunt_state();
	PHY(0x0130) = sim.sta1_high | FIELD_PREP(GENMASK(20, 18), state);
}

/* The laser follows the grants of the OLT. */
bool ponsim_upstream_locked(void)
{
	return !sim.tx_disable && (sim.en7571 ? laser_on() : sim.fe_tx) &&
	       !sim.phy_reset &&
	       !sim.mac_reset && sim.light != SIM_DARK;
}

static void sim_check_light(void)
{
	u32 state = sim.mac_reset ? 0 : MAC(GPON_ACTIVATION_ST) & 7;

	if (sim.tx_disable || (state >= 3 && state <= 6))
		sim.bad_light_ms = 0;
	else if (++sim.bad_light_ms > sim.rearm_ms)
		sim.bad_light++;
}

static enum hrtimer_restart sim_tick(struct hrtimer *timer)
{
	unsigned int step = 1;
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	/* Nothing goes over the fibre: no need to look so often. */
	if ((sim.light == SIM_DARK || sim.olt.state == OLT_OFF) &&
	    sim.olt.head == sim.olt.tail && !sim.up_used)
		step = 10;
	sim.ms += step;
	sim.olt.t += step - 1;
	sim_update_light();
	sim_check_light();
	if (sim.phy_locked) {
		sim.frames += 8;
		sim.bip += sim.bip_per_ms;
		if (!sim.mac_reset)
			MAC(GPON_DBG_RX_GTC_CNT) += 8;
	}
	if (sim.phy_irq_stuck)
		PHY(0x05f8) |= BIT(1);
	olt_tick_locked();

	if (sim.aes_switch && !sim.mac_reset) {
		sim.aes_switch = false;
		memcpy(&MAC(GPON_AES_ACTIVE_KEY0), &MAC(GPON_AES_SHADOW_KEY0),
		       16);
		MAC(GPON_INT_STATUS) |= INT_AES_KEY_SWITCH_DONE;
	}
	/* One upstream PLOAM in a millisecond */
	if (sim.up_used && !sim.ploamu_stuck) {
		if (ponsim_upstream_locked() && sim.phy_locked)
			olt_hear_locked(sim.up);
		sim.up_used -= 3;
		memmove(sim.up, sim.up + 3, sim.up_used * 4);
	}
	sim_wake();
	raw_spin_unlock_irqrestore(&sim.lock, flags);

	if (!sim.running)
		return HRTIMER_NORESTART;
	hrtimer_forward_now(timer, ms_to_ktime(step));
	return HRTIMER_RESTART;
}

/* ---- MAC ---- */

static void sim_mac_clear(void)
{
	memset(sim.mac, 0, sizeof(sim.mac));
	MAC(GPON_ACTIVATION_ST) = 1;
	MAC(GPON_ONU_ID) = 0xff;
	MAC(GPON_RSP_TIME) = GPON_RSP_TIME_RESET;
	MAC(GPON_DBG_DLY) = DBG_DLY_RESET_DEFAULT;
	MAC(GPON_PLOu_DELM_BIT) = 0x18;
	sim.fifo_used = 0;
	sim.up_used = 0;
	sim.aes_switch = false;
	bitmap_zero(sim.gem_valid, SIM_GEMS);
	bitmap_zero(sim.gem_encrypt, SIM_GEMS);
	memset(sim.tcont, 0, sizeof(sim.tcont));
	memset(sim.mib_start, 0, sizeof(sim.mib_start));
	memset(sim.mib, 0, sizeof(sim.mib));
}

bool ponsim_mac_fifo_push_locked(const struct ploam_msg *msg)
{
	int i;

	if (sim.fifo_used + 3 > SIM_FIFO_WORDS) {
		sim.fifo_drops++;
		MAC(GPON_INT_STATUS) |= INT_FIFO_ERR;
		return false;
	}
	for (i = 0; i < 3; i++)
		sim.fifo[(sim.fifo_head + sim.fifo_used++) % SIM_FIFO_WORDS] =
			msg->value[i];
	MAC(GPON_INT_STATUS) |= INT_PLOAMD_RECV;
	return true;
}

static u64 *sim_mib(u16 gem)
{
	unsigned int slot = sim.mib_start[gem / 16] +
		bitmap_weight(sim.gem_valid, gem) -
		bitmap_weight(sim.gem_valid, rounddown(gem, 16));

	return sim.mib[slot % ARRAY_SIZE(sim.mib)];
}

void ponsim_gasp(void)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	SCU(XPON_SCU_DYING_GASP) |= XPON_SCU_DYING_GASP_STATUS;
	sim_wake();
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

void ponsim_traffic(u16 gem, bool tx, u32 frames, u32 bytes)
{
	unsigned long flags;
	u64 *c;

	raw_spin_lock_irqsave(&sim.lock, flags);
	if (test_bit(gem, sim.gem_valid)) {
		c = sim_mib(gem);
		c[tx ? 2 : 0] += frames;
		c[tx ? 3 : 1] += bytes;
	}
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

static u32 sim_mac_read(u32 reg)
{
	u32 val;

	if (sim.mac_reset) {
		sim.reset_access++;
		return DEAD;
	}
	switch (reg) {
	case GPON_PLOAMd_FIFO_STS:
		return sim.fifo_used;
	case GPON_PLOAMd_RDATA:
		if (!sim.fifo_used)
			return 0;
		val = sim.fifo[sim.fifo_head];
		sim.fifo_head = (sim.fifo_head + 1) % SIM_FIFO_WORDS;
		sim.fifo_used--;
		return val;
	case GPON_PLOAMu_FIFO_STS:
		return SIM_FIFO_WORDS - sim.up_used;
	case GPON_TCONT_ID_0_1 ... GPON_TCONT_ID_14_15: {
		int i = (reg - GPON_TCONT_ID_0_1) / 2;

		return sim.tcont[i] | sim.tcont[i + 1] << 16;
	}
	}
	return MAC(reg);
}

static void sim_mac_write(u32 reg, u32 val)
{
	if (sim.mac_reset) {
		sim.reset_access++;
		return;
	}
	switch (reg) {
	case GPON_INT_STATUS:
		MAC(reg) &= ~val;
		return;
	case GPON_TCONT_ID_0_1 ... GPON_TCONT_ID_14_15: {
		int i = (reg - GPON_TCONT_ID_0_1) / 2;

		sim.tcont[i] = val;
		sim.tcont[i + 1] = val >> 16;
		return;
	}
	case GPON_TCONT_ID_16_31_CFG:
		if (val & TCONT16_CMD_EXEC) {
			sim.tcont[16 + ((val >> TCONT16_IDX_SHIFT) & 0xf)] =
				(val & TCONT16_ALLOC_MASK) |
				(val & TCONT16_VALID ? BIT(15) : 0);
			MAC(GPON_TCONT_ID_16_31_STS) = TCONT16_CMD_DONE;
		}
		return;
	case GPON_GEM_PORT_CFG: {
		u16 gem = val & 0xfff;

		if (sim.gem_stuck) {
			MAC(GPON_GEM_PORT_STS) = 0;
			return;
		}
		if (val & GEM_CMD_WRITE) {
			__assign_bit(gem, sim.gem_valid, val & GEM_VALID);
			__assign_bit(gem, sim.gem_encrypt, val & GEM_ENCRYPT);
		}
		MAC(GPON_GEM_PORT_STS) = GEM_CMD_DONE |
			(test_bit(gem, sim.gem_valid) ? GEM_STS_VALID : 0) |
			(test_bit(gem, sim.gem_encrypt) ? GEM_STS_ENCRYPT : 0);
		return;
	}
	case GPON_PLOAMu_WDATA:
		if (sim.up_used < SIM_FIFO_WORDS)
			sim.up[sim.up_used++] = val;
		return;
	case GPON_AES_CFG:
		MAC(reg) = val;
		sim.aes_switch = val & AES_KEY_SWITCH_CNT_MASK;
		return;
	case GPON_MIB_CTRL_STS: {
		u64 v = sim_mib(val & MIB_GEM_ID_MASK)
			[FIELD_GET(MIB_TYPE_MASK, val) & 3];

		MAC(GPON_MIB_RDATA_L32) = v;
		MAC(GPON_MIB_RDATA_H32) = v >> 32;
		MAC(reg) = val | MIB_CMD_DONE;
		return;
	}
	case GPON_MIB_IDX_CTRL:
		if (val & MIB_IDX_WRITE)
			sim.mib_start[FIELD_GET(MIB_IDX_GROUP_MASK, val)] =
				FIELD_GET(MIB_IDX_START_MASK, val);
		MAC(GPON_MIB_IDX_STS) = MIB_IDX_DONE;
		return;
	case GPON_MBI_MPI_STOP:
		val &= ~(MPI_RX_STOP_DONE | MPI_TX_STOP_DONE);
		if (!sim.mpi_stuck) {
			val |= val & MPI_RX_STOP ? MPI_RX_STOP_DONE : 0;
			val |= val & MPI_TX_STOP ? MPI_TX_STOP_DONE : 0;
		}
		break;
	case GPON_PLOAMd_FIFO_STS:
	case GPON_PLOAMd_RDATA:
	case GPON_PLOAMu_FIFO_STS:
	case GPON_GEM_PORT_STS:
	case GPON_AES_ACTIVE_KEY0 ... GPON_AES_ACTIVE_KEY0 + 12:
		return;
	}
	MAC(reg) = val;
}

u32 ponsim_mac(u32 reg)
{
	unsigned long flags;
	u32 val;

	raw_spin_lock_irqsave(&sim.lock, flags);
	val = sim.mac_reset ? 0 : MAC(reg);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	return val;
}

/* ---- PHY ---- */

static bool sim_phy_stalls(u32 reg)
{
	/* The GW040-NS survives 0x0408 with the receiver locked. */
	if (reg == 0x0408 && sim.ext_works && sim.phy_locked)
		return false;
	return reg == 0x0408 || reg == 0x040c || reg == 0x021c || reg == 0x05e0;
}

static u32 sim_phy_read(u32 reg)
{
	if (sim_phy_stalls(reg)) {
		sim.stalls++;
		return DEAD;
	}
	switch (reg) {
	case 0x0130:
		sim.sta1_reads++;
		sim_update_light();
		break;
	case 0x4800:	/* bit 6: the PMA sees a signal */
		return PHY(reg) | sim.pma_level |
		       (sim.light != SIM_DARK ? BIT(6) : 0);
	case 0x4150:
		return 0xb;
	case 0x4154:
		return BIT(16) | 0x20;
	case 0x415c:
		return PHY(0x4148);
	}
	return PHY(reg);
}

static void sim_phy_write(u32 reg, u32 val)
{
	if (sim_phy_stalls(reg)) {
		sim.stalls++;
		return;
	}
	if (sim.phy_reset)
		return;
	switch (reg) {
	case 0x0130:
	case 0x05f8:
	case 0x4800:
		return;
	case 0x05f4:
		PHY(0x05f8) &= ~val;
		return;
	case 0x4808:
		PHY(0x4800) &= ~val;
		return;
	case 0x0108:
		if (val & BIT(31)) {	/* the receiver starts over */
			sim.phy_locked = false;
			sim.lock_at = 0;
			sim.stuck = false;
			sim.pll_resets++;
		}
		break;
	case 0x0234:
		if (val & BIT(2))
			PHY(0x024c) = sim.bip;
		if (val & BIT(3))
			sim.bip = 0;
		if (val & BIT(4)) {
			PHY(0x0250) = sim.frames;
			PHY(0x0254) = sim.frames >> 32;
		}
		if (val & BIT(5))
			sim.frames = 0;
		break;
	}
	PHY(reg) = val;
}

/* ---- Bus ---- */

enum { WIN_NP_SCU, WIN_PHY, WIN_SCU, WIN_MAC };

static void sim_set_reset(unsigned int id, bool on)
{
	if (id == 0) {
		if (!on && sim.phy_reset)
			sim.phy_resets++;
		if (on && !sim.phy_reset) {
			memset(sim.phy, 0, sizeof(sim.phy));
			PHY(0x4200) = SERDES_CTRL0_RESET;
			sim.phy_locked = false;
			sim.lock_at = 0;
		}
		sim.phy_reset = on;
	} else {
		if (!on && sim.mac_reset)
			sim.mac_resets++;
		if (on && !sim.mac_reset)
			sim_mac_clear();
		sim.mac_reset = on;
	}
}

static u32 sim_read(int win, u32 reg)
{
	switch (win) {
	case WIN_NP_SCU:
		return reg == 0x254 ? (sim.xtal_25m ? BIT(19) : 0) :
				      sim.np_scu[reg / 4];
	case WIN_PHY:
		return sim_phy_read(reg);
	case WIN_MAC:
		if (reg < GPON_REG_OFFSET || reg >= XGSGPON_REG_OFFSET)
			return 0;
		return sim_mac_read(reg - GPON_REG_OFFSET);
	}
	switch (reg) {
	case 0x830:
		return SCU(reg) | (sim.phy_reset ? BIT(0) : 0);
	case 0x834:
		return SCU(reg) | (sim.mac_reset ? BIT(31) : 0);
	case 0x860:
		return DEAD;
	}
	return SCU(reg);
}

static void sim_write(int win, u32 reg, u32 val)
{
	switch (win) {
	case WIN_NP_SCU:
		sim.np_scu[reg / 4] = val;
		return;
	case WIN_PHY:
		sim_phy_write(reg, val);
		return;
	case WIN_MAC:
		if (reg >= GPON_REG_OFFSET && reg < XGSGPON_REG_OFFSET)
			sim_mac_write(reg - GPON_REG_OFFSET, val);
		return;
	}
	switch (reg) {
	case XPON_SCU_DYING_GASP:	/* the status bit is cleared by a 1 */
		val = (val & ~XPON_SCU_DYING_GASP_STATUS) |
		      (SCU(reg) & ~val & XPON_SCU_DYING_GASP_STATUS);
		break;
	case 0x830:
		sim_set_reset(0, val & BIT(0));
		val &= ~BIT(0);
		break;
	case 0x834:
		sim_set_reset(1, val & BIT(31));
		val &= ~BIT(31);
		break;
	}
	SCU(reg) = val;
}

/*
 * Another CPU takes the interrupt while this one is in the middle of a message:
 * let one arrive right after the first word was read.
 */
static void sim_race(int win, u32 reg)
{
	static const struct ploam_msg msg = {
		{ 0xff180000, 0x11111111, 0x22222222 }	/* Sleep_Allow */
	};
	unsigned long flags;

	if (!sim.irq_race || win != WIN_MAC || irqs_disabled() ||
	    in_interrupt() || reg != GPON_REG_OFFSET + GPON_PLOAMd_RDATA)
		return;
	sim.irq_race--;

	raw_spin_lock_irqsave(&sim.lock, flags);
	ponsim_mac_fifo_push_locked(&msg);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	local_irq_save(flags);
	irq_enter();
	sim.irq_count[SIM_IRQ_MAC]++;
	generic_handle_domain_irq(sim.domain, SIM_IRQ_MAC);
	irq_exit();
	local_irq_restore(flags);
}

static unsigned long sim_io_read(void *priv, unsigned int offset, int size)
{
	int win = (long)priv;
	unsigned long flags;
	u32 val;

	if (WARN_ONCE(size != 4 || offset & 3, "ponsim: odd read %#x\n", offset))
		return DEAD;
	raw_spin_lock_irqsave(&sim.lock, flags);
	val = sim_read(win, offset);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	sim_race(win, offset);
	return val;
}

static void sim_io_write(void *priv, unsigned int offset, int size,
			 unsigned long val)
{
	int win = (long)priv;
	unsigned long flags;

	if (WARN_ONCE(size != 4 || offset & 3, "ponsim: odd write %#x\n",
		      offset))
		return;
	raw_spin_lock_irqsave(&sim.lock, flags);
	sim_write(win, offset, val);
	sim_wake();
	raw_spin_unlock_irqrestore(&sim.lock, flags);
}

static const struct logic_iomem_ops sim_io_ops = {
	.read = sim_io_read,
	.write = sim_io_write,
};

#define SIM_WINDOW(_name, _win)						\
static long sim_map_##_name(unsigned long offset, size_t size,		\
			    const struct logic_iomem_ops **ops,		\
			    void **priv)				\
{									\
	*ops = &sim_io_ops;						\
	*priv = (void *)(long)(_win);					\
	return offset;							\
}									\
static const struct logic_iomem_region_ops sim_region_##_name = {	\
	.map = sim_map_##_name,						\
}

SIM_WINDOW(np_scu, WIN_NP_SCU);
SIM_WINDOW(phy, WIN_PHY);
SIM_WINDOW(scu, WIN_SCU);
SIM_WINDOW(mac, WIN_MAC);

static struct resource sim_res[] = {
	DEFINE_RES_MEM_NAMED(0x9fa20000, 0x1000, "ponsim np-scu"),
	DEFINE_RES_MEM_NAMED(0x9faf0000, 0x5000, "ponsim phy"),
	DEFINE_RES_MEM_NAMED(0x9fb00000, 0x1000, "ponsim scu"),
	DEFINE_RES_MEM_NAMED(0x9fb60000, 0x10000, "ponsim mac"),
};

static int __init sim_bus_init(void)
{
	raw_spin_lock_init(&sim.lock);
	return logic_iomem_add_region(&sim_res[0], &sim_region_np_scu) ?:
	       logic_iomem_add_region(&sim_res[1], &sim_region_phy) ?:
	       logic_iomem_add_region(&sim_res[2], &sim_region_scu) ?:
	       logic_iomem_add_region(&sim_res[3], &sim_region_mac);
}
postcore_initcall(sim_bus_init);

/* ---- GPIO, reset, serial number ---- */

static int sim_gpio_set(struct gpio_chip *gc, unsigned int offset, int value)
{
	if (offset != 16)
		return 0;
	if (sim.tx_disable != !!value)
		sim.tx_changes++;
	sim.tx_disable = value;
	return 0;
}

static int sim_gpio_out(struct gpio_chip *gc, unsigned int offset, int value)
{
	return sim_gpio_set(gc, offset, value);
}

static int sim_gpio_get(struct gpio_chip *gc, unsigned int offset)
{
	return offset == 16 && sim.tx_disable;
}

static struct gpio_chip sim_gpio = {
	.label = "ponsim",
	.owner = THIS_MODULE,
	.base = -1,
	.ngpio = 32,
	.set = sim_gpio_set,
	.get = sim_gpio_get,
	.direction_output = sim_gpio_out,
};

static int sim_reset_op(unsigned long id, bool on)
{
	unsigned long flags;

	raw_spin_lock_irqsave(&sim.lock, flags);
	sim_set_reset(id, on);
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	return 0;
}

static int sim_assert(struct reset_controller_dev *rc, unsigned long id)
{
	return sim_reset_op(id, true);
}

static int sim_deassert(struct reset_controller_dev *rc, unsigned long id)
{
	return sim_reset_op(id, false);
}

static int sim_pulse(struct reset_controller_dev *rc, unsigned long id)
{
	sim_reset_op(id, true);
	return sim_reset_op(id, false);
}

static const struct reset_control_ops sim_reset_ops = {
	.assert = sim_assert,
	.deassert = sim_deassert,
	.reset = sim_pulse,
};

static struct reset_controller_dev sim_reset = {
	.ops = &sim_reset_ops,
	.owner = THIS_MODULE,
	.nr_resets = 2,
};

static int sim_nvmem_read(void *priv, unsigned int offset, void *val, size_t n)
{
	const u8 *cal = (const u8 *)laser.cal;
	u8 *p = val;

	for (; n--; offset++)
		*p++ = offset < 8 ? sim.serial[offset] :
		       offset >= 0x200 && offset < 0x390 ?
		       cal[offset - 0x200] : 0xff;
	return 0;
}

/* ---- Optics ---- */

static int sim_fe_set_mode(struct optical_frontend *fe,
			   const struct optical_frontend_mode *mode)
{
	return mode->protocol == OPTICAL_FRONTEND_PROTO_GPON ? 0 : -EINVAL;
}

static int sim_fe_tx_enable(struct optical_frontend *fe, bool enable)
{
	might_sleep();
	sim.fe_tx = enable && !sim.fe_fault;
	return enable && sim.fe_fault ? -EIO : 0;
}

static int sim_fe_rearm(struct optical_frontend *fe)
{
	might_sleep();
	sim.fe_rearms++;
	return 0;
}

static int sim_fe_state(struct optical_frontend *fe,
			struct optical_frontend_state *st)
{
	might_sleep();
	if (sim.fe_unreadable)
		return -EIO;
	st->valid = OPTICAL_FRONTEND_STATE_F_PRESENT |
		    OPTICAL_FRONTEND_STATE_F_READY |
		    OPTICAL_FRONTEND_STATE_F_TX_FAULT |
		    OPTICAL_FRONTEND_STATE_F_TX_ENABLED |
		    OPTICAL_FRONTEND_STATE_F_CALIBRATED;
	st->present = true;
	st->ready = sim.fe_ready;
	st->tx_fault = sim.fe_fault;
	st->tx_enabled = sim.fe_tx;
	st->calibrated = sim.fe_calibrated;
	return 0;
}

static int sim_fe_telemetry(struct optical_frontend *fe,
			    struct optical_frontend_telemetry *t)
{
	might_sleep();
	if (sim.fe_unreadable)
		return -EIO;
	t->valid = OPTICAL_FRONTEND_TELEMETRY_F_RX_POWER |
		   OPTICAL_FRONTEND_TELEMETRY_F_TX_POWER;
	t->rx_power_nw = sim.light == SIM_DARK ? 0 : 4000;	/* -24 dBm */
	t->tx_power_nw = 1600000;				/* +2 dBm */
	return 0;
}

static void sim_fe_in_service(struct optical_frontend *fe, bool on)
{
	sim.fe_service = on;
}

static const struct optical_frontend_ops sim_fe_ops = {
	.set_mode = sim_fe_set_mode,
	.tx_enable = sim_fe_tx_enable,
	.tx_rearm = sim_fe_rearm,
	.get_state = sim_fe_state,
	.get_telemetry = sim_fe_telemetry,
	.set_in_service = sim_fe_in_service,
};

static const struct optical_frontend_desc sim_fe_desc = {
	.name = "ponsim",
	.type = "simulated",
	.vendor_name = "ponsim",
	.part_number = "none",
	.capabilities = OPTICAL_FRONTEND_CAP_TX_POWER |
			OPTICAL_FRONTEND_CAP_RX_POWER |
			OPTICAL_FRONTEND_CAP_TX_REARM |
			OPTICAL_FRONTEND_CAP_TX_DISABLE |
			OPTICAL_FRONTEND_CAP_TX_FAULT |
			OPTICAL_FRONTEND_CAP_BURST_TX,
	.protocols = OPTICAL_FRONTEND_PROTO_GPON,
};

static int sim_optics_probe(struct platform_device *pdev)
{
	return PTR_ERR_OR_ZERO(devm_optical_frontend_register(&pdev->dev,
							      &sim_fe_desc,
							      &sim_fe_ops,
							      &sim));
}

static const struct of_device_id sim_optics_match[] = {
	{ .compatible = "ponsim,optics" },
	{}
};

static struct platform_driver sim_optics_driver = {
	.probe = sim_optics_probe,
	.driver = {
		.name = "ponsim-optics",
		.of_match_table = sim_optics_match,
	},
};
builtin_platform_driver(sim_optics_driver);

/* ---- The whole ---- */

/* A board that was just switched on, with everything in order. */
void ponsim_reset(void)
{
	unsigned long flags;

	ponsim_run(false);
	raw_spin_lock_irqsave(&sim.lock, flags);
	memset(sim.scu, 0, sizeof(sim.scu));
	memset(sim.np_scu, 0, sizeof(sim.np_scu));
	memset(sim.phy, 0, sizeof(sim.phy));
	SCU(0x94) = 2 << 13;		/* the PON lanes are SGMII */
	SCU(0x830) = BIT(7) | BIT(8);
	SCU(0x92c) = BIT(2);
	sim_mac_clear();
	sim.phy_reset = false;
	sim.mac_reset = true;
	sim.phy_locked = false;
	sim.lock_at = 0;
	sim.light = SIM_LIGHT;
	sim.xtal_25m = false;
	sim.needs_ncpo = false;
	PHY(0x4200) = SERDES_CTRL0_RESET;
	sim.hunt = NULL;
	sim.stuck = false;
	sim.sta1_high = BIT(24);
	sim.pma_level = 0;
	sim.sta1_reads = sim.pll_resets = 0;
	sim.rearm_ms = 5;
	sim.ext_works = false;
	memcpy(sim.serial, "SIMU\x12\x34\x56\x78", 8);
	sim.mpi_stuck = sim.gem_stuck = sim.ploamu_stuck = false;
	sim.irq_dead = sim.phy_irq_stuck = false;
	sim.irq_race = 0;
	sim.drop_ploam = sim.ploam_sent = sim.bip_per_ms = 0;
	sim.bip = sim.frames = 0;
	sim.bad_light = sim.bad_light_ms = 0;
	sim.fifo_drops = sim.stalls = sim.reset_access = 0;
	sim.phy_resets = sim.mac_resets = sim.tx_changes = 0;
	memset(sim.irq_count, 0, sizeof(sim.irq_count));
	sim.fe_ready = sim.fe_calibrated = true;
	sim.fe_fault = sim.fe_unreadable = sim.fe_tx = sim.fe_service = false;
	sim.fe_rearms = 0;
	memset(&sim.olt, 0, sizeof(sim.olt));
	sim.olt.state = OLT_DISCOVER;
	sim.olt.onu_id = 5;
	sim.olt.eqd = 123456 * 8 + 3;
	raw_spin_unlock_irqrestore(&sim.lock, flags);
	ponsim_eth_reset();
}

void ponsim_run(bool on)
{
	if (on && !sim.running) {
		sim.running = true;
		hrtimer_start(&sim.tick, ms_to_ktime(1), HRTIMER_MODE_REL_HARD);
	} else if (!on) {
		sim.running = false;
		hrtimer_cancel(&sim.tick);
		hrtimer_cancel(&sim.kick);
	}
}

struct device *ponsim_dev(const char *compatible)
{
	struct device_node *np;
	struct platform_device *pdev;

	np = of_find_compatible_node(NULL, NULL, compatible);
	pdev = np ? of_find_device_by_node(np) : NULL;
	of_node_put(np);
	return pdev ? &pdev->dev : NULL;
}

static int sim_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct nvmem_config nvmem = {
		.dev = dev,
		.name = "ponsim",
		.id = NVMEM_DEVID_NONE,
		.owner = THIS_MODULE,
		.read_only = true,
		.stride = 1,
		.word_size = 1,
		.size = 0x400,
		.reg_read = sim_nvmem_read,
	};
	int ret;

	hrtimer_setup(&sim.tick, sim_tick, CLOCK_MONOTONIC,
		      HRTIMER_MODE_REL_HARD);
	hrtimer_setup(&sim.kick, sim_kick, CLOCK_MONOTONIC,
		      HRTIMER_MODE_REL_HARD);
	ret = ponsim_eth_init();
	if (ret)
		return ret;
	sim.domain = irq_domain_create_linear(dev_fwnode(dev), SIM_IRQS,
					      &sim_irq_ops, NULL);
	if (!sim.domain)
		return -ENOMEM;
	ponsim_reset();

	sim_gpio.parent = dev;
	ret = devm_gpiochip_add_data(dev, &sim_gpio, NULL);
	if (ret)
		return ret;
	sim_reset.of_node = dev->of_node;
	ret = devm_reset_controller_register(dev, &sim_reset);
	if (ret)
		return ret;
	return PTR_ERR_OR_ZERO(devm_nvmem_register(dev, &nvmem));
}

static const struct of_device_id sim_match[] = {
	{ .compatible = "ponsim,hw" },
	{}
};

static struct platform_driver sim_driver = {
	.probe = sim_probe,
	.driver = {
		.name = "ponsim",
		.of_match_table = sim_match,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(sim_driver);
