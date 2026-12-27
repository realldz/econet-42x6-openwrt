// SPDX-License-Identifier: GPL-2.0-only
/* The PHY driver as it is, with a way to its static variables */
#include "../../phy/airoha/phy-airoha-xpon.c"
#include "ponsim.h"

int *const ponsim_param_ncpo = &en7523_pma_ncpo;
uint *const ponsim_param_rogue_ns = &en7523_rogue_ns;
