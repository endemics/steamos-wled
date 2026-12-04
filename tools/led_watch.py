#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
#
# Copyright (C) 2026 Gildas Le Nadan
"""led_watch.py - show what is being written to /dev/steamos_wled right now

The bridge forwards every frame it reads, so its own log only summarises
them. When the question is "is the Steam client writing anything at all",
watch the kernel module's character device directly instead: this prints
one line per second with the frame rate, the effect, the global effect
parameters, and the LEDs as a bar.

The misc device has a single reader, so stop the bridge first:

    sudo systemctl stop steamos-wled
    python3 tools/led_watch.py
    sudo systemctl start steamos-wled

Run that during a download to tell the two possible causes apart: frames
arriving a few hundred times per second with the bar filling up means
Steam is painting its own progress bar and the bridge was simply too
noisy to show it; complete silence means the Steam client never switched
to its download LED mode on this machine.
"""

import argparse
import errno
import logging
import os
import select
import sys
import time

sys.path.insert(0, os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "bridge"))

from steamos_wled_bridge import (  # noqa: E402  (sys.path set up above)
    DEFAULT_DEVICE,
    EFFECT_NAMES,
    SYSFS_NUM_LEDS,
    FrameStats,
    read_frame,
)

HEADER_FIELDS = ("enabled", "delay", "breath_offset", "breath_level",
                 "patrol_num", "color_shift", "brightness_scale")


def read_num_leds():
    with open(SYSFS_NUM_LEDS) as handle:
        return int(handle.read().strip())


def frame_hex(rgb):
    return "".join("%02x%02x%02x" % tuple(pixel) for pixel in rgb)


def main():
    parser = argparse.ArgumentParser(
        description="Show the frames the steamos_wled module publishes")
    parser.add_argument(
        "--device", default=DEFAULT_DEVICE, metavar="PATH",
        help=f"steamos_wled character device (default {DEFAULT_DEVICE})",
    )
    parser.add_argument(
        "--num-leds", type=int, default=None, metavar="COUNT",
        help="frame LED count (default: the module's num_leds parameter)",
    )
    parser.add_argument(
        "--duration", type=float, default=None, metavar="SECONDS",
        help="stop after this many seconds (default: until Ctrl+C)",
    )
    parser.add_argument(
        "--raw", action="store_true",
        help="also print every frame's RGB values",
    )
    args = parser.parse_args()

    # steamos_wled_bridge already configured the root logger on import
    # (timestamped lines), so reuse it instead of reconfiguring here.
    log = logging.getLogger("led_watch")

    num_leds = args.num_leds if args.num_leds is not None else read_num_leds()
    try:
        fd = os.open(args.device, os.O_RDONLY)
    except OSError as exc:
        if exc.errno == errno.EBUSY:
            log.error("%s is already open - stop the bridge first "
                      "(sudo systemctl stop steamos-wled)", args.device)
        else:
            log.error("cannot open %s: %s", args.device, exc)
        return 1

    stats = FrameStats(num_leds)
    deadline = None if args.duration is None else time.monotonic() + args.duration
    last_state = None
    log.info("watching %s (%d LEDs), Ctrl+C to stop", args.device, num_leds)

    try:
        while True:
            timeout = None
            if deadline is not None:
                timeout = deadline - time.monotonic()
                if timeout <= 0:
                    break
            try:
                readable, _, _ = select.select([fd], [], [], timeout)
            except InterruptedError:
                continue
            if not readable:
                break

            header, rgb = read_frame(fd, num_leds)
            effect_idx = header["effect_index"]
            effect = EFFECT_NAMES[effect_idx] if effect_idx < len(EFFECT_NAMES) else "unknown"

            state = (effect,) + tuple(header[field] for field in HEADER_FIELDS)
            if state != last_state:
                log.info("state: effect=%s %s", effect,
                         " ".join(f"{field}={header[field]}" for field in HEADER_FIELDS))
                last_state = state

            if args.raw:
                log.info("frame: %s", frame_hex(rgb))

            report = stats.observe(effect, rgb, time.monotonic())
            if report is not None:
                log.info("%s", stats.format_report(report))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        log.error("device error: %s", exc)
        return 1
    finally:
        os.close(fd)

    return 0


if __name__ == "__main__":
    sys.exit(main())
