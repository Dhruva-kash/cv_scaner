"""Port selection and the launcher's readiness check.

The failure these guard against: another program already on the port, so the
browser shows that program's {"detail":"Not Found"} instead of Local ATS.
"""
from __future__ import annotations

import http.server
import json
import os
import socket
import threading
from types import SimpleNamespace

import pytest

import launcher
from backend.core.ports import browse_url, reserve_port

APP_NAME = "Local ATS - AI CV Screening"


def _listener(host: str) -> socket.socket:
    sock = socket.socket()
    sock.bind((host, 0))
    sock.listen()
    return sock


def _json_server(api_payload: dict | None) -> tuple[http.server.HTTPServer, str]:
    """A tiny HTTP server. ``None`` behaves like another FastAPI app: 404 everywhere."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server naming
            found = api_payload is not None and self.path == "/api"
            body = json.dumps(api_payload if found else {"detail": "Not Found"}).encode()
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _stop(server: http.server.HTTPServer) -> None:
    server.shutdown()
    server.server_close()


def test_free_preferred_port_is_used_and_stays_bound():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free = probe.getsockname()[1]

    reservation = reserve_port("127.0.0.1", free)
    try:
        assert reservation.port == free
        assert not reservation.moved
        assert reservation.sock.getsockname() == ("127.0.0.1", free)
    finally:
        reservation.sock.close()


@pytest.mark.parametrize("other_host", ["127.0.0.1", "0.0.0.0"])
def test_port_another_program_listens_on_is_skipped(other_host):
    # 0.0.0.0 is the case a bind probe misses on Windows: binding 127.0.0.1
    # still succeeds, but the browser's request reaches the other program.
    other = _listener(other_host)
    busy = other.getsockname()[1]
    try:
        reservation = reserve_port("127.0.0.1", busy)
        try:
            assert reservation.moved
            assert reservation.port != busy
            owner = reservation.preferred_owner
            assert owner is None or f"PID {os.getpid()}" in owner
        finally:
            reservation.sock.close()
    finally:
        other.close()


def test_falls_back_to_any_free_port_when_every_attempt_is_taken():
    other = _listener("127.0.0.1")
    busy = other.getsockname()[1]
    try:
        reservation = reserve_port("127.0.0.1", busy, attempts=1)
        try:
            assert reservation.port not in (0, busy)
        finally:
            reservation.sock.close()
    finally:
        other.close()


@pytest.mark.parametrize(
    "host, expected",
    [
        ("127.0.0.1", "http://127.0.0.1:8742"),
        ("0.0.0.0", "http://127.0.0.1:8742"),
        ("localhost", "http://127.0.0.1:8742"),
        ("::", "http://[::1]:8742"),
        ("192.168.1.20", "http://192.168.1.20:8742"),
    ],
)
def test_browse_url_is_reachable_from_this_machine(host, expected):
    assert browse_url(host, 8742) == expected


def test_readiness_check_tells_local_ats_from_another_program():
    ours, ours_url = _json_server({"app": APP_NAME})
    other, other_url = _json_server(None)
    try:
        assert launcher._is_local_ats(ours_url, APP_NAME)
        assert not launcher._is_local_ats(other_url, APP_NAME)
    finally:
        _stop(ours)
        _stop(other)


def test_another_program_on_the_port_is_never_taken_for_local_ats(tmp_path, monkeypatch):
    # The original fault: the port accepted connections, so the browser opened
    # on whichever program held it.
    other, other_url = _json_server(None)
    monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))
    try:
        assert launcher._running_instance(APP_NAME, other_url) is None
        alive = SimpleNamespace(poll=lambda: None)
        assert launcher._wait_for_server(alive, other_url, APP_NAME, timeout=0.6) is None
    finally:
        _stop(other)


def test_the_starter_waits_for_the_server_it_started(tmp_path, monkeypatch):
    ours, url = _json_server({"app": APP_NAME})
    monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))
    try:
        # A server process that died takes the wait with it, however healthy the
        # port looks: the browser must not open on somebody else's page.
        dead = SimpleNamespace(poll=lambda: 1)
        assert launcher._wait_for_server(dead, url, APP_NAME, timeout=5) is None

        alive = SimpleNamespace(poll=lambda: None)
        assert launcher._wait_for_server(alive, url, APP_NAME, timeout=5) == url
    finally:
        _stop(ours)


def test_a_second_start_finds_the_one_already_running(tmp_path, monkeypatch):
    """Double-clicking after closing the window must not start a rival server."""
    ours, url = _json_server({"app": APP_NAME})
    monkeypatch.setattr(launcher, "_project_root", lambda: str(tmp_path))
    try:
        launcher._write_runtime(url, 8742)
        assert launcher._running_instance(APP_NAME) == url

        # A file left behind by a server that is gone claims nothing.
        _stop(ours)
        assert launcher._running_instance(APP_NAME) is None
    finally:
        _stop(ours)
