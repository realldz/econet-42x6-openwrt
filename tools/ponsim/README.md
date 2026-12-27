# ponsim

Runs the GPON drivers of this repository without a board: User-Mode Linux, the
drivers as they are, registers kept in memory, and a small OLT at the other end
of a fibre that can be pulled.

| File | What it stands for |
|---|---|
| `hw.c` | xPON MAC, PHY, SCU, resets, `TX_DISABLE`, factory data, and their faults |
| `olt.c` | OLT: discovery, ranging, OMCI channel, passwords, keys, loss of signal |
| `eth.c` | the hooks of the Ethernet driver |
| `laser.c` | EN7571 on an I2C bus that can fail |
| `xpon_test.c` | life of the ONU: activation, fibre pulls, emergency stop, dying gasp, stuck hardware, chaos |
| `laser_test.c` | the EN7571 driver alone and under the GPON drivers |

The OMCI agent has its own tests in the kernel tree (`net/xpon/omci/omci_test.c`);
`run.sh` runs all three.

```
tools/ponsim/run.sh KERNEL_SOURCE OUTPUT_DIR [suite.test ...]
```

`KERNEL_SOURCE` is a kernel that has the patches of `openwrt/pon` applied; the
script adds the simulation to it. It needs `dtc` and the usual tools to build a
kernel. Time in the simulation is virtual, so hours of an ONU take seconds, and
lockdep, KASAN and UBSAN watch the drivers.

## What it does not show

The register behaviour comes from the drivers and from what is known about the
chip. Lock times, FIFO depths, the pace of the OLT and the light for a given
current are made up. A pass means that the drivers handle these events in the
right order and without a race. It says nothing about the optical side, timing
on the line or a real OLT; `docs/pon-port.md` lists what still has to be checked
on a board.
