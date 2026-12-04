#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0+
"""Unit tests for usb_serial.UsbSerialOutput.

Covers the hot-plug behaviour output_mode="both" depends on: a missing
adapter must not raise (it used to abort the bridge at startup), write
failures must disconnect and retry rather than propagate, and frames must
still reach a real tty byte-for-byte.

Run with:
    cd bridge && python3 -m unittest -v test_usb_serial
"""

import errno
import os
import pty
import select
import unittest

from usb_serial import UsbSerialOutput, encode_adalight_frame


class FakeSender:
    def __init__(self, device, baud=115200, write_timeout=1.0,
                 protocol="adalight"):
        self.device = device
        self.protocol = protocol
        self.frames = []
        self.closed = False
        self.fail_send = None

    def send_pixels(self, pixels):
        if self.fail_send is not None:
            raise self.fail_send
        self.frames.append(list(pixels))

    def close(self):
        self.closed = True


class FakeSenderFactory:
    def __init__(self):
        self.instances = []

    def __call__(self, device, baud=115200, write_timeout=1.0,
                 protocol="adalight"):
        sender = FakeSender(device, baud, write_timeout, protocol)
        self.instances.append(sender)
        return sender


class TestUsbSerialOutput(unittest.TestCase):
    def test_reuses_one_connection(self):
        factory = FakeSenderFactory()
        out = UsbSerialOutput("/dev/ttyACM0", sender_cls=factory)
        self.assertTrue(out.send_pixels([(1, 2, 3)]))
        self.assertTrue(out.send_pixels([(4, 5, 6)]))
        self.assertEqual(len(factory.instances), 1)
        self.assertEqual(factory.instances[0].frames,
                         [[(1, 2, 3)], [(4, 5, 6)]])
        out.close()
        self.assertTrue(factory.instances[0].closed)

    def test_missing_device_never_raises(self):
        class RaisingSender:
            attempts = 0

            def __init__(self, *args, **kwargs):
                RaisingSender.attempts += 1
                raise FileNotFoundError(errno.ENOENT, "no such device")

        out = UsbSerialOutput("/dev/ttyACM0", sender_cls=RaisingSender,
                              retry_interval=60)
        self.assertFalse(out.send_pixels([(1, 2, 3)]))
        self.assertFalse(out.connected)
        self.assertIsInstance(out.last_error, FileNotFoundError)
        # Still inside the retry interval - no second open attempt.
        self.assertFalse(out.send_pixels([(1, 2, 3)]))
        self.assertEqual(RaisingSender.attempts, 1)

    def test_write_failure_disconnects_and_reconnects(self):
        factory = FakeSenderFactory()
        out = UsbSerialOutput("/dev/ttyACM0", sender_cls=factory,
                              retry_interval=0)
        self.assertTrue(out.send_pixels([(0, 0, 0)]))  # opens instance 0
        factory.instances[0].fail_send = OSError(errno.EIO, "unplugged")
        self.assertFalse(out.send_pixels([(1, 1, 1)]))
        self.assertFalse(out.connected)
        self.assertTrue(factory.instances[0].closed)

        self.assertTrue(out.send_pixels([(4, 5, 6)]))  # reopens
        self.assertEqual(len(factory.instances), 2)
        self.assertEqual(factory.instances[1].frames, [[(4, 5, 6)]])
        out.close()

    def test_invalid_settings_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            UsbSerialOutput("/dev/ttyACM0", baud=250000)
        with self.assertRaises(ValueError):
            UsbSerialOutput("/dev/ttyACM0", protocol="ws2812")

    def test_frames_reach_a_real_tty(self):
        master, slave = pty.openpty()
        path = os.ttyname(slave)
        os.close(slave)
        out = UsbSerialOutput(path)
        try:
            pixels = [(1, 2, 3), (4, 5, 6)]
            self.assertTrue(out.send_pixels(pixels))
            readable, _, _ = select.select([master], [], [], 2)
            self.assertTrue(readable)
            self.assertEqual(os.read(master, 64),
                             encode_adalight_frame(pixels))
        finally:
            out.close()
            os.close(master)

    def test_unplugged_tty_does_not_raise(self):
        master, slave = pty.openpty()
        path = os.ttyname(slave)
        os.close(slave)
        out = UsbSerialOutput(path, retry_interval=0)
        try:
            self.assertTrue(out.send_pixels([(1, 2, 3)]))
            os.close(master)
            self.assertFalse(out.send_pixels([(4, 5, 6)]))
            self.assertFalse(out.connected)
            self.assertIsInstance(out.last_error, OSError)
        finally:
            out.close()


if __name__ == "__main__":
    unittest.main()
