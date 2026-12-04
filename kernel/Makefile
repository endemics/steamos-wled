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

KDIR ?= /lib/modules/$(shell uname -r)/build
PWD  := $(shell pwd)
BUILD_DIR ?= $(PWD)/.build

all: prepare
	$(MAKE) -C "$(KDIR)" M="$(BUILD_DIR)" modules

prepare:
	mkdir -p "$(BUILD_DIR)"
	cp -f "$(PWD)/Kbuild" "$(BUILD_DIR)/Kbuild"
	cp -f "$(PWD)/steamos_wled.c" "$(PWD)/steamos_wled.h" "$(BUILD_DIR)/"

clean:
	@set -e; \
	if [ -d "$(BUILD_DIR)" ]; then \
		$(MAKE) -C "$(KDIR)" M="$(BUILD_DIR)" clean; \
		rm -f -- "$(BUILD_DIR)/Kbuild" \
			"$(BUILD_DIR)/steamos_wled.c" \
			"$(BUILD_DIR)/steamos_wled.h"; \
		rmdir "$(BUILD_DIR)" 2>/dev/null || true; \
	fi

# Convenience targets for local testing.
# num_leds defaults to 18 (see steamos_wled.c); override with e.g.
#   make load NUM_LEDS=24
NUM_LEDS ?= 17

load: all
	sudo modprobe led-class-multicolor
	sudo insmod "$(BUILD_DIR)/steamos_wled.ko" num_leds=$(NUM_LEDS)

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

.PHONY: all prepare clean load unload reload udev-install
