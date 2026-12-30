/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Simulated EN7523 xPON hardware with an OLT at the other end of the fibre
 *
 * This is a model for driver tests. What it does beyond the register facts the
 * drivers rely on (lock times, FIFO depths, pace of the OLT) is made up, and a
 * test that passes here says nothing about the silicon.
 */
#ifndef PONSIM_H
#define PONSIM_H

#include <linux/hrtimer.h>
#include <linux/skbuff.h>
#include <linux/spinlock.h>
#include <linux/types.h>
#include <linux/wait.h>

#include "airoha_eth.h"
#include "airoha_ploam.h"

struct kunit;
struct device;
struct device_attribute;

#define SIM_IRQS		3
#define SIM_IRQ_PHY		0
#define SIM_IRQ_MAC		1
#define SIM_IRQ_GASP		2

#define SIM_FIFO_WORDS		48
#define SIM_GEMS		4096
#define SIM_OMCC		2	/* GEM port of the OMCI channel */
#define SIM_ALLOC		1025	/* Alloc-ID for data */

enum sim_light {
	SIM_DARK,
	SIM_LIGHT,
	SIM_NOISE,	/* light without GPON frames */
};

enum olt_state {
	OLT_OFF,
	OLT_DISCOVER,
	OLT_RANGE,
	OLT_OPER,
	OLT_POPUP,
};

enum olt_popup {
	OLT_DEACTIVATES,	/* no Popup: Deactivate_ONU-ID */
	OLT_POPUP_ALL,		/* broadcast, ranges again */
	OLT_POPUP_ONE,		/* directed, straight back to O5 */
};

/* From this time on PHYSTA1[20:18] holds this value. */
struct sim_hunt {
	unsigned int ms;
	u8 state;
};

struct olt {
	enum olt_state state;
	enum olt_popup popup;
	u8 onu_id;
	u8 sn[8];
	u32 eqd;
	bool eqd_moved;		/* the check of the delay is off */
	unsigned int key_period;	/* ms, 0: no key exchange */

	unsigned int t;		/* ms in this state */
	unsigned int lost;	/* ms without upstream */
	unsigned int answers;
	bool omcc_acked;
	bool alloc_acked;

	struct ploam_msg q[256];
	u8 head, tail;

	u8 key[16];
	u8 key_parts;
	bool key_wait;

	/* what happened */
	unsigned int sn_seen;
	unsigned int sn_missed;
	bool needs_ext;		/* does not hear a burst without extension */
	unsigned int activations;
	unsigned int deactivations;
	unsigned int losses;
	unsigned int acks[256];
	u8 ack[9];		/* the message the last one confirms */
	unsigned int passwords;
	unsigned int gasps;
	unsigned int reis;
	unsigned int keys;
	unsigned int keys_bad;
	unsigned int foreign;	/* PLOAMu with another ONU-ID */
	u32 rei_errors;
	u8 password[10];
};

struct ponsim {
	raw_spinlock_t lock;
	struct hrtimer tick;
	struct hrtimer kick;
	bool running;
	u64 ms;

	/* the board */
	enum sim_light light;
	bool xtal_25m;
	bool needs_ncpo;	/* no lock without the oscillator values */
	const struct sim_hunt *hunt;	/* receiver without a signal */
	unsigned int hunt_len;
	u64 hunt_from;
	bool stuck;		/* no lock before the receiver restarts */
	u32 sta1_high;		/* bits 25:24 of PHYSTA1, meaning unknown */
	u32 pma_level;		/* PMA interrupt bits that stay set */
	unsigned int sta1_reads;
	unsigned int pll_resets;
	u8 serial[8];

	/* faults */
	bool mpi_stuck;
	bool gem_stuck;
	bool ploamu_stuck;
	bool irq_dead;		/* no interrupt gets through */
	unsigned int irq_race;	/* interrupts in the middle of a FIFO read */
	bool phy_irq_stuck;
	u32 drop_ploam;		/* loses every n-th downstream message */
	u32 ploam_sent;
	u32 bip_per_ms;

	u32 scu[0x1000 / 4];
	u32 np_scu[0x400 / 4];
	u32 phy[0x5000 / 4];
	u32 mac[0x1000 / 4];

	bool phy_reset, mac_reset;
	bool phy_locked;
	u64 lock_at;
	bool tx_disable;	/* the GPIO */
	unsigned int bad_light;
	unsigned int rearm_ms;		/* TX_DISABLE may be released so long
					 * before O3, no bursts come yet */
	unsigned int bad_light_ms;	/* light allowed outside O3..O6 */

	u32 fifo[SIM_FIFO_WORDS];
	unsigned int fifo_head, fifo_used, fifo_drops;
	u32 up[SIM_FIFO_WORDS];
	unsigned int up_used;
	bool aes_switch;

	DECLARE_BITMAP(gem_valid, SIM_GEMS);
	DECLARE_BITMAP(gem_encrypt, SIM_GEMS);
	u16 tcont[32];		/* BIT(15): valid */
	u16 mib_start[256];
	u64 mib[512][4];

	u64 bip, bip_latched;
	u64 frames;

	unsigned int stalls;	/* registers that hang the real bus */
	unsigned int reset_access;	/* MAC access while in reset */
	unsigned int phy_resets, mac_resets;
	unsigned int tx_changes;

	/* interrupts */
	struct irq_domain *domain;
	bool masked[SIM_IRQS];
	unsigned int irq_count[SIM_IRQS];

	/* optics */
	bool en7571;		/* the EN7571 driver instead of fe_* */
	bool fe_ready, fe_calibrated, fe_fault, fe_unreadable, fe_tx;
	unsigned int fe_rearms;
	bool fe_service;
	bool ext_works;		/* 0x0408 answers while the PHY is locked */

	/* Ethernet side */
	struct net_device *netdev;
	const struct airoha_xpon_link_ops *link_ops;
	void *link_priv;
	struct airoha_xpon_oam_handler *oam;
	struct airoha_xpon_link_state link;
	bool control, datapath;
	struct airoha_xpon_service_cfg services[64];
	unsigned long channels;
	struct sk_buff_head tx;
	unsigned int tx_dropped;
	bool filter;
	u8 weights[32][8];

	struct olt olt;
};

extern struct ponsim sim;

/* hw.c */
void ponsim_reset(void);
void ponsim_run(bool on);
void ponsim_gasp(void);
void ponsim_traffic(u16 gem, bool tx, u32 frames, u32 bytes);
u32 ponsim_mac(u32 reg);
bool ponsim_mac_fifo_push_locked(const struct ploam_msg *msg);
bool ponsim_upstream_locked(void);
struct device *ponsim_dev(const char *compatible);

/* olt.c */
void olt_tick_locked(void);
void olt_hear_locked(const u32 words[3]);
void olt_say_locked(u8 onu_id, u8 type, const u8 *c, size_t len, int times);
void olt_say(u8 onu_id, u8 type, const u8 *c, size_t len, int times);
void olt_disable_sn(u8 mode, bool own);
void olt_start(void);

/* eth.c */
int ponsim_eth_init(void);
void ponsim_eth_reset(void);
bool ponsim_omci(const void *pdu, size_t len);

/* wrap_*.c: what the drivers keep to themselves */
extern const struct device_attribute *const ponsim_attr_emergency;
extern const struct device_attribute *const ponsim_attr_bip;
extern const struct device_attribute *const ponsim_attr_drops;
extern const struct device_attribute *const ponsim_attr_ploam_rx;
extern const struct device_attribute *const ponsim_attr_discovery;
extern const struct device_attribute *const ponsim_attr_rx_link;
void ponsim_last_off(struct platform_device *pdev, bool panic);
extern bool *const ponsim_param_emergency, *const ponsim_param_listen;
extern bool *const ponsim_param_vendor_overhead;
extern bool *const ponsim_param_uncalibrated;
extern int *const ponsim_param_ncpo;
extern uint *const ponsim_param_rogue_ns;
extern bool *const ponsim_param_ext;

#endif
