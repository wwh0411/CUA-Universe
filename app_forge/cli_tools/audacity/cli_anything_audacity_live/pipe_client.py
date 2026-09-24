"""mod-script-pipe client for driving a live Audacity GUI.

Connection layer adapted from audacity_monitor.py — solves the FIFO
double-open deadlock (PipeServer opens to-pipe for read then from-pipe for
write; we mirror that by opening from-pipe for read and to-pipe for write in
parallel threads).

All commands go to the REAL running Audacity process, so every change is
immediately visible in the GUI (zero sync lag).
"""

from __future__ import annotations

import os
import time
import threading

_UID = os.getuid()
PIPE_TO = os.environ.get("AUDACITY_PIPE_TO", f"/tmp/audacity_script_pipe.to.{_UID}")
PIPE_FROM = os.environ.get("AUDACITY_PIPE_FROM", f"/tmp/audacity_script_pipe.from.{_UID}")


class PipeError(RuntimeError):
    """Raised when the script pipe cannot be reached or a command fails."""


class AudacityPipe:
    """Bidirectional connection to a running Audacity's mod-script-pipe."""

    def __init__(self, pipe_to: str = PIPE_TO, pipe_from: str = PIPE_FROM):
        self.pipe_to = pipe_to
        self.pipe_from = pipe_from
        self._fd_to: int | None = None
        self._fd_from: int | None = None

    # -- connection --------------------------------------------------------

    def connect(self, timeout: float = 30.0) -> None:
        """Open both FIFO ends. Raises PipeError on failure."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if os.path.exists(self.pipe_to) and os.path.exists(self.pipe_from):
                break
            time.sleep(0.5)
        else:
            raise PipeError(
                f"script pipe not found ({self.pipe_to}). Is Audacity running "
                "with mod-script-pipe enabled?"
            )

        from_holder: list[int | None] = [None]
        to_holder: list[int | None] = [None]
        from_done = threading.Event()
        to_done = threading.Event()

        def _open_from():
            try:
                from_holder[0] = os.open(self.pipe_from, os.O_RDONLY)
            finally:
                from_done.set()

        def _open_to():
            time.sleep(0.05)  # let the read end start first
            try:
                to_holder[0] = os.open(self.pipe_to, os.O_WRONLY)
            finally:
                to_done.set()

        threading.Thread(target=_open_from, daemon=True).start()
        threading.Thread(target=_open_to, daemon=True).start()
        from_done.wait(timeout=timeout)
        to_done.wait(timeout=5)

        if from_holder[0] is None or to_holder[0] is None:
            raise PipeError("failed to open script pipe FIFO ends (deadlock or timeout)")
        self._fd_from = from_holder[0]
        self._fd_to = to_holder[0]

    def close(self) -> None:
        for fd in (self._fd_to, self._fd_from):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._fd_to = self._fd_from = None

    def __enter__(self) -> "AudacityPipe":
        self.connect()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- command I/O -------------------------------------------------------

    def send(self, command: str, timeout: float = 20.0) -> str:
        """Send one scripting command, return the full response string."""
        if self._fd_to is None or self._fd_from is None:
            raise PipeError("pipe not connected")
        try:
            os.write(self._fd_to, (command + "\n").encode())
        except OSError as exc:
            raise PipeError(f"write failed: {exc}") from exc

        buf = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                os.set_blocking(self._fd_from, False)
                chunk = os.read(self._fd_from, 65536)
                os.set_blocking(self._fd_from, True)
                if chunk:
                    buf += chunk
                if b"BatchCommand finished" in buf or b"\n\n" in buf:
                    time.sleep(0.08)
                    try:
                        os.set_blocking(self._fd_from, False)
                        while True:
                            extra = os.read(self._fd_from, 65536)
                            if not extra:
                                break
                            buf += extra
                    except BlockingIOError:
                        pass
                    os.set_blocking(self._fd_from, True)
                    break
            except BlockingIOError:
                os.set_blocking(self._fd_from, True)
                time.sleep(0.05)
            except OSError as exc:
                raise PipeError(f"read failed: {exc}") from exc
        return buf.decode(errors="replace").strip()

    def run(self, command: str, timeout: float = 20.0) -> dict:
        """Send a command and classify the response.

        Returns {"command", "response", "ok"}. ok=True when the response ends
        with the Audacity success sentinel and contains no 'Failed'/'Error'.
        """
        resp = self.send(command, timeout=timeout)
        ok = "BatchCommand finished: OK" in resp and "Failed!" not in resp
        return {"command": command, "response": resp, "ok": ok}
