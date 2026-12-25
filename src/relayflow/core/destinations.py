"""Shared address validation at registration and at each delivery."""

import asyncio
import re
import socket
from ipaddress import IPv6Address, ip_address

from pydantic import HttpUrl


class UnsafeDestination(Exception):
    """Destination violates the public DNS policy."""


class ResolutionUnavailable(Exception):
    """The resolver could not establish a safe result."""


def _public(address: str) -> bool:
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        return False
    if isinstance(ip, IPv6Address):
        return not (
            ip.ipv4_mapped
            or ip.sixtofour
            or ip.teredo
            or ip.scope_id
            or ip.is_site_local
        )
    return True


async def resolve(host: str) -> set[str]:
    # Absolute name avoids OS search-domain expansion.
    results = await asyncio.get_running_loop().getaddrinfo(
        host + ".", 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM
    )
    return {str(result[4][0]) for result in results}


async def check_destination(url: HttpUrl) -> str:
    host = url.host or ""
    labels = host.split(".")
    if (
        len(host) > 253
        or len(labels) < 2
        or not labels[-1].isalpha()
        or host.endswith(
            (
                ".localhost",
                ".local",
                ".internal",
                ".test",
                ".invalid",
                ".onion",
                ".home.arpa",
            )
        )
        or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in labels
        )
    ):
        raise UnsafeDestination
    try:
        async with asyncio.timeout(3):
            answers = await resolve(host)
    except socket.gaierror as exc:
        if exc.errno == socket.EAI_NONAME:
            raise UnsafeDestination from None
        raise ResolutionUnavailable from None
    except OSError:
        raise ResolutionUnavailable from None
    if not answers or not all(_public(value) for value in answers):
        raise UnsafeDestination
    # Prefer IPv4 when available and pass the selected IP to the socket.
    return min(answers, key=lambda value: (":" in value, value))
