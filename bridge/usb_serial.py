"""USB serial transport for RGB LED frames."""

import errno
import json
import logging
import os
import select
import threading
import time


ADALIGHT_HEADER = b"Ada"
MAX_PIXELS = 256

log = logging.getLogger(__name__)

_BAUD_RATES = {
    9600: "B9600", 19200: "B19200", 38400: "B38400",
    57600: "B57600", 115200: "B115200", 230400: "B230400",
    460800: "B460800", 921600: "B921600",
}


def _validate_settings(baud, protocol):
    if baud not in _BAUD_RATES:
        raise ValueError(f"unsupported serial baud rate: {baud}")
    if protocol not in ("adalight", "json"):
        raise ValueError("serial protocol must be adalight or json")


def resolve_serial_device(device, by_id_dir="/dev/serial/by-id"):
    if os.path.exists(device):
        return device
    try:
        candidates = sorted(
            os.path.join(by_id_dir, entry)
            for entry in os.listdir(by_id_dir)
            if os.path.exists(os.path.join(by_id_dir, entry))
        )
    except OSError:
        return device
    return candidates[0] if len(candidates) == 1 else device


def encode_adalight_frame(pixels):
    if not pixels or len(pixels) > MAX_PIXELS:
        raise ValueError(f"pixel count must be between 1 and {MAX_PIXELS}")
    payload = bytearray()
    for pixel in pixels:
        if len(pixel) != 3:
            raise ValueError("each pixel must contain exactly three channels")
        if any(not isinstance(channel, int) or not 0 <= channel <= 255
               for channel in pixel):
            raise ValueError("RGB channels must be integers between 0 and 255")
        payload.extend(pixel)
    encoded_count = len(pixels) - 1
    count_high = (encoded_count >> 8) & 0xFF
    count_low = encoded_count & 0xFF
    checksum = count_high ^ count_low ^ 0x55
    return ADALIGHT_HEADER + bytes((count_high, count_low, checksum)) + payload


def encode_json_serial_frame(pixels):
    if not pixels or len(pixels) > MAX_PIXELS:
        raise ValueError(f"pixel count must be between 1 and {MAX_PIXELS}")
    colors = []
    for pixel in pixels:
        if len(pixel) != 3:
            raise ValueError("each pixel must contain exactly three channels")
        if any(not isinstance(channel, int) or not 0 <= channel <= 255
               for channel in pixel):
            raise ValueError("RGB channels must be integers between 0 and 255")
        colors.append("{:02X}{:02X}{:02X}".format(*pixel))
    return (json.dumps({"seg": {"i": colors}}, separators=(",", ":")) + "\n").encode("ascii")


class UsbSerialSender:
    def __init__(self, device, baud=115200, write_timeout=1.0,
                 protocol="adalight"):
        _validate_settings(baud, protocol)
        try:
            import termios
            import tty
        except ImportError as exc:
            raise RuntimeError("USB serial output requires a POSIX/Linux host") from exc

        self.device = resolve_serial_device(device)
        self.protocol = protocol
        self.write_timeout = write_timeout
        self._write_lock = threading.Lock()
        self._json_initialized = False
        # O_NONBLOCK keeps open() from waiting for modem lines on a device
        # that is present but not ready; the fd is switched back to
        # blocking once the line is configured.
        self.fd = os.open(self.device, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            tty.setraw(self.fd)
            settings = termios.tcgetattr(self.fd)
            speed = getattr(termios, _BAUD_RATES[baud])
            settings[2] |= termios.CLOCAL | termios.CREAD
            settings[4] = speed
            settings[5] = speed
            termios.tcsetattr(self.fd, termios.TCSANOW, settings)
            os.set_blocking(self.fd, True)
        except Exception:
            os.close(self.fd)
            self.fd = None
            raise

    def send_pixels(self, pixels):
        encoder = encode_json_serial_frame if self.protocol == "json" else encode_adalight_frame
        frame = encoder(pixels)
        with self._write_lock:
            if self.protocol == "json" and not self._json_initialized:
                self._write_bytes(b'{"on":true}\n')
                self._json_initialized = True
            self._write_bytes(frame)

    def send_rgb(self, rgb):
        self.send_pixels(rgb)

    def _write_bytes(self, frame):
        remaining = memoryview(frame)
        deadline = time.monotonic() + self.write_timeout
        while remaining:
            timeout = deadline - time.monotonic()
            if timeout <= 0:
                raise TimeoutError(f"timed out writing to {self.device}")
            try:
                _, writable, _ = select.select([], [self.fd], [], timeout)
                if not writable:
                    raise TimeoutError(f"timed out writing to {self.device}")
                written = os.write(self.fd, remaining)
                if written == 0:
                    raise OSError(errno.EIO, "serial device accepted no data")
                remaining = remaining[written:]
            except InterruptedError:
                continue

    def close(self):
        with self._write_lock:
            if self.fd is not None:
                os.close(self.fd)
                self.fd = None


class UsbSerialOutput:
    """Hot-plug tolerant USB serial output.

    UsbSerialSender opens the tty in its constructor and raises on every
    write error, so using it directly means an adapter that is not plugged
    in yet aborts the bridge at startup, and one unplugged mid-session
    kills the USB path until the service is restarted. This wrapper opens
    lazily, reopens after any failure, and never raises, so output_mode
    "both" keeps driving whichever path is actually available.

    send_pixels() returns True when the frame was handed to the serial
    port, False when it was dropped (device missing, opening, or the
    previous write failed).
    """

    def __init__(self, device, baud=115200, write_timeout=1.0,
                 protocol="adalight", retry_interval=5.0, sender_cls=None):
        _validate_settings(baud, protocol)
        self.device = device
        self.baud = baud
        self.write_timeout = write_timeout
        self.protocol = protocol
        self.retry_interval = retry_interval
        self._sender_cls = sender_cls or UsbSerialSender
        self._sender = None
        self._next_attempt = 0.0
        self._last_error = None
        self._lock = threading.Lock()

    @property
    def connected(self):
        return self._sender is not None

    @property
    def last_error(self):
        return self._last_error

    def _connect(self):
        try:
            sender = self._sender_cls(
                self.device, baud=self.baud,
                write_timeout=self.write_timeout, protocol=self.protocol)
        except Exception as exc:
            self._last_error = exc
            self._next_attempt = time.monotonic() + self.retry_interval
            log.warning(
                "USB serial device %s unavailable (%s); retrying in %gs",
                self.device, exc, self.retry_interval)
            return False
        self._sender = sender
        self._last_error = None
        self._next_attempt = 0.0
        log.info("USB serial output connected to %s (%s)",
                 sender.device, self.protocol)
        return True

    def _disconnect(self, exc):
        sender, self._sender = self._sender, None
        if sender is not None:
            try:
                sender.close()
            except Exception:
                pass
        self._last_error = exc
        self._next_attempt = time.monotonic() + self.retry_interval
        log.warning(
            "USB serial output on %s failed (%s); retrying in %gs",
            self.device, exc, self.retry_interval)

    def send_pixels(self, pixels):
        with self._lock:
            now = time.monotonic()
            if self._sender is None:
                if now < self._next_attempt or not self._connect():
                    return False
            try:
                self._sender.send_pixels(pixels)
            except Exception as exc:
                self._disconnect(exc)
                return False
            return True

    def close(self):
        with self._lock:
            sender, self._sender = self._sender, None
        if sender is not None:
            try:
                sender.close()
            except Exception as exc:
                log.warning("USB serial output close error: %s", exc)
