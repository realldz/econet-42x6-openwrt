// SPDX-License-Identifier: GPL-2.0-only
/* The MAC driver as it is, with a way to its static variables */
#include "../ethernet/airoha/airoha_xpon.c"
#include "ponsim.h"

const struct device_attribute *const ponsim_attr_emergency =
	&dev_attr_gpon_emergency_stop;
const struct device_attribute *const ponsim_attr_ploam_rx =
	&dev_attr_gpon_ploam_rx;
const struct device_attribute *const ponsim_attr_discovery =
	&dev_attr_gpon_discovery;
const struct device_attribute *const ponsim_attr_bip = &dev_attr_gpon_bip;
const struct device_attribute *const ponsim_attr_drops =
	&dev_attr_gpon_omci_drops;
bool *const ponsim_param_emergency = &gpon_emergency_stop;
bool *const ponsim_param_listen = &gpon_listen_only;
bool *const ponsim_param_vendor_overhead = &gpon_vendor_overhead;
bool *const ponsim_param_uncalibrated = &xpon_allow_uncalibrated;
