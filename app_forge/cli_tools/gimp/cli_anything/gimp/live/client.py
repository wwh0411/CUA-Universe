"""JSON-RPC client for the live GIMP backend."""

from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass
from typing import Any


class LiveBackendError(RuntimeError):
    """Raised when the live GIMP backend rejects or cannot complete a request."""


@dataclass(frozen=True)
class LiveClient:
    host: str = "127.0.0.1"
    port: int = 8765
    timeout: float = 10.0

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params or {},
        }
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")

        try:
            with socket.create_connection((self.host, self.port), self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(raw)
                data = self._read_line(sock)
        except OSError as exc:
            raise LiveBackendError(
                f"Cannot reach live GIMP backend at {self.host}:{self.port}: {exc}"
            ) from exc

        try:
            response = json.loads(data.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise LiveBackendError(f"Invalid live backend response: {data!r}") from exc

        if "error" in response:
            error = response["error"]
            if isinstance(error, dict):
                message = error.get("message") or error.get("type") or str(error)
            else:
                message = str(error)
            raise LiveBackendError(message)
        return response.get("result")

    @staticmethod
    def _read_line(sock: socket.socket) -> bytes:
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
            if b"\n" in chunk:
                break
        data = b"".join(chunks).split(b"\n", 1)[0]
        if not data:
            raise LiveBackendError("Live backend closed the connection without a response")
        return data


@dataclass(frozen=True)
class ScriptFuClient:
    """Client for GIMP 2.x plug-in-script-fu-server.

    Protocol:
    - request: magic byte 0x47, then a big-endian 16-bit payload length, then
      a Scheme expression encoded as UTF-8.
    - response: magic byte 0x47, status byte, big-endian 16-bit payload length,
      then a UTF-8 response body.  A non-zero status byte indicates an error.
    """

    host: str = "127.0.0.1"
    port: int = 10008
    timeout: float = 10.0

    def eval(self, expression: str) -> str:
        payload = expression.encode("utf-8")
        if len(payload) > 65535:
            raise LiveBackendError("Script-Fu expression is too large")
        request = bytes([0x47, len(payload) // 256, len(payload) % 256]) + payload
        deadline = time.time() + self.timeout
        last_exc: OSError | None = None
        try:
            while True:
                try:
                    remaining = max(0.5, deadline - time.time())
                    with socket.create_connection((self.host, self.port), remaining) as sock:
                        sock.settimeout(remaining)
                        sock.sendall(request)
                        header = self._recv_exact(sock, 4)
                        if len(header) != 4 or header[0] != 0x47:
                            raise LiveBackendError(f"Invalid Script-Fu response header: {header!r}")
                        status = header[1]
                        size = header[2] * 256 + header[3]
                        body = self._recv_exact(sock, size).decode("utf-8", errors="replace")
                    break
                except OSError as exc:
                    last_exc = exc
                    if time.time() >= deadline:
                        raise
                    time.sleep(0.5)
        except OSError as exc:
            raise LiveBackendError(
                f"Cannot reach Script-Fu live backend at {self.host}:{self.port}: {last_exc or exc}"
            ) from exc
        if status:
            raise LiveBackendError(body.strip() or f"Script-Fu error status {status}")
        return body

    @staticmethod
    def _recv_exact(sock: socket.socket, size: int) -> bytes:
        chunks: list[bytes] = []
        remaining = size
        while remaining > 0:
            chunk = sock.recv(remaining)
            if not chunk:
                raise LiveBackendError("Script-Fu backend closed the connection early")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)


def script_fu_string(value: str) -> str:
    escaped = (
        str(value)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'
