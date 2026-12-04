/* SPDX-License-Identifier: GPL-2.0+ */
/*
 * steamos_wled.h - shared kernel<->userspace wire format
 *
 * This is the layout returned by blocking read() on /dev/steamos_wledN.
 * It mirrors the sysfs shape of Valve's real driver
 * (drivers/leds/rgb/leds-valve.c in evlaV/linux-integration) closely
 * enough that a bridge daemon can drive an arbitrary-length WLED strip
 * as if it were the genuine Fremont hardware.
 *
 * Every read() returns one full frame: an 8-byte header followed by
 * num_leds * 3 bytes of R,G,B (the *currently applicable* per-LED
 * colors — see steamos_wled.c for how "manual" mode vs. the built-in
 * effect names interact with this array).
 *
 * Field-for-field, the header mirrors the register set in leds-valve.c:
 * enabled            <-> VALVE_PORT_STRIP_ENABLE
 * effect_index       <-> VALVE_PORT_MODE          (index into effect_names[])
 * delay              <-> VALVE_PORT_DELAY
 * breath_offset      <-> VALVE_PORT_BREATH_OFFSET
 * breath_level       <-> VALVE_PORT_BREATH_LEVEL
 * patrol_num         <-> VALVE_PORT_PATROL_NUM
 * color_shift        <-> VALVE_PORT_COLOR_SHIFT
 * brightness_scale   <-> VALVE_PORT_BRIGHTNESS_SCALE
 *
 * Python side (struct module) reads this as:
 *   HDR_FMT = "<8BH"   # 8 unsigned bytes, then u16 num_leds, little-endian
 *   then `num_leds * 3` raw bytes of R,G,B immediately after.
 *
 * Copyright (C) 2026 Gildas Le Nadan
 */

#ifndef _STEAMOS_WLED_H
#define _STEAMOS_WLED_H

#include <linux/types.h>

#define STEAMOS_WLED_EFFECT_PATROL   0
#define STEAMOS_WLED_EFFECT_BREATH   1
#define STEAMOS_WLED_EFFECT_FACTORY  2
#define STEAMOS_WLED_EFFECT_NORMAL   3
#define STEAMOS_WLED_EFFECT_OFF      4
#define STEAMOS_WLED_EFFECT_RAINBOW  5
#define STEAMOS_WLED_EFFECT_DEMO     6
#define STEAMOS_WLED_EFFECT_MANUAL   7

struct steamos_wled_frame_hdr {
	__u8 enabled;
	__u8 effect_index;
	__u8 delay;
	__u8 breath_offset;
	__u8 breath_level;
	__u8 patrol_num;
	__u8 color_shift;
	__u8 brightness_scale;
	__le16 num_leds;
	/* followed by num_leds * 3 bytes: R0,G0,B0, R1,G1,B1, ... */
} __packed;

#endif /* _STEAMOS_WLED_H */
