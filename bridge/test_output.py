#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Unit tests for output.py's per-leg fanout isolation.

The real-world failure these pin down: output_mode="both" used to send
frames to every leg synchronously, so a USB adapter that was missing,
unplugged, or wedged mid-write could stall (or, at startup, abort) the
WLED leg as well. Each leg now owns a worker thread holding only the
newest frame.

Run with:
    cd bridge && python3 -m unittest -v test_output
"""

import threading
import time
import unittest

from output import FanoutOutput


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class RecordingOutput:
    def __init__(self):
        self.frames = []
        self.closed = False
        self._lock = threading.Lock()

    def send_pixels(self, pixels):
        with self._lock:
            self.frames.append(list(pixels))

    def close(self):
        self.closed = True


class BlockingOutput(RecordingOutput):
    """Stands in for a serial port that stops draining mid-write."""

    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def send_pixels(self, pixels):
        self.entered.set()
        self.release.wait(5)
        super().send_pixels(pixels)


class FailingOutput:
    def send_pixels(self, pixels):
        raise OSError("boom")

    def close(self):
        raise OSError("close boom")


class TestFanoutIsolation(unittest.TestCase):
    def test_blocked_leg_does_not_delay_the_other(self):
        blocked = BlockingOutput()
        healthy = RecordingOutput()
        fanout = FanoutOutput([("blocked", blocked), ("healthy", healthy)])
        try:
            fanout.send_pixels([(1, 2, 3)])
            self.assertTrue(blocked.entered.wait(2))

            start = time.monotonic()
            for value in range(1, 6):
                fanout.send_pixels([(value, 0, 0)])
            self.assertLess(time.monotonic() - start, 0.5)
            self.assertTrue(
                wait_until(lambda: healthy.frames and healthy.frames[-1] == [(5, 0, 0)]))
        finally:
            blocked.release.set()
            fanout.close()

    def test_stale_frames_are_dropped_when_a_leg_stalls(self):
        blocked = BlockingOutput()
        fanout = FanoutOutput([("blocked", blocked)])
        try:
            fanout.send_pixels([(0, 0, 0)])
            self.assertTrue(blocked.entered.wait(2))
            for value in range(1, 6):
                fanout.send_pixels([(value, 0, 0)])
            blocked.release.set()

            self.assertTrue(
                wait_until(lambda: blocked.frames and blocked.frames[-1] == [(5, 0, 0)]))
            self.assertLessEqual(len(blocked.frames), 2)
        finally:
            blocked.release.set()
            fanout.close()

    def test_failing_leg_never_breaks_the_healthy_one(self):
        healthy = RecordingOutput()
        fanout = FanoutOutput([("broken", FailingOutput()), ("healthy", healthy)],
                              error_interval=60)
        try:
            fanout.send_pixels([(7, 8, 9)])
            self.assertTrue(
                wait_until(lambda: healthy.frames == [[(7, 8, 9)]]))
            fanout.send_pixels([(10, 11, 12)])
            self.assertTrue(
                wait_until(lambda: healthy.frames[-1] == [(10, 11, 12)]))
        finally:
            fanout.close()

    def test_close_flushes_the_pending_frame_and_closes_every_leg(self):
        first = RecordingOutput()
        second = RecordingOutput()
        fanout = FanoutOutput([("first", first), ("second", second)])
        fanout.send_pixels([(9, 9, 9)])
        fanout.close()

        self.assertEqual(first.frames, [[(9, 9, 9)]])
        self.assertEqual(second.frames, [[(9, 9, 9)]])
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)

    def test_submit_after_close_is_ignored(self):
        out = RecordingOutput()
        fanout = FanoutOutput([("out", out)])
        fanout.close()
        fanout.send_pixels([(1, 1, 1)])
        self.assertEqual(out.frames, [])


if __name__ == "__main__":
    unittest.main()
