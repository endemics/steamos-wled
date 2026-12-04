#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
#
# Copyright (C) 2026 Gildas Le Nadan
"""
steamos_wled_bridge.py - bridges /dev/steamos_wled to a physical WLED strip

Reads frames from the steamos_wled kernel module (see ../kernel/) and
drives a WLED device over its DNRGB realtime UDP protocol. LED count is
discovered automatically from the kernel module's num_leds parameter, so
this works with whatever length strip WLED is configured for.

"manual" mode is a straight passthrough of whatever userspace wrote to
the individual LED classdevs' brightness/multi_intensity files. Every
other effect name (patrol/breath/rainbow/...) is rendered by this
script, not the kernel - see the "Effect rendering" section below for
why, and how much to trust these specific curves.

No external dependencies - stdlib only.

Usage:
    python3 steamos_wled_bridge.py --wled 192.168.1.x
"""

import argparse
import collections
import colorsys
import configparser
import logging
import math
import os
import socket
import struct
import sys
import threading
import time

try:
    from output import FanoutOutput
except ImportError:
    FanoutOutput = None

try:
    from usb_serial import MAX_PIXELS, UsbSerialOutput
except ImportError:
    MAX_PIXELS = 256
    UsbSerialOutput = None

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("steamos_wled_bridge")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SYSFS_NUM_LEDS = "/sys/module/steamos_wled/parameters/num_leds"
DEFAULT_DEVICE = "/dev/steamos_wled"

# Wire format from steamos_wled.h: 8 unsigned bytes, then u16 num_leds,
# little-endian, no padding (mirrors the __packed C struct exactly).
HDR_FMT = "<8BH"
HDR_SIZE = struct.calcsize(HDR_FMT)
HDR_FIELDS = [
    "enabled", "effect_index", "delay", "breath_offset", "breath_level",
    "patrol_num", "color_shift", "brightness_scale", "num_leds",
]

EFFECT_NAMES = ["patrol", "breath", "factory", "normal", "off", "rainbow", "demo", "manual"]
EFFECT_MANUAL = EFFECT_NAMES.index("manual")
EFFECT_OFF = EFFECT_NAMES.index("off")

RENDER_FPS = 40
RENDER_INTERVAL = 1.0 / RENDER_FPS

SRC_NUM_LEDS = 17
SRC_PIXEL_SIZE = 3
MAX_OUTPUT_LEDS = 256


def load_config(path="/etc/steamos-wled.conf"):
    """Load installer configuration without requiring external dependencies."""
    defaults = {
        "output_mode": "wled",
        "wled_host": "",
        "wled_port": str(WLEDSender.DEFAULT_PORT),
        "num_leds": str(SRC_NUM_LEDS),
        "usb_serial_device": "/dev/ttyACM0",
        "usb_serial_baud": "115200",
        "usb_serial_protocol": "adalight",
    }
    cfg = configparser.ConfigParser()
    cfg.read_dict({"steamos-wled": defaults})
    if os.path.isfile(path):
        cfg.read(path)
    section = "steamos-wled"
    return {
        "output_mode": cfg.get(section, "output_mode").strip().lower(),
        "wled_host": cfg.get(section, "wled_host").strip(),
        "wled_port": cfg.getint(section, "wled_port"),
        "num_leds": cfg.getint(section, "num_leds"),
        "usb_serial_device": cfg.get(section, "usb_serial_device").strip(),
        "usb_serial_baud": cfg.getint(section, "usb_serial_baud"),
        "usb_serial_protocol": cfg.get(section, "usb_serial_protocol").strip().lower(),
    }


def remap_rgb(rgb: list, output_leds: int):
    """Map 17 logical Steam LEDs to an arbitrary physical LED count.

    Uses weighted overlap so downsampling averages neighbouring LEDs and
    upsampling spreads an LED across overlapping output positions.
    """
    if not 1 <= output_leds <= MAX_OUTPUT_LEDS:
        raise ValueError(f"output LED count must be between 1 and {MAX_OUTPUT_LEDS}")
    if len(rgb) != SRC_NUM_LEDS:
        if len(rgb) == output_leds:
            return list(rgb)
        raise ValueError(f"expected {SRC_NUM_LEDS} source LEDs, got {len(rgb)}")
    if output_leds == SRC_NUM_LEDS:
        return list(rgb)

    result = []
    for i in range(output_leds):
        start = i * SRC_NUM_LEDS / output_leds
        end = (i + 1) * SRC_NUM_LEDS / output_leds
        sums = [0.0, 0.0, 0.0]
        weight_total = 0.0
        j = int(start)
        while j < end and j < SRC_NUM_LEDS:
            lo = max(start, j)
            hi = min(end, j + 1)
            weight = hi - lo
            for channel in range(SRC_PIXEL_SIZE):
                sums[channel] += rgb[j][channel] * weight
            weight_total += weight
            j += 1

        if weight_total:
            result.append(tuple(
                min(255, int(round(sums[channel] / weight_total)))
                for channel in range(SRC_PIXEL_SIZE)
            ))
        else:
            result.append((0, 0, 0))
    return result


class RoutedSender:
    """Adapter used by effect renderers and the main frame loop."""

    def __init__(self, fanout, output_leds):
        self.fanout = fanout
        self.output_leds = output_leds

    def send_rgb(self, rgb):
        self.fanout.send_pixels(remap_rgb(rgb, self.output_leds))

    def close(self):
        self.fanout.close()


# ---------------------------------------------------------------------------
# WLED UDP sender (DNRGB / protocol 4)
# ---------------------------------------------------------------------------
class WLEDSender:
    """
    Sends DNRGB realtime UDP frames to a WLED device.

    Packet layout (WLED UDP Realtime, protocol=4/DNRGB), verified against
    wled/WLED's wled00/udp.cpp (handleNotifications()) rather than
    remembered from documentation alone:

        byte 0:    0x04                       (DNRGB)
        byte 1:    timeout, seconds (0xFF = stay in realtime indefinitely,
                   maps to UINT32_MAX on the WLED side - fine since we're
                   always the active source while this daemon runs)
        byte 2-3:  start LED index, big-endian u16
        byte 4..:  N * (R, G, B)

    DNRGB caps out at 489 LEDs per packet (WLED docs); chunked via
    the start-index field for longer strips, though our LED counts
    are tiny so this will basically never fire in practice.
    """

    PROTOCOL_DNRGB = 4
    DEFAULT_PORT = 21324
    MAX_LEDS_PER_PACKET = 489

    def __init__(self, host: str, port: int = DEFAULT_PORT):
        self.addr = (host, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send_rgb(self, rgb: list, start: int = 0):
        """rgb: list of (r, g, b) tuples."""
        for offset in range(0, len(rgb), self.MAX_LEDS_PER_PACKET):
            chunk = rgb[offset:offset + self.MAX_LEDS_PER_PACKET]
            idx = start + offset

            packet = bytearray()
            packet.append(self.PROTOCOL_DNRGB)
            packet.append(0xFF)
            packet.append((idx >> 8) & 0xFF)
            packet.append(idx & 0xFF)
            for r, g, b in chunk:
                packet += bytes((r & 0xFF, g & 0xFF, b & 0xFF))

            # Send errors propagate: FanoutOutput runs each leg on its own
            # worker and reports failures with per-leg throttling, so a
            # broken WLED leg is visible (an unresolvable host raises here)
            # without slowing down the USB leg or the frame loop.
            self.sock.sendto(bytes(packet), self.addr)

    def close(self):
        self.sock.close()


# ---------------------------------------------------------------------------
# Kernel module frame source
# ---------------------------------------------------------------------------
def read_num_leds() -> int:
    with open(SYSFS_NUM_LEDS) as f:
        return int(f.read().strip())


def read_frame(fd: int, num_leds: int):
    """Blocking read of one frame. Returns (header_dict, rgb_list)."""
    frame_size = HDR_SIZE + num_leds * 3
    data = os.read(fd, frame_size)
    if len(data) != frame_size:
        raise IOError(f"short read from device: got {len(data)}, expected {frame_size}")

    header = dict(zip(HDR_FIELDS, struct.unpack(HDR_FMT, data[:HDR_SIZE])))
    rgb_bytes = data[HDR_SIZE:]
    rgb = [tuple(rgb_bytes[i:i + 3]) for i in range(0, len(rgb_bytes), 3)]

    return header, rgb


def header_key(header: dict, rgb: list):
    """Fields that matter for deciding whether a running renderer needs
    to be restarted with fresh parameters. Deliberately excludes
    'enabled' (handled separately). Per-LED colors ARE included -
    Steam writes real per-LED base colors via brightness_set even for
    named effects like breathe/patrol (confirmed by watching dmesg
    while using "Control LED strip colors individually"), not just for
    manual mode as originally assumed. Restarting on a color change
    does reset the animation phase (a visible jump), but that's a
    reasonable trade-off for actually reflecting the chosen colors."""
    return tuple(header[k] for k in
                 ("effect_index", "delay", "breath_offset", "breath_level",
                  "patrol_num", "color_shift", "brightness_scale")) + (tuple(rgb),)


# ---------------------------------------------------------------------------
# Frame stream statistics
#
# Steam paints its own download progress by writing every LED of the strip
# individually, several hundred times per second, in "manual" mode - it is
# not an effect name and there is no progress value anywhere in this
# interface, so the frame rate (and the bar the frames form) is the only
# signal that a download is being drawn. Logging each of those frames would
# flood the journal and slow the read loop down, so the bridge logs one
# summary per interval instead.
# ---------------------------------------------------------------------------
FrameReport = collections.namedtuple(
    "FrameReport", "rate effect lit bar streaming changed churn")


class FrameStats:
    """Aggregates the incoming frame stream into one summary per interval.

    streaming is true when the last full interval ran at >= high_rate
    frames per second, which in practice means Steam is animating the
    strip rather than having set a color once. changed reports whether
    that edge just happened, so the caller can log a single line when the
    stream starts and stops instead of repeating it every interval.
    """

    LIT_THRESHOLD = 16
    REPORT_INTERVAL = 1.0
    HIGH_RATE = 20.0
    # Escapes, not literal box-drawing characters: keeps this file pure
    # ASCII, so the format survives any editor or toolchain that is not
    # UTF-8 aware - this code is written on Windows and runs on Linux.
    BAR_FULL = "\u2588"
    BAR_EMPTY = "\u2591"

    def __init__(self, num_leds, report_interval=REPORT_INTERVAL, high_rate=HIGH_RATE):
        self.num_leds = num_leds
        self.report_interval = report_interval
        self.high_rate = high_rate
        self.streaming = False
        self._frames = 0
        self._changes = 0
        self._window_start = None
        self._last_rgb = None

    def bar(self, lit):
        """Bar with `lit` filled cells, clamped to the strip length."""
        lit = max(0, min(int(lit), self.num_leds))
        return self.BAR_FULL * lit + self.BAR_EMPTY * (self.num_leds - lit)

    def count_lit(self, rgb):
        """LEDs showing a meaningful level on at least one channel -
        Steam's progress bar literally draws individual pixels, so this
        is also the fill level of that bar."""
        return sum(1 for pixel in rgb if max(pixel) >= self.LIT_THRESHOLD)

    def observe(self, effect, rgb, now):
        """Record one frame. Returns a FrameReport once report_interval
        has elapsed since the last one, otherwise None."""
        self._frames += 1
        if self._last_rgb is not None and list(rgb) != self._last_rgb:
            self._changes += 1
        self._last_rgb = list(rgb)

        if self._window_start is None:
            self._window_start = now
            return None

        elapsed = now - self._window_start
        if elapsed < self.report_interval:
            return None

        rate = self._frames / elapsed
        streaming = rate >= self.high_rate
        changed = streaming != self.streaming
        self.streaming = streaming

        lit = self.count_lit(rgb)
        report = FrameReport(rate=rate, effect=effect, lit=lit, bar=self.bar(lit),
                             streaming=streaming, changed=changed,
                             churn=self._changes)

        self._frames = 0
        self._changes = 0
        self._window_start = now
        return report

    def format_report(self, report):
        line = (f"{report.rate:.0f} frames/s effect={report.effect} "
                f"lit={report.lit}/{self.num_leds} {report.bar}")
        if report.churn and not report.streaming:
            # Per-LED writes slower than a real animation - most often the
            # Steam client setting colors under a named effect.
            line += f" changes={report.churn}"
        return line


# ---------------------------------------------------------------------------
# Effect rendering
#
# "manual" is a straight passthrough - see run(), below, it never goes
# through an EffectRenderer at all.
#
# Every other effect name here is OUR OWN reimplementation, approximated
# by eye from watching the real Steam Machine's promo material. The
# actual curve math lives inside Valve's EC firmware as compiled machine
# code - there was no symbol-level way to recover it, so treat these as
# "same vibe," not "verified match."
#
# delay/speed: native range is 0-20 (confirmed against the real
# leds-valve.c source, see SW_DELAY_RANGE_MIN/MAX in steamos_wled.c).
# Empirically (Steam's speed slider + dmesg), patrol and rainbow both
# get slower as delay increases; breathe was confirmed to do the
# opposite on real hardware. We deliberately standardize all three on
# the patrol/rainbow direction here anyway - predictable, consistent
# behavior across effects matters more for this reimplementation than
# faithfully reproducing what looks like a firmware inconsistency.
#
# Also: a plain speed = K / delay curve is steep near delay=0 and flat
# near delay=20, which felt like "nothing happens until near the end of
# the slider, then it changes fast" - linear_from_delay() below maps
# the 0-20 range onto a chosen output range linearly instead, so the
# whole slider feels evenly distributed.
# ---------------------------------------------------------------------------
DELAY_MIN = 0
DELAY_MAX = 20


def linear_from_delay(delay, value_at_min, value_at_max):
    """Linearly map delay (0-20) to a value range - value_at_min is
    returned at delay=0, value_at_max at delay=20. Callers pass the
    args in whichever order matches their desired direction (e.g. pass
    (fast, slow) for a "higher delay = slower" effect)."""
    d = delay if delay is not None else (DELAY_MIN + DELAY_MAX) / 2
    d = max(DELAY_MIN, min(DELAY_MAX, d))
    t = (d - DELAY_MIN) / (DELAY_MAX - DELAY_MIN)
    return value_at_min + t * (value_at_max - value_at_min)


GAMMA = 2.2  # rough sRGB-ish gamma - see apply_gamma()


def apply_gamma(scale):
    """Perceptual brightness correction for a 0-1 linear scale factor.
    Human brightness perception is closer to power-law than linear, so
    multiplying R/G/B by a linear fraction makes a fade read as a sudden
    on/off blink rather than a smooth glow - most of the perceived
    change happens in a narrow slice near the top of the range. This is
    exactly why WLED itself ships a gamma-correction setting; since we
    send raw DNRGB directly we have to do it ourselves rather than rely
    on that.

    Applying the SAME gamma to all three channels together (rather than
    per-channel) keeps a composed color's hue/saturation exactly
    preserved through the fade - it only reshapes the brightness curve.
    It does NOT fix cross-hue perceived-luminosity matching (the fact
    that a "50% blue" and a "50% green" don't look equally bright to the
    eye, since human vision is far more sensitive to green) - that would
    need a proper perceptually-uniform color space, which is out of
    scope for this project; gamma-correcting the shared scale is the
    standard, good-enough fix for the "looks like blinking" problem."""
    return scale ** GAMMA


def dial_response(fraction):
    """Perceptual correction for a static, user-set dial (brightness_scale,
    breath_level) - NOT the same thing as apply_gamma() above, and
    deliberately the opposite exponent direction. apply_gamma() corrects
    a *shape* that varies over time/space (a fade, a pulse envelope) so
    it doesn't look like it blinks - that needs a >1 exponent, which
    suppresses low values.

    A dial is different: observed empirically that treating
    brightness_scale as a plain linear fraction made everything below
    roughly brightness_scale=55/255 (~22%) look completely black, then
    ramp up steeply only near the top of the range - the opposite of
    what turning a brightness dial up should feel like. This uses a <1
    exponent instead: dial position increases the actual output quickly
    at first, with diminishing returns near the top."""
    return fraction ** (1.0 / GAMMA)


class EffectRenderer:
    """Runs in its own thread, re-rendering at RENDER_FPS until stopped."""

    def __init__(self, sender: WLEDSender, num_leds: int):
        self.sender = sender
        self.num_leds = num_leds
        self._stop = threading.Event()
        self._thread = None

    def start(self, header: dict, rgb: list):
        self.stop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(header, rgb), daemon=True)
        self._thread.start()

    def stop(self):
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._thread.join(timeout=1.0)

    def _run(self, header: dict, rgb: list):
        raise NotImplementedError

    def _base_colors(self, rgb: list, fallback):
        """Per-LED base colors to modulate. Steam writes real per-LED
        colors even for named effects (see header_key) - use those when
        present, falling back to a hardcoded guess only when nothing's
        been set yet (e.g. running standalone without a Steam client)."""
        if any(c != (0, 0, 0) for c in rgb):
            return rgb
        return [fallback] * self.num_leds


class BreathRenderer(EffectRenderer):
    """Sine-wave brightness pulse over each LED's own base color (as set
    via Steam's "Control LED strip colors individually", or a hardcoded
    fallback if nothing's been set). breath_level scales peak
    brightness, delay controls period - higher delay = slower, same
    direction as patrol/rainbow (see module comment above the
    linear_from_delay() helper: real breathe hardware was confirmed to
    behave the opposite way, but we standardize on one direction here
    deliberately)."""

    FALLBACK_COLOR = (0, 100, 255)
    MIN_PERIOD = 0.5    # seconds, at delay=0 (fastest)
    MAX_PERIOD = 6.0    # seconds, at delay=20 (slowest)

    def frame_at(self, header, rgb, elapsed):
        """Pure: given a header/rgb snapshot and elapsed seconds since
        this renderer started, return one frame. Kept separate from
        _run()'s loop so it's directly testable without threads/sleep -
        see test_steamos_wled_bridge.py, which pins down the exact
        header-field-default assumptions this makes (e.g. breath_level=0
        meaning "untouched", not "user wants zero")."""
        base_colors = self._base_colors(rgb, self.FALLBACK_COLOR)
        period = linear_from_delay(header["delay"], self.MIN_PERIOD, self.MAX_PERIOD)
        # breath_level=0 here means "never explicitly set" (the kernel
        # doesn't initialize it in probe(), unlike brightness_scale
        # which starts at 255) - so a fallback-when-untouched is correct
        # for this one, same reasoning as patrol_num's "or 3" in
        # PatrolRenderer. brightness_scale does NOT get this treatment:
        # it starts at a real 255, so an observed 0 there is always a
        # deliberate write, and silently replacing it broke breathe
        # entirely (permanently black regardless of color/brightness).
        peak_raw = header["breath_level"] or 255
        peak = dial_response(peak_raw / 255.0) * 255
        brightness = dial_response(header["brightness_scale"] / 255.0)

        period_phase = (elapsed % period) / period
        level = (math.sin(period_phase * 2 * math.pi) + 1) / 2  # 0..1
        # Gamma only the time-varying shape (avoids the "blink" look) -
        # peak/brightness are user-set dimming levels, kept linear so
        # low settings don't get crushed by a second gamma pass on an
        # already-small combined product.
        scale = apply_gamma(level) * (peak / 255.0) * brightness
        # round(), not int() truncation - see PatrolRenderer for why
        # (truncating lets a composed color's weaker channel hit 0
        # before its stronger one, visibly skewing hue at dim levels).
        return [(round(r * scale), round(g * scale), round(b * scale)) for r, g, b in base_colors]

    def _run(self, header, rgb):
        t0 = time.monotonic()
        while not self._stop.is_set():
            frame = self.frame_at(header, rgb, time.monotonic() - t0)
            self.sender.send_rgb(frame)
            time.sleep(RENDER_INTERVAL)


class RainbowRenderer(EffectRenderer):
    """Hue cycles along the strip - colors are synthesized, not taken
    from per-LED input (there's no single "base color" concept for a
    rainbow). color_shift offsets the starting hue, delay controls
    speed - higher delay = slower, confirmed empirically and consistent
    with patrol (see module comment above linear_from_delay())."""

    MIN_SPEED = 0.02   # cycles/sec, at delay=20 (slowest)
    MAX_SPEED = 0.6     # cycles/sec, at delay=0 (fastest)

    def frame_at(self, header, rgb, elapsed):
        """Pure - see BreathRenderer.frame_at() for why this is split
        out from _run()'s loop. rgb is unused here (rainbow synthesizes
        its own colors) but kept in the signature for a consistent
        interface across all three renderers."""
        speed = linear_from_delay(header["delay"], self.MAX_SPEED, self.MIN_SPEED)
        offset = header["color_shift"] / 255.0
        # dial_response(), not apply_gamma(): brightness_scale is a
        # static user-set dial, not a time-varying shape - see
        # dial_response() docstring. No "or 255" fallback either - see
        # BreathRenderer for why that silently broke brightness_scale=0.
        brightness = dial_response(header["brightness_scale"] / 255.0)

        t = elapsed * speed
        frame = []
        for i in range(self.num_leds):
            hue = (offset + t + i / self.num_leds) % 1.0
            fr, fg, fb = colorsys.hsv_to_rgb(hue, 1.0, 1.0)
            frame.append((round(fr * 255 * brightness), round(fg * 255 * brightness), round(fb * 255 * brightness)))
        return frame

    def _run(self, header, rgb):
        t0 = time.monotonic()
        while not self._stop.is_set():
            frame = self.frame_at(header, rgb, time.monotonic() - t0)
            self.sender.send_rgb(frame)
            time.sleep(RENDER_INTERVAL)


class PatrolRenderer(EffectRenderer):
    """
    Best-effort reconstruction of the 'swoop' seen in Valve's promo
    photo: a smooth pulse of light sweeping across the strip, each LED
    showing its own base color (as set via Steam's "Control LED strip
    colors individually", or a hardcoded fallback) scaled by the
    pulse's envelope as it passes. patrol_num sets the pulse width,
    delay controls speed - higher delay = slower, confirmed empirically
    (see module comment above linear_from_delay()).

    The envelope is a raised-cosine window (0 at both edges, peak at
    the center) rather than the "instant full brightness at the front,
    linear fade at the back" shape it originally had - that hard
    leading-edge discontinuity made each LED look like it was blinking
    on rather than easing in, even though the trailing fade was already
    smooth. This trades a bit of "comet with a sharp bright head"
    authenticity for actually looking smooth, which matters more here
    since the shape was only ever a guess from one photo anyway - see
    the module docstring.
    """

    FALLBACK_COLOR = (0, 200, 255)
    MIN_SPEED = 1.0     # LEDs/sec, at delay=20 (slowest)
    MAX_SPEED = 15.0    # LEDs/sec, at delay=0 (fastest)

    def frame_at(self, header, rgb, elapsed):
        """Pure - see BreathRenderer.frame_at() for why this is split
        out from _run()'s loop."""
        base_colors = self._base_colors(rgb, self.FALLBACK_COLOR)
        # patrol_num=0 legitimately means "never explicitly set" (the
        # kernel doesn't initialize it in probe(), unlike
        # brightness_scale), so falling back to a sane default width
        # here is intentional - unlike the brightness_scale/breath_level
        # "or" patterns elsewhere, which were silently eating a real 0.
        width = max(2, header["patrol_num"] or 3)
        speed = linear_from_delay(header["delay"], self.MAX_SPEED, self.MIN_SPEED)
        brightness = dial_response(header["brightness_scale"] / 255.0)
        span = self.num_leds + width

        pos = (elapsed * speed) % span
        frame = []
        for i in range(self.num_leds):
            dist = pos - i
            r, g, b = base_colors[i]
            if 0 <= dist < width:
                envelope = 0.5 * (1 - math.cos(2 * math.pi * dist / width))
                # Gamma only the spatial shape, not the product with
                # brightness - see BreathRenderer for why (otherwise
                # low brightness_scale crushes even the pulse's peak
                # toward black instead of just dimming it linearly).
                scale = apply_gamma(envelope) * brightness
                # round(), not int() truncation: a composed color's
                # weaker channel (e.g. G in a not-quite-balanced
                # yellow) would otherwise hit 0 before the stronger
                # one as the envelope dims toward the pulse's edges,
                # visibly skewing hue toward whichever channel is
                # strongest (reported as a "blinking red dot" for a
                # yellow-set patrol pulse).
                frame.append((round(r * scale), round(g * scale), round(b * scale)))
            else:
                frame.append((0, 0, 0))
        return frame

    def _run(self, header, rgb):
        t0 = time.monotonic()
        while not self._stop.is_set():
            frame = self.frame_at(header, rgb, time.monotonic() - t0)
            self.sender.send_rgb(frame)
            time.sleep(RENDER_INTERVAL)


# "factory" and "demo" are effect names we know exist (from the sysfs
# `effect` attribute's valid values) but have no reference behavior for
# at all - falls through to solid-off in run() below rather than guessing.
EFFECT_RENDERERS = {
    "breath": BreathRenderer,
    "rainbow": RainbowRenderer,
    "patrol": PatrolRenderer,
}


# ---------------------------------------------------------------------------
# Main bridge loop
# ---------------------------------------------------------------------------
def log_frame_report(stats, report):
    """Log one frame-stream summary.

    INFO while frames arrive at animation speed (Steam painting its
    download bar) and on the two transition edges, DEBUG otherwise - a
    strip that was simply set to a color once should not cost a journal
    line per second.
    """
    line = stats.format_report(report)
    if report.changed:
        state = "Steam is driving the strip" if report.streaming else "frame stream settled"
        log.info("%s - %s", line, state)
    elif report.streaming:
        log.info("%s", line)
    else:
        log.debug("%s", line)


def build_outputs(output_mode: str, wled_host: str, wled_port: int,
                  usb_device: str, usb_baud: int, usb_protocol: str):
    """Build the fanout legs for output_mode.

    With output_mode="both", a leg that cannot be configured at all (no
    WLED host, unsupported serial settings, no serial support) is dropped
    with a warning instead of aborting the bridge, so the surviving leg
    keeps working. Single-path modes stay strict.
    """
    if output_mode not in ("wled", "usb", "both"):
        raise ValueError("output_mode must be wled, usb, or both")
    tolerant = output_mode == "both"

    def build(name, factory):
        try:
            return factory()
        except Exception as exc:
            if not tolerant:
                raise
            log.warning("Disabling %s LED output: %s", name, exc)
            return None

    def make_usb():
        if UsbSerialOutput is None:
            raise RuntimeError("USB serial support is unavailable")
        return UsbSerialOutput(usb_device, baud=usb_baud,
                               protocol=usb_protocol)

    outputs = []
    if output_mode in ("wled", "both"):
        if wled_host:
            output = build("wled", lambda: WLEDSender(wled_host, wled_port))
            if output is not None:
                outputs.append(("wled", output))
        elif tolerant:
            log.warning("wled_host is not configured - WLED output disabled")
        else:
            raise ValueError("wled_host is required for wled output mode")
    if output_mode in ("usb", "both"):
        output = build("usb", make_usb)
        if output is not None:
            outputs.append(("usb", output))
    if not outputs:
        raise RuntimeError(f"no LED output available for output_mode={output_mode}")
    return outputs


def run(wled_host: str, wled_port: int, device_path: str,
        output_leds: int = SRC_NUM_LEDS, output_mode: str = "wled",
        usb_device: str = "/dev/ttyACM0", usb_baud: int = 115200,
        usb_protocol: str = "adalight"):
    num_leds = read_num_leds()
    log.info("Kernel module reports %d logical LEDs", num_leds)
    if num_leds != SRC_NUM_LEDS:
        log.warning("Expected 17 source LEDs; remapper will use the received frame count")

    if num_leds != SRC_NUM_LEDS:
        raise RuntimeError(
            f"steamos_wled module num_leds must be {SRC_NUM_LEDS}; got {num_leds}"
        )
    if not 1 <= output_leds <= MAX_OUTPUT_LEDS:
        raise ValueError(f"output LED count must be between 1 and {MAX_OUTPUT_LEDS}")

    outputs = build_outputs(output_mode, wled_host, wled_port,
                            usb_device, usb_baud, usb_protocol)
    fanout = FanoutOutput(outputs) if FanoutOutput is not None else outputs[0][1]
    sender = RoutedSender(fanout, output_leds)

    fd = os.open(device_path, os.O_RDONLY)
    log.info("Opened %s, entering read loop. Ctrl+C to stop.", device_path)

    active_renderer = None
    active_key = None
    stats = FrameStats(num_leds)
    idle_logged = False

    try:
        while True:
            header, rgb = read_frame(fd, num_leds)
            effect_idx = header["effect_index"]
            effect = EFFECT_NAMES[effect_idx] if effect_idx < len(EFFECT_NAMES) else "manual"
            report = stats.observe(effect, rgb, time.monotonic())

            if log.isEnabledFor(logging.DEBUG):
                log.debug("frame: effect=%s header=%s rgb=%s", effect, header,
                          "".join("%02x%02x%02x" % tuple(pixel) for pixel in rgb))

            if report is not None:
                log_frame_report(stats, report)

            if not header["enabled"] or effect == "off":
                # Only on the transition - Steam can keep writing frames
                # while the strip is off, and one line per write would
                # bury everything else.
                if not idle_logged:
                    log.info("Disabled/off - blanking strip")
                    idle_logged = True
                if active_renderer:
                    active_renderer.stop()
                    active_renderer = None
                active_key = None
                sender.send_rgb([(0, 0, 0)] * num_leds)
                continue

            idle_logged = False

            if effect in ("manual", "normal"):
                # "normal" (Steam's "Solid Color") gets the same
                # straight passthrough as "manual" - it's a static,
                # non-animated color, and Steam writes the real per-LED
                # values via brightness_set the same way it does for
                # manual (confirmed empirically). Originally this fell
                # through to the "no renderer implemented" branch below
                # and silently blanked the strip instead of showing the
                # chosen color.
                #
                # Steam also uses this mode to paint its own download
                # progress bar a few hundred times a second, which is why
                # the frame summary above exists and this path logs
                # nothing per frame.
                if active_renderer:
                    active_renderer.stop()
                    active_renderer = None
                active_key = None
                sender.send_rgb(rgb)
                continue

            # Animated effect - (re)start its renderer thread if the
            # effect or any of its parameters (including per-LED base
            # colors) changed since last time.
            key = header_key(header, rgb)
            if key != active_key:
                if active_renderer:
                    active_renderer.stop()

                renderer_cls = EFFECT_RENDERERS.get(effect)
                if renderer_cls is None:
                    log.warning("No renderer implemented for effect '%s' yet, going dark", effect)
                    sender.send_rgb([(0, 0, 0)] * num_leds)
                    active_renderer = None
                else:
                    log.info("Starting '%s' renderer", effect)
                    active_renderer = renderer_cls(sender, num_leds)
                    active_renderer.start(header, rgb)

                active_key = key

    except KeyboardInterrupt:
        log.info("Stopped by user.")
    except OSError as e:
        log.error("Device error: %s", e)
        raise
    finally:
        if active_renderer:
            active_renderer.stop()
        os.close(fd)
        sender.send_rgb([(0, 0, 0)] * num_leds)
        sender.close()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    config = load_config()
    parser = argparse.ArgumentParser(
        description="Bridge the steamos_wled kernel module to a WLED device"
    )
    parser.add_argument(
        "--wled", default=None, metavar="IP",
        help="IP address of your WLED device (e.g. 192.168.1.50)",
    )
    parser.add_argument(
        "--port", type=int, default=None, metavar="PORT",
        help=f"WLED UDP realtime port (default {WLEDSender.DEFAULT_PORT})",
    )
    parser.add_argument(
        "--device", default=DEFAULT_DEVICE, metavar="PATH",
        help=f"steamos_wled character device (default {DEFAULT_DEVICE})",
    )
    parser.add_argument(
        "--num-leds", type=int, default=None, metavar="COUNT",
        help=f"physical output LED count (default {SRC_NUM_LEDS})",
    )
    parser.add_argument(
        "--output-mode", choices=("wled", "usb", "both"), default=None,
        help="send frames to WLED, USB serial, or both",
    )
    parser.add_argument(
        "--usb-device", default=None, metavar="PATH",
        help="USB serial device path (default /dev/ttyACM0)",
    )
    parser.add_argument(
        "--usb-baud", type=int, default=None, metavar="BAUD",
        help="USB serial baud rate (default 115200)",
    )
    parser.add_argument(
        "--usb-protocol", choices=("adalight", "json"), default=None,
        help="USB serial protocol (default adalight)",
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args()
    # `is not None` would treat an empty --wled "" as a real host and fail
    # later at send time; fall back to the config file instead, so a
    # half-filled unit file still yields a clear "--wled is required"
    # error rather than a runtime exception.
    wled_host = args.wled if args.wled else config["wled_host"]
    wled_port = args.port if args.port is not None else config["wled_port"]
    num_leds = args.num_leds if args.num_leds is not None else config["num_leds"]
    output_mode = args.output_mode if args.output_mode is not None else config["output_mode"]
    usb_device = args.usb_device if args.usb_device is not None else config["usb_serial_device"]
    usb_baud = args.usb_baud if args.usb_baud is not None else config["usb_serial_baud"]
    usb_protocol = args.usb_protocol if args.usb_protocol is not None else config["usb_serial_protocol"]

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
    if output_mode == "wled" and not wled_host:
        parser.error("--wled is required for wled output mode")

    try:
        run(
            wled_host,
            wled_port,
            args.device,
            output_leds=num_leds,
            output_mode=output_mode,
            usb_device=usb_device,
            usb_baud=usb_baud,
            usb_protocol=usb_protocol,
        )
    except FileNotFoundError:
        log.error(
            "Couldn't open %s or %s - is the steamos_wled kernel module loaded? "
            "(cd kernel && make load)", args.device, SYSFS_NUM_LEDS,
        )
        sys.exit(1)
    except (ValueError, RuntimeError) as exc:
        log.error("%s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
