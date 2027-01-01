# SPDX-License-Identifier: GPL-2.0-only
ccflags-y += -I$(srctree)/drivers/net/ethernet/airoha
ccflags-y += -I$(srctree)/drivers/net/optical/airoha
obj-$(CONFIG_PONSIM) += hw.o olt.o eth.o wrap_xpon.o wrap_phy.o xpon_test.o
obj-$(CONFIG_PONSIM) += laser.o laser_test.o
obj-$(CONFIG_PONSIM) += ../ethernet/airoha/airoha_ploam.o
obj-$(CONFIG_PONSIM) += ../ethernet/airoha/airoha_gpon_omci.o
