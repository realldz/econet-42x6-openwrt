# xPON driver sources

`drivers/`, `include/` and `net/` come unchanged from
[Sirherobrine23/airoha_kernel](https://github.com/Sirherobrine23/airoha_kernel),
branch `airoha_en7523_all`, commit `be17661b`. GPL-2.0; authors and SPDX lines are in the files.

Do not edit these files. Changes go into `../patches-6.18/`:

| Patches | What |
|---|---|
| `930-53`..`930-60` | Kconfig and Makefile hooks |
| `950-*`, `963` | EN7523 bring-up and fixes, shared with the GW040-NS port |
| `970-*` | what the vGP-42X6V1 needs on top |

`scripts/apply-overlay.sh --with-pon` copies this directory to `target/linux/airoha/files/`.
