"""Claiming the port the application is served on.

A port collision is the usual reason a user sees another program's page instead
of this one: vLLM, ChromaDB, Docker containers and most FastAPI tools default to
8000, and their ``{"detail":"Not Found"}`` reads like a fault in this
application. Two details make a plain bind probe unreliable on Windows:

- A program listening on 0.0.0.0 does not stop a bind to 127.0.0.1, yet the
  browser's request to 127.0.0.1 reaches that program. So a port also counts as
  taken when something already answers on it.
- Checking a port and binding it later leaves a gap. The socket bound here is
  handed straight to uvicorn instead of being closed and bound again.
"""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass

MAX_PORT = 65535

# Hosts a browser on this machine reaches through the IPv4 loopback address.
_IPV4_LOOPBACK_ALIASES = {"", "0.0.0.0", "localhost", "127.0.0.1"}


@dataclass
class PortReservation:
    """A bound, not yet listening, socket and the port it holds."""

    sock: socket.socket
    port: int
    preferred_port: int
    # The program holding the preferred port, when it was taken and the OS says who.
    preferred_owner: str | None = None

    @property
    def moved(self) -> bool:
        return bool(self.preferred_port) and self.port != self.preferred_port


def browse_host(host: str) -> str:
    """Address a browser on this machine uses to reach a server bound to ``host``."""
    if ":" in host:
        return "::1" if host == "::" else host
    return "127.0.0.1" if host in _IPV4_LOOPBACK_ALIASES else host


def browse_url(host: str, port: int) -> str:
    address = browse_host(host)
    return f"http://[{address}]:{port}" if ":" in address else f"http://{address}:{port}"


def _answers(host: str, port: int, timeout: float = 0.3) -> bool:
    """True when something already accepts connections on the port."""
    try:
        with socket.create_connection((browse_host(host), port), timeout=timeout):
            return True
    except OSError:
        return False


def _bind(host: str, port: int) -> socket.socket:
    """Bind the way uvicorn's own asyncio server would."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if os.name == "posix":
            # Lets a restart reuse the port while old connections sit in TIME_WAIT.
            # Windows needs no option for that, and there SO_REUSEADDR would
            # allow binding over a live listener.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6 and hasattr(socket, "IPPROTO_IPV6"):
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    return sock


def port_owner(port: int) -> str | None:
    """Name the program listening on ``port``, when the OS allows it."""
    try:
        import psutil

        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port and conn.pid:
                try:
                    return f"{psutil.Process(conn.pid).name()} (PID {conn.pid})"
                except psutil.Error:
                    return f"PID {conn.pid}"
    except Exception:  # noqa: BLE001 - naming the program is a courtesy, never a failure
        return None
    return None


def reserve_port(host: str, preferred: int, attempts: int = 20) -> PortReservation:
    """Bind the first free port from ``preferred`` upwards, else any free port.

    The socket comes back bound but not listening. Pass it to
    ``uvicorn.Server.run(sockets=[...])`` so the port checked is the port served.
    """
    if not 0 < preferred <= MAX_PORT:
        preferred = 0
    candidates = list(range(preferred, min(preferred + attempts, MAX_PORT + 1))) if preferred else []
    for port in candidates + [0]:
        if port and _answers(host, port):
            continue
        try:
            sock = _bind(host, port)
        except OSError:
            continue
        reservation = PortReservation(sock=sock, port=sock.getsockname()[1], preferred_port=preferred)
        if reservation.moved:
            reservation.preferred_owner = port_owner(preferred)
        return reservation
    raise RuntimeError(
        f"Could not bind any port on {host}. Check that APP_HOST in .env is an address of this machine."
    )
