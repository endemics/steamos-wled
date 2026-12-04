"""Output routing helpers for the bridge.

Each fanout leg runs on its own worker thread and only ever holds the
newest frame, so a dead or stalled leg (a WLED host that stops answering,
a USB adapter that was unplugged or wedges mid-write) can neither raise
into the bridge's frame loop nor delay the other legs. Dropping stale
frames is the right trade-off for LEDs: the strip only ever needs the
latest state.
"""

import sys
import threading
import time


class _OutputWorker:
    def __init__(self, name, output, error_interval):
        self.name = name
        self.output = output
        self.error_interval = error_interval
        self._cond = threading.Condition()
        self._frame = None
        self._closed = False
        self._last_error = None
        self._thread = threading.Thread(
            target=self._run, name=f"led-output-{name}", daemon=True)
        self._thread.start()

    def submit(self, pixels):
        with self._cond:
            if self._closed:
                return
            self._frame = list(pixels)
            self._cond.notify()

    def close(self, timeout=2.0):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._thread.join(timeout)
        if self._thread.is_alive():
            print(f"{self.name} LED output did not stop within {timeout:g}s",
                  file=sys.stderr)

    def _run(self):
        try:
            while True:
                with self._cond:
                    while self._frame is None and not self._closed:
                        self._cond.wait()
                    if self._frame is None:
                        return
                    frame, self._frame = self._frame, None
                self._send(frame)
        finally:
            try:
                self.output.close()
            except Exception as exc:
                print(f"{self.name} LED output close error: {exc}", file=sys.stderr)

    def _send(self, frame):
        try:
            if hasattr(self.output, "send_rgb"):
                self.output.send_rgb(frame)
            else:
                self.output.send_pixels(frame)
        except Exception as exc:
            now = time.monotonic()
            previous = self._last_error
            if previous is None or previous[0] != str(exc) or \
                    now - previous[1] >= self.error_interval:
                print(f"{self.name} LED output error: {exc}", file=sys.stderr)
                self._last_error = (str(exc), now)
        else:
            self._last_error = None


class FanoutOutput:
    def __init__(self, outputs, error_interval=5.0):
        if not outputs:
            raise ValueError("at least one LED output must be configured")
        self.outputs = tuple(outputs)
        self.error_interval = error_interval
        self._workers = [
            _OutputWorker(name, output, error_interval)
            for name, output in self.outputs
        ]

    def send_pixels(self, pixels):
        for worker in self._workers:
            worker.submit(pixels)

    def close(self):
        for worker in self._workers:
            worker.close()
