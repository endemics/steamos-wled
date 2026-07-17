# SPDX-License-Identifier: GPL-2.0+
#
# Standard out-of-tree kbuild Makefile.
#
# On a real SteamOS box, KDIR needs to point at headers matching the
# *exact* running kernel (Valve's neptune branch, not a generic Arch
# kernel package - there is no stock kernel-headers package for
# neptune, you build against a checked-out/matching tree). See the
# top-level README for how the SteamOS-Utils project handles this via
# DKMS, which is the same problem this module has.
#
# Copyright (C) 2026 Gildas Le Nadan

obj-m += steamos_wled.o

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD  := $(shell pwd)

all:
	$(MAKE) -C $(KDIR) M=$(PWD) modules

clean:
	$(MAKE) -C $(KDIR) M=$(PWD) clean

# Convenience targets for local testing.
# num_leds defaults to 18 (see steamos_wled.c); override with e.g.
#   make load NUM_LEDS=24
NUM_LEDS ?= 18

load: all
	sudo modprobe led-class-multicolor
	sudo insmod steamos_wled.ko num_leds=$(NUM_LEDS)

unload:
	sudo rmmod steamos_wled

reload: unload load

# Installs the udev rule that makes the LED sysfs attributes writable
# by non-root users (needed for the Steam client, which runs as an
# ordinary desktop user, to control the strip at all). One-time setup;
# not part of load/reload since it doesn't need to be redone per boot.
udev-install:
	sudo cp 99-steamos-wled.rules /etc/udev/rules.d/
	sudo udevadm control --reload
	sudo udevadm trigger --subsystem-match=leds --action=add

.PHONY: all clean load unload reload udev-install
