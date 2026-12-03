"""Searching the network for projectors (§3.2 SRCH, ACKN).

The search protocol is connectionless: the controller broadcasts one UDP datagram (`%2SRCH`) to port 4352 and
every projector that hears it answers, after a random delay of 0 to 10 seconds, with a datagram that holds its
MAC address (`%2ACKN=xx:xx:xx:xx:xx:xx`). The controller listens for 30 seconds (§3.2.1) and then connects to
the projectors it found, by the address the answer came from. No authentication is involved (§6), and since it
is UDP either datagram can get lost, so a projector that does not show up is not necessarily absent.

Nothing here uses `PJLink`: there is no connection, no password and no per-command answer, so the search
has a socket of its own. Everything a stranger on the network might send to port 4352 is ignored, not raised.
"""

import asyncio
import contextlib
import dataclasses
import socket
from collections.abc import AsyncGenerator, Sequence
from typing import Any

from ._debug import LOGGER
from ._protocol import SEARCH_REQUEST, parse_search_response
from ._udp import MAX_PORT_NUMBER, PJLINK_UDP_PORT, open_endpoint, resolve_address, source_address
from .exceptions import PJLinkNoConnectionError, PJLinkProtocolError

DEFAULT_SEARCH_DURATION_SECONDS = 30.0
"""How long the controller listens for answers (§3.2.1, step 2), in seconds."""

DEFAULT_BROADCAST_ADDRESS = "255.255.255.255"
"""The IPv4 limited broadcast address: it goes out of the interface the operating system picks."""

# The port is open to the whole network and nothing authenticates the sender, so a flood of answers with made-up
# addresses or MAC addresses must not use up memory. Every answer that is passed on is also remembered, to report it
# only once, so this one limit bounds both what is remembered and what is waiting to be taken. Answers beyond it are
# dropped: a real network has far fewer projectors.
_MAX_SEARCH_RESULTS = 1024


@dataclasses.dataclass(frozen=True, slots=True)
class SearchResult:
    """A projector that answered a search (§3.2.2)."""

    address: str
    """The IP address the answer came from. It can be used as it is for `PJLink(address=...)`."""

    mac_address: str
    """The MAC address the projector reported, in lower case: `aa:bb:cc:dd:ee:ff`."""


class _SearchProtocol(asyncio.DatagramProtocol):
    """Collects the search responses that arrive on the socket."""

    def __init__(self, results_queue: asyncio.Queue[SearchResult]) -> None:
        self._results_queue = results_queue
        self._already_reported: set[SearchResult] = set()

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        sender_address = source_address(addr)
        try:
            mac_address = parse_search_response(data.decode("ascii", errors="replace"))
        except PJLinkProtocolError as err:
            # Includes our own request when the network loops a broadcast back to us.
            LOGGER.debug("ignoring datagram from %s: %s", sender_address, err)
            return

        result = SearchResult(sender_address, mac_address)
        if result in self._already_reported:
            LOGGER.debug("ignoring repeated search response from %s", sender_address)
            return
        if len(self._already_reported) >= _MAX_SEARCH_RESULTS:
            LOGGER.debug("dropping search response from %s: too many projectors have answered", sender_address)
            return
        self._already_reported.add(result)
        LOGGER.debug("search response from %s", sender_address)
        self._results_queue.put_nowait(result)

    def error_received(self, exc: Exception) -> None:  # ruff: ignore[no-self-use] @override
        LOGGER.debug("search datagram error: %s", exc)


def _resolve_targets(
    broadcast_address: str | Sequence[str],
    port: int,
) -> tuple[socket.AddressFamily, list[tuple[Any, ...]]]:
    """Resolve the search targets and their common address family.

    Returns:
        The common address family and resolved target socket addresses.

    Raises:
        ValueError: No targets were supplied, a target is invalid, or targets use mixed address families.
    """
    addresses = [broadcast_address] if isinstance(broadcast_address, str) else list(broadcast_address)
    if not addresses:
        msg = "at least one broadcast address is required"
        raise ValueError(msg)
    resolved = [resolve_address(address, port, "broadcast_address") for address in addresses]
    families = {family for family, _ in resolved}
    if len(families) != 1:
        msg = "broadcast_address must not mix IPv4 and IPv6 addresses"
        raise ValueError(msg)
    return families.pop(), list(dict.fromkeys(sockaddr for _, sockaddr in resolved))


def _resolve_local(local_address: str | None, local_port: int, family: socket.AddressFamily) -> tuple[Any, ...]:
    """Resolve the local socket address to bind.

    Returns:
        The wildcard address for `family`, or the resolved `local_address`.

    Raises:
        ValueError: `local_address` is invalid or uses a different address family from `family`.
    """
    if local_address is None:
        return ("0.0.0.0" if family == socket.AF_INET else "::", local_port)
    local_family, sockaddr = resolve_address(local_address, local_port, "local_address")
    if local_family != family:
        msg = "local_address must be of the same IP version as broadcast_address"
        raise ValueError(msg)
    return sockaddr


def _send_requests(udp_socket: socket.socket, targets: list[tuple[Any, ...]]) -> None:
    """Send the search start instruction to every target. Fails only if none of them could be sent to.

    The datagram is sent on the socket itself rather than through the asyncio transport, because the transport
    reports a failed send to the protocol later, where the caller of the search can no longer see it.

    Raises:
        PJLinkNoConnectionError: None of the search datagrams could be sent.
    """
    send_errors: list[OSError] = []
    for target_sockaddr in targets:
        LOGGER.debug("sending search request to %s", target_sockaddr[0])
        try:
            udp_socket.sendto(SEARCH_REQUEST, target_sockaddr)
        except OSError as err:
            LOGGER.debug("could not send search request to %s: %s", target_sockaddr[0], err)
            send_errors.append(err)
    if len(send_errors) == len(targets):
        msg = f"search failed - {send_errors[0]}"
        raise PJLinkNoConnectionError(msg) from send_errors[0]


async def _next_result(answers: asyncio.Queue[SearchResult], deadline: float) -> SearchResult | None:
    """Wait for the next answer until `deadline`, an event-loop time and not a duration.

    A queued answer is returned even if the caller resumes after the deadline.

    Returns:
        The next search result, or None if the deadline expires first.
    """
    if not answers.empty():
        return answers.get_nowait()
    try:
        async with asyncio.timeout_at(deadline):
            return await answers.get()
    except TimeoutError:
        return None


async def search(
    *,
    duration_seconds: float = DEFAULT_SEARCH_DURATION_SECONDS,
    broadcast_address: str | Sequence[str] = DEFAULT_BROADCAST_ADDRESS,
    port: int = PJLINK_UDP_PORT,
    local_address: str | None = None,
    local_port: int = PJLINK_UDP_PORT,
) -> AsyncGenerator[SearchResult, None]:
    """Search for projectors and yield each one as soon as it answers (§3.2).

    Sends the search start instruction, then listens for `duration_seconds`. Repeated responses are yielded once;
    other datagrams are ignored. Nothing authenticates the sender, so after 1024 different responses the rest
    are dropped (and logged at DEBUG): a flood of made-up responses cannot fill the memory.

    To wait for all of them, iterate to the end: `[found async for found in search()]`
    To stop early, leave the loop and close the generator, so the socket is released at once::

        async with contextlib.aclosing(search()) as results:
            async for result in results:
                if result.mac_address == wanted:
                    break

    Args:
        duration_seconds: How long to listen. The spec says 30. Projectors answer after a random delay of
            up to 10 seconds, so a shorter time than about 11 may miss some of them.
        broadcast_address: Where to send the search: the broadcast address of the network
            (e.g. `192.168.0.255`, which is `255.255.255.255` on the network 192.168.0.0/24), `ff02::1` for IPv6
            (give the interface as `ff02::1%eth0` when the machine has several), or a list of them to search
            several networks at once (all IPv4 or all IPv6). The default, `255.255.255.255`, only reaches the
            network the operating system chooses, so name the networks on a machine that has more than one.
            The address of a single projector works as well. Host names are not accepted.
        port: The UDP port the projectors listen on. This is 4352 (§3.2).
        local_address: The address of the local interface to send from and listen on. Default: all of them.
        local_port: The local UDP port to send from and listen on. The projector may answer the port the
            request came from or port 4352 (Fig. 1 of the spec leaves that open), and 4352 is right for both,
            so that is the default. It means that only one search can run per local address at a time:
            a second one fails with `PJLinkNoConnectionError`. 0 lets the operating system choose a port,
            which only suits projectors that answer the port the request came from.

    Yields:
        SearchResult: in the order the projectors answered.

    Raises:
        ValueError: An argument is not valid (raised when the iteration starts, before anything is sent).
        PJLinkNoConnectionError: The socket could not be opened or bound (e.g. the local port is in use), or the
            search start instruction could not be sent at all (e.g. there is no network).
    """
    if duration_seconds <= 0:
        msg = "duration_seconds must be positive"
        raise ValueError(msg)
    if not 0 < port <= MAX_PORT_NUMBER:
        msg = "port must be between 1 and 65535"
        raise ValueError(msg)
    if not 0 <= local_port <= MAX_PORT_NUMBER:
        msg = "local_port must be between 0 and 65535"
        raise ValueError(msg)
    family, targets = _resolve_targets(broadcast_address, port)
    local_sockaddr = _resolve_local(local_address, local_port, family)

    loop = asyncio.get_running_loop()
    answers: asyncio.Queue[SearchResult] = asyncio.Queue()
    stack = contextlib.AsyncExitStack()
    try:
        udp_socket = await stack.enter_async_context(
            open_endpoint(_SearchProtocol(answers), family, local_sockaddr, enable_broadcast=True, purpose="search"),
        )
        _send_requests(udp_socket, targets)
        deadline = loop.time() + duration_seconds
        while (result := await _next_result(answers, deadline)) is not None:
            yield result
    finally:
        await stack.aclose()
