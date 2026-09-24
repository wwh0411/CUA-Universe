"""Tests for the live GIMP backend transport and CLI routing."""

from __future__ import annotations

import json
import os
import socketserver
import sys
import threading

import pytest
from click.testing import CliRunner

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from cli_anything.gimp import gimp_cli
from cli_anything.gimp.live.client import LiveBackendError, LiveClient, ScriptFuClient


class _FakeHandler(socketserver.StreamRequestHandler):
    requests = []
    response = {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}

    def handle(self):
        line = self.rfile.readline()
        request = json.loads(line.decode("utf-8"))
        type(self).requests.append(request)
        self.wfile.write((json.dumps(type(self).response) + "\n").encode("utf-8"))


class _FakeServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True


class _FakeScriptFuHandler(socketserver.BaseRequestHandler):
    expressions = []
    status = 0
    body = "ok"

    def handle(self):
        header = self.request.recv(3)
        if len(header) != 3:
            return
        assert header[0] == 0x47
        size = header[1] * 256 + header[2]
        payload = b""
        while len(payload) < size:
            payload += self.request.recv(size - len(payload))
        expression = payload.decode("utf-8")
        type(self).expressions.append(expression)
        body = type(self).body.encode("utf-8")
        response = bytes([0x47, type(self).status, len(body) // 256, len(body) % 256]) + body
        self.request.sendall(response)


@pytest.fixture
def fake_live_server():
    _FakeHandler.requests = []
    _FakeHandler.response = {"jsonrpc": "2.0", "id": 1, "result": {"ok": True}}
    with _FakeServer(("127.0.0.1", 0), _FakeHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield server.server_address[1], _FakeHandler
        server.shutdown()
        thread.join(timeout=2)


@pytest.fixture
def fake_script_fu_server():
    _FakeScriptFuHandler.expressions = []
    _FakeScriptFuHandler.status = 0
    _FakeScriptFuHandler.body = "ok"
    with _FakeServer(("127.0.0.1", 0), _FakeScriptFuHandler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        yield server.server_address[1], _FakeScriptFuHandler
        server.shutdown()
        thread.join(timeout=2)


def test_live_client_request_round_trip(fake_live_server):
    port, handler = fake_live_server
    result = LiveClient(port=port).request("session.status", {"x": 1})

    assert result == {"ok": True}
    assert handler.requests[0]["method"] == "session.status"
    assert handler.requests[0]["params"] == {"x": 1}


def test_live_client_raises_on_error(fake_live_server):
    port, handler = fake_live_server
    handler.response = {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"type": "LiveGimpError", "message": "boom"},
    }

    with pytest.raises(LiveBackendError, match="boom"):
        LiveClient(port=port).request("session.status")


def test_script_fu_client_request_round_trip(fake_script_fu_server):
    port, handler = fake_script_fu_server
    result = ScriptFuClient(port=port).eval("(display \"ok\")")

    assert result == "ok"
    assert handler.expressions[0] == "(display \"ok\")"


def test_script_fu_client_raises_on_error(fake_script_fu_server):
    port, handler = fake_script_fu_server
    handler.status = 1
    handler.body = "bad scheme"

    with pytest.raises(LiveBackendError, match="bad scheme"):
        ScriptFuClient(port=port).eval("(broken)")


def test_cli_routes_canvas_info_to_live_backend(fake_script_fu_server):
    port, handler = fake_script_fu_server
    handler.body = "400x300 layers=1"
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        ["--json", "--backend", "live", "--live-port", str(port), "canvas", "info"],
    )

    assert result.exit_code == 0, result.output
    assert "gimp-image-width" in handler.expressions[0]


def test_cli_auto_backend_uses_live_when_available(fake_script_fu_server):
    port, handler = fake_script_fu_server
    handler.body = "400x300 layers=1"
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        ["--json", "--live-port", str(port), "canvas", "info"],
    )

    assert result.exit_code == 0, result.output
    assert "gimp-image-list" in handler.expressions[0]
    assert "gimp-image-width" in handler.expressions[1]


def test_live_project_open_sidecar_json_binds_current_image(fake_script_fu_server):
    port, handler = fake_script_fu_server
    handler.body = "400x300 layers=1"
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "project",
            "open",
            "/tmp/example.gimp-cli.json",
        ],
    )

    assert result.exit_code == 0, result.output
    assert len(handler.expressions) == 1
    assert "gimp-file-load" not in handler.expressions[0]
    assert "gimp-image-width" in handler.expressions[0]


def test_cli_routes_draw_rect_to_live_backend(fake_script_fu_server):
    port, handler = fake_script_fu_server
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "draw",
            "rect",
            "--layer",
            "2",
            "--x1",
            "10",
            "--y1",
            "20",
            "--x2",
            "110",
            "--y2",
            "120",
            "--fill",
            "#ff0000",
        ],
    )

    assert result.exit_code == 0, result.output
    expression = handler.expressions[0]
    assert "vector-ref layers 2" in expression
    assert "gimp-context-set-foreground (list 255 0 0)" in expression
    assert "gimp-image-select-rectangle" in expression


def test_cli_live_draw_rect_outline_strokes_without_fill(fake_script_fu_server):
    port, handler = fake_script_fu_server
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "draw",
            "rect",
            "--layer",
            "0",
            "--x1",
            "10",
            "--y1",
            "20",
            "--x2",
            "110",
            "--y2",
            "120",
            "--outline",
            "#ff7f50",
            "--width",
            "6",
        ],
    )

    assert result.exit_code == 0, result.output
    expression = handler.expressions[0]
    assert "gimp-edit-stroke" in expression
    assert "gimp-context-set-line-width 6" in expression
    assert "gimp-edit-fill" not in expression


def test_cli_live_filter_accepts_brightness_value_alias(fake_script_fu_server):
    port, handler = fake_script_fu_server
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "filter",
            "add",
            "brightness",
            "--layer",
            "0",
            "--param",
            "value=25",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "gimp-brightness-contrast layer 25 0" in handler.expressions[0]


def test_cli_live_filter_accepts_brightness_contrast_alias(fake_script_fu_server):
    port, handler = fake_script_fu_server
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "filter",
            "add",
            "brightness-contrast",
            "--layer",
            "0",
            "--param",
            "brightness=25",
            "--param",
            "contrast=20",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "gimp-brightness-contrast layer 25 20" in handler.expressions[0]


def test_cli_live_layer_set_supports_overlay_mode(fake_script_fu_server):
    port, handler = fake_script_fu_server
    runner = CliRunner()

    result = runner.invoke(
        gimp_cli.cli,
        [
            "--json",
            "--backend",
            "live",
            "--live-port",
            str(port),
            "layer",
            "set",
            "0",
            "mode",
            "Overlay",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "gimp-layer-set-mode layer OVERLAY-MODE" in handler.expressions[0]
