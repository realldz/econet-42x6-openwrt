// SPDX-License-Identifier: GPL-2.0-only
/* The part of the Ethernet driver that the xPON driver calls */

#include <linux/etherdevice.h>
#include <linux/rtnetlink.h>

#include "airoha_xpon.h"
#include "ponsim.h"

static const struct net_device_ops sim_netdev_ops = {};

int ponsim_eth_init(void)
{
	skb_queue_head_init(&sim.tx);
	sim.netdev = alloc_etherdev(0);
	if (!sim.netdev)
		return -ENOMEM;
	strscpy(sim.netdev->name, "wan%d");
	sim.netdev->netdev_ops = &sim_netdev_ops;
	eth_hw_addr_random(sim.netdev);
	return register_netdev(sim.netdev);
}

void ponsim_eth_reset(void)
{
	skb_queue_purge(&sim.tx);
	memset(sim.services, 0, sizeof(sim.services));
	memset(&sim.link, 0, sizeof(sim.link));
	sim.channels = 0;
	sim.tx_dropped = 0;
	sim.filter = false;
	memset(sim.weights, 0, sizeof(sim.weights));
}

/* A good OMCI message from the OLT; false: it cannot reach the driver. */
bool ponsim_omci(const void *pdu, size_t len)
{
	struct sk_buff *skb;

	if (!sim.oam || !sim.control || !sim.datapath || !sim.phy_locked ||
	    ponsim_mac(GPON_OMCI_ID) != (OMCI_PORT_VLD | SIM_OMCC) ||
	    !test_bit(SIM_OMCC, sim.gem_valid))
		return false;
	skb = alloc_skb(len, GFP_KERNEL);
	if (!skb)
		return false;
	skb_put_data(skb, pdu, len);
	local_bh_disable();
	if (!sim.oam->rx(sim.oam->priv, skb, 0, SIM_OMCC,
			 AIROHA_XPON_OAM_RX_F_MIC_VALID))
		kfree_skb(skb);
	local_bh_enable();
	return true;
}

struct net_device *airoha_eth_get_xpon_netdev(void)
{
	dev_hold(sim.netdev);
	return sim.netdev;
}

int airoha_eth_register_xpon(struct net_device *netdev,
			     enum airoha_xpon_mode mode,
			     const struct airoha_xpon_link_ops *ops, void *priv)
{
	if (sim.link_ops)
		return -EBUSY;
	sim.link_ops = ops;
	sim.link_priv = priv;
	return ops->start(priv);
}

void airoha_eth_unregister_xpon(struct net_device *netdev,
				const struct airoha_xpon_link_ops *ops,
				void *priv)
{
	ops->stop(priv);
	sim.link_ops = NULL;
	sim.link_priv = NULL;
}

void airoha_eth_xpon_update_link(struct net_device *netdev,
				 const struct airoha_xpon_link_state *state)
{
	sim.link = *state;
}

int airoha_eth_xpon_control_start(struct net_device *netdev)
{
	rtnl_lock();
	sim.control = true;
	rtnl_unlock();
	return 0;
}

void airoha_eth_xpon_control_stop(struct net_device *netdev)
{
	rtnl_lock();
	sim.control = false;
	rtnl_unlock();
}

void airoha_eth_xpon_dump_oam_rx_state(struct net_device *netdev)
{
}

int airoha_eth_register_xpon_oam(struct net_device *netdev,
				 struct airoha_xpon_oam_handler *handler)
{
	sim.oam = handler;
	return 0;
}

void airoha_eth_unregister_xpon_oam(struct net_device *netdev,
				    struct airoha_xpon_oam_handler *handler)
{
	sim.oam = NULL;
	synchronize_net();
}

int airoha_eth_xmit_xpon_oam(struct net_device *netdev, struct sk_buff *skb,
			     u8 channel, u16 gem_port_id)
{
	if (!sim.control || !sim.datapath || gem_port_id != SIM_OMCC) {
		sim.tx_dropped++;
		kfree_skb(skb);
		return 0;
	}
	skb_queue_tail(&sim.tx, skb);
	return 0;
}

int airoha_eth_xpon_add_service(struct net_device *netdev,
				const struct airoha_xpon_service_cfg *cfg)
{
	int i, slot = -1;

	for (i = 0; i < ARRAY_SIZE(sim.services); i++) {
		if (sim.services[i].valid &&
		    sim.services[i].cookie == cfg->cookie)
			slot = i;
		else if (slot < 0 && !sim.services[i].valid)
			slot = i;
	}
	if (slot < 0)
		return -ENOSPC;
	sim.services[slot] = *cfg;
	sim.services[slot].valid = true;
	return 0;
}

bool airoha_eth_xpon_del_service(struct net_device *netdev, u32 cookie,
				 u16 *gem_port_id)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(sim.services); i++) {
		if (!sim.services[i].valid || sim.services[i].cookie != cookie)
			continue;
		if (gem_port_id)
			*gem_port_id = sim.services[i].gem_port_id;
		sim.services[i].valid = false;
		return true;
	}
	return false;
}

bool airoha_eth_xpon_has_gem_service(struct net_device *netdev, u16 gem)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(sim.services); i++)
		if (sim.services[i].valid && sim.services[i].gem_port_id == gem)
			return true;
	return false;
}

void airoha_eth_xpon_flush_services(struct net_device *netdev)
{
	memset(sim.services, 0, sizeof(sim.services));
}

void airoha_eth_xpon_set_filter(struct net_device *netdev, bool all)
{
	sim.filter = all;
}

int airoha_eth_xpon_set_schedule(struct net_device *netdev,
				 unsigned int channel, const u8 *weights)
{
	if (channel >= ARRAY_SIZE(sim.weights))
		return -EINVAL;
	if (weights)
		memcpy(sim.weights[channel], weights, 8);
	else
		memset(sim.weights[channel], 0, 8);
	return 0;
}

int airoha_eth_set_xpon_mode(struct net_device *netdev,
			     enum airoha_xpon_mode mode)
{
	sim.channels = 0;
	return 0;
}

int airoha_eth_set_xpon_datapath(struct net_device *netdev,
				 enum airoha_xpon_mode mode, bool enable)
{
	sim.datapath = enable;
	return 0;
}

int airoha_eth_set_xpon_tcont_channel(struct net_device *netdev,
				      unsigned int channel, bool enable)
{
	__assign_bit(channel, &sim.channels, enable);
	return 0;
}

void airoha_eth_xpon_retire_all(struct net_device *netdev)
{
	might_sleep();
}

int airoha_eth_xpon_retire_channel(struct net_device *netdev,
				   unsigned int channel)
{
	might_sleep();
	return 0;
}
