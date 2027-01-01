// SPDX-License-Identifier: GPL-2.0-only
/* The PHY driver as it is, with a way to its static variables */
#include "../../phy/airoha/phy-airoha-xpon.c"
#include "ponsim.h"

int *const ponsim_param_ncpo = &en7523_pma_ncpo;
uint *const ponsim_param_rogue_ns = &en7523_rogue_ns;
bool *const ponsim_param_ext = &en7523_allow_ext_preamble;

void ponsim_last_off(struct platform_device *pdev, bool panic)
{
	struct airoha_xpon_phy *priv = platform_get_drvdata(pdev);
	struct notifier_block *nb = panic ? &priv->panic_nb : &priv->restart_nb;

	nb->notifier_call(nb, 0, NULL);
}

const struct device_attribute *const ponsim_attr_rx_link = &dev_attr_rx_link;
