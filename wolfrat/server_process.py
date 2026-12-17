"""Which process on this PC is the game server WolfRAT is connected to?

Every memory feature (IPs, idle kick, zones, caps, weather, wildlife, the
Patches readout) needs the server's process.  Looking for a process *named*
jointops.exe picks the wrong one when two servers run on one PC, and misses a
renamed exe.  Instead WolfRAT follows its own admin connection: Windows keeps a
table of every TCP connection with the process that owns each end (what
``netstat -ano`` prints, ``GetExtendedTcpTable``).  The row whose local end is
the server's admin port and whose remote end is our socket belongs to exactly
the server we are talking to.

No admin connection, or the server is on another PC: no process, and the
memory features say so instead of guessing.
"""
from __future__ import annotations

import ctypes
import os
import socket
import struct
import sys
import threading
from typing import Optional

_lock = threading.Lock()
# (our ip, our port, server ip, server port) of the last admin connection.
# Kept after the socket closes (map change, reconnect) - the rows simply vanish
# from the table until the next connection replaces it.
_endpoint: Optional[tuple] = None

_AF_INET = 2
_TCP_TABLE_OWNER_PID_ALL = 5
_ERROR_INSUFFICIENT_BUFFER = 122


def note_connection(sock: socket.socket) -> None:
    """Record the admin connection (called right after it connects)."""
    global _endpoint
    try:
        ours = sock.getsockname()
        theirs = sock.getpeername()
    except Exception:          # never let this break the admin connection
        return
    with _lock:
        _endpoint = (ours[0], int(ours[1]), theirs[0], int(theirs[1]))


def set_endpoint(endpoint: Optional[tuple]) -> None:
    """Tests: (our ip, our port, server ip, server port) or None."""
    global _endpoint
    with _lock:
        _endpoint = endpoint


def forget() -> None:
    """The owner pressed Disconnect, or Connect for a (possibly other)
    server: no admin connection leads anywhere now.  Every memory feature
    lets go of the server it held (review 2026-12-15, pattern 9: the
    endpoint used to be kept for good, so a Disconnect left the features
    working inside the old local server)."""
    set_endpoint(None)


def endpoint() -> Optional[tuple]:
    with _lock:
        return _endpoint


def server_end() -> Optional[tuple]:
    """(server ip, admin port) of the last admin connection, or None.

    Unlike our own end, this stays the same over a map change: the game
    closes the admin socket and WolfRAT logs in again to the same address
    and port from a new port of its own."""
    ends = endpoint()
    return (ends[2], int(ends[3])) if ends else None


def held_is_current(held_pid: Optional[int], held_end: Optional[tuple],
                    current: Optional[list]) -> bool:
    """May a memory feature keep the server process it already holds?

    ``held_pid``: the process it holds.  ``held_end``: ``server_end()`` when
    it opened that process.  ``current``: what ``server_pids()`` says now.

    - The connection leads to a process here: keep it only if it is the same.
    - It leads to none (a map change closes the admin socket, or the server
      is on another PC): keep it only while WolfRAT's admin link still points
      at the same server address and port as when the process was opened.
      A switch to a server on another PC, or a Disconnect, changes that, and
      the old local server is let go for good.

    The one rule for every reader (jo_players.LocalServerPlayers, the Weather
    tab's handle): before 2026-12-15 'no match = keep' held for ever after a
    switch to another PC (pattern 9)."""
    if current:
        return current[0] == held_pid
    return server_end() == held_end


def on_another_pc() -> bool:
    """True when the admin link points at another computer (the server's
    address is not the one our own end of the socket uses).  A loopback or
    this PC's own address counts as this PC."""
    ends = endpoint()
    if not ends:
        return False
    our_ip, _our_port, server_ip, _server_port = ends
    if server_ip == our_ip or server_ip.startswith("127."):
        return False
    return True


def tcp_rows() -> list[tuple]:
    """[(local ip, local port, remote ip, remote port, pid), ...] for IPv4 TCP."""
    return [row[1:] for row in _tcp_rows_with_state()]


_MIB_TCP_STATE_LISTEN = 2


def listening_rows() -> list[tuple]:
    """[(local ip, local port, pid), ...] for every IPv4 TCP port a program on
    this PC listens on (what the login help reads: which game server takes
    admin connections on which port)."""
    return [(lip, lport, pid) for state, lip, lport, _rip, _rport, pid
            in _tcp_rows_with_state() if state == _MIB_TCP_STATE_LISTEN]


def _tcp_rows_with_state() -> list[tuple]:
    """[(state, local ip, local port, remote ip, remote port, pid), ...]."""
    if sys.platform != "win32":
        return []
    iphlpapi = ctypes.WinDLL("iphlpapi")
    get_table = iphlpapi.GetExtendedTcpTable
    get_table.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_int,
                          ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    get_table.restype = ctypes.c_uint32
    size = ctypes.c_uint32(0)
    buffer = None
    for _ in range(5):                       # the table can grow between calls
        buffer = ctypes.create_string_buffer(size.value or 1)
        result = get_table(buffer, ctypes.byref(size), False, _AF_INET,
                           _TCP_TABLE_OWNER_PID_ALL, 0)
        if result == 0:
            break
        if result != _ERROR_INSUFFICIENT_BUFFER:
            return []
    else:
        return []
    raw = buffer.raw
    count = struct.unpack_from("<I", raw, 0)[0]
    rows = []
    for i in range(count):
        # MIB_TCPROW_OWNER_PID: state, local addr, local port, remote addr, remote port, pid
        state, laddr, lport, raddr, rport, pid = struct.unpack_from("<IIIIII", raw, 4 + i * 24)
        rows.append((int(state), socket.inet_ntoa(struct.pack("<I", laddr)),
                     socket.ntohs(lport & 0xFFFF),
                     socket.inet_ntoa(struct.pack("<I", raddr)), socket.ntohs(rport & 0xFFFF),
                     int(pid)))
    return rows


def match_server(rows: list[tuple], ends: Optional[tuple], own_pid: int) -> Optional[int]:
    """The pid owning the server end of ``ends``, or None."""
    if not ends:
        return None
    our_ip, our_port, server_ip, server_port = ends
    pids = {pid for lip, lport, rip, rport, pid in rows
            if lip == server_ip and lport == server_port and rip == our_ip and rport == our_port
            and pid != own_pid and pid != 0}
    return pids.pop() if len(pids) == 1 else None


def server_pid() -> Optional[int]:
    """The connected server's process on this PC, or None."""
    ends = endpoint()
    if not ends:
        return None
    try:
        return match_server(tcp_rows(), ends, os.getpid())
    except Exception:                          # pragma: no cover - OS oddities
        return None


def server_pids() -> list[int]:
    pid = server_pid()
    return [pid] if pid is not None else []


ANOTHER_PC = ("The server WolfRAT is connected to is on another PC, so the "
              "server-memory features are off here (weather, sky, wildlife, lag "
              "compensation, live patches, IPs, fast chat). They need WolfRAT running on "
              "the same PC as that server.")


def why_not() -> str:
    """Plain words for 'no server process' (shown in the tabs)."""
    if endpoint() is None:
        return ("Not connected to a game server yet. WolfRAT reads the server it is "
                "connected to, on this PC.")
    if on_another_pc():
        return ANOTHER_PC
    return ("The game server on this PC is not running right now (or the connection "
            "just dropped for a map change). Server-memory features come back when "
            "WolfRAT is connected to it again.")
