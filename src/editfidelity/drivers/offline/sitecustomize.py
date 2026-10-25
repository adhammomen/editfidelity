"""Refuse network use in every Python process a driver starts.

The runner puts this directory first on ``PYTHONPATH``, so Python imports this module at start-up
in the driver and in any Python subprocess it runs. A name lookup, reverse lookup, connection or
datagram to anything other than loopback or a Unix socket ends the process with exit code 3 and a
message on stderr, so a tool release that starts fetching at import fails the run instead of
passing unnoticed. A host is local only if it is ``localhost`` or an IP address literal that is
loopback or unspecified; any other name is refused before it reaches the resolver.
"""

import _socket
import ipaddress
import os
import socket

EXIT_CODE = 3
# Families that never leave the machine: Unix sockets and, where it exists, kernel netlink.
_LOCAL_FAMILIES = {socket.AF_UNIX, getattr(socket, "AF_NETLINK", socket.AF_UNIX)}

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_sendto = socket.socket.sendto
_sendmsg = socket.socket.sendmsg
_create_connection = socket.create_connection


def _refuse(what: str) -> None:
    # File descriptor 2, not sys.stderr: drivers redirect sys.stderr while a tool runs.
    os.write(2, f"editfidelity: network use refused: {what}\n".encode())
    os._exit(EXIT_CODE)


def _is_local(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def _check_address(sock: socket.socket, address: object, what: str) -> None:
    if sock.family in _LOCAL_FAMILIES:
        return
    host = address[0] if isinstance(address, tuple) and address else address
    if not _is_local(host):
        _refuse(f"{what} {address!r}")


def connect(self: socket.socket, address: object) -> None:
    _check_address(self, address, "connect to")
    _connect(self, address)  # type: ignore[arg-type]


def connect_ex(self: socket.socket, address: object) -> int:
    _check_address(self, address, "connect to")
    return _connect_ex(self, address)  # type: ignore[arg-type]


def sendto(self: socket.socket, data: object, *args: object) -> int:
    # sendto(data, address) or sendto(data, flags, address)
    _check_address(self, args[-1] if args else None, "datagram to")
    return _sendto(self, data, *args)  # type: ignore[arg-type,call-overload,no-any-return]


def sendmsg(self: socket.socket, buffers: object, *args: object) -> int:
    # sendmsg(buffers[, ancdata[, flags[, address]]]); without an address the socket is connected.
    if len(args) >= 3 and args[2] is not None:
        _check_address(self, args[2], "datagram to")
    return _sendmsg(self, buffers, *args)  # type: ignore[arg-type]


def create_connection(address: object, *args: object, **kwargs: object) -> socket.socket:
    host = address[0] if isinstance(address, tuple) and address else address
    if not _is_local(host):
        # A name is resolved before anything connects, so report it as the lookup it starts with.
        try:
            ipaddress.ip_address(host)  # type: ignore[arg-type]
        except ValueError:
            _refuse(f"lookup of {host!r}")
        _refuse(f"connect to {address!r}")
    return _create_connection(address, *args, **kwargs)  # type: ignore[arg-type]


# Resolver entry points, and what refusing each one is called in the message.
_LOOKUPS = {
    "getaddrinfo": "lookup of",
    "gethostbyname": "lookup of",
    "gethostbyname_ex": "lookup of",
    "gethostbyaddr": "reverse lookup of",
    "getnameinfo": "reverse lookup of",
}


def _guard_lookup(module: object, name: str) -> None:
    """Replace ``module.name`` with a version that refuses a non-local host.

    ``getaddrinfo(None, port)`` asks for the local passive address, so ``None`` is allowed there.
    """
    original = getattr(module, name)

    def guarded(host: object, *args: object, **kwargs: object) -> object:
        target = host[0] if name == "getnameinfo" and isinstance(host, tuple) else host
        if not (name == "getaddrinfo" and target is None) and not _is_local(target):
            _refuse(f"{_LOOKUPS[name]} {target!r}")
        return original(host, *args, **kwargs)

    guarded.__name__ = name
    setattr(module, name, guarded)


# Both the public module and the C module it re-exports, so neither name is a way around.
for _module in (socket, _socket):
    for _name in _LOOKUPS:
        _guard_lookup(_module, _name)

socket.socket.connect = connect  # type: ignore[method-assign]
socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
socket.socket.sendto = sendto  # type: ignore[assignment]
socket.socket.sendmsg = sendmsg  # type: ignore[assignment]
socket.create_connection = create_connection  # type: ignore[assignment]
