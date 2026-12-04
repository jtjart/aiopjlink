"""The search protocol (§3.2): one UDP request, any number of answers, no connection.

The mock projector listens on a port chosen by the operating system, and the searches send to it directly
instead of to a broadcast address, so nothing here leaves the machine. They also let the operating system
choose the local port (`local_port=0`) instead of 4352, so tests can run in parallel.
"""

import asyncio
import contextlib
import dataclasses
import errno
import inspect
import math
import socket
import time
import unittest
from collections.abc import AsyncGenerator
from typing import Any, Unpack, cast
from unittest import mock

import pytest

import aiopjlink2
from aiopjlink2._protocol import SEARCH_REQUEST, parse_search_response
from aiopjlink2._search import _MAX_SEARCH_RESULTS, _SearchProtocol
from aiopjlink2._udp import source_address
from mock_projector import LOCALHOST, SearchOptions, ipv6_loopback_available, search_all, unused_udp_port

MAC = "00:11:22:33:44:55"
ACKN = b"%2ACKN=00:11:22:33:44:55\r"


class UdpProjector(asyncio.DatagramProtocol):
    """A mock projector: records the datagrams it gets and answers each of them with `replies`."""

    def __init__(self, replies: tuple[bytes, ...], delay_seconds: float) -> None:
        self.replies = replies
        self.delay_seconds = delay_seconds
        self.requests: list[tuple[bytes, tuple[Any, ...]]] = []
        self.request_received = asyncio.Event()
        self.port = 0
        self._transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._transport = cast("asyncio.DatagramTransport", transport)

    def datagram_received(self, data: bytes, addr: tuple[Any, ...]) -> None:
        self.requests.append((data, addr))
        self.request_received.set()
        for reply in self.replies:
            asyncio.get_running_loop().call_later(self.delay_seconds, self._reply, reply, addr)

    def _reply(self, reply: bytes, addr: tuple[Any, ...]) -> None:
        if self._transport is not None and not self._transport.is_closing():
            self._transport.sendto(reply, addr)


@contextlib.asynccontextmanager
async def udp_projector(
    *replies: bytes,
    delay_seconds: float = 0.0,
    host: str = LOCALHOST,
) -> AsyncGenerator[UdpProjector, None]:
    """A mock projector on a free UDP port. `delay_seconds` is how long it waits before it answers."""
    protocol = UdpProjector(replies, delay_seconds)
    transport, _ = await asyncio.get_running_loop().create_datagram_endpoint(lambda: protocol, local_addr=(host, 0))
    protocol.port = transport.get_extra_info("sockname")[1]
    try:
        yield protocol
    finally:
        transport.close()


def numbered_answer(number: int) -> bytes:
    """The answer of the `number`th made-up projector: each has a MAC address of its own."""
    return f"%2ACKN=00:11:22:33:{number // 256:02x}:{number % 256:02x}\r".encode()


def search_arguments(server: UdpProjector, **overrides: Unpack[SearchOptions]) -> SearchOptions:
    """Arguments that make `search` talk to `server` only, from a port the OS chooses."""
    result = SearchOptions(
        duration_seconds=0.4,
        broadcast_address=LOCALHOST,
        port=server.port,
        local_address=LOCALHOST,
        local_port=0,
    )
    result.update(overrides)
    return result


class WireFormatTests(unittest.TestCase):
    """The datagrams are the ones in §3.2.2."""

    @staticmethod
    def test_request() -> None:
        """`%2SRCH` and CR: 25 32 53 52 43 48 0d, with no separator and no parameter."""
        assert bytes.fromhex("25 32 53 52 43 48 0d") == SEARCH_REQUEST

    @staticmethod
    def test_response() -> None:
        assert parse_search_response("%2ACKN=00:11:22:33:44:55\r") == MAC

    def test_response_is_lenient_about_case_and_line_end(self) -> None:
        """Postel's law: the MAC address comes out in lower case, and a datagram needs no CR to end it."""
        for data in ("%2ACKN=AA:BB:CC:DD:EE:FF\r", "%2ackn=aa:bb:cc:dd:ee:ff\r", "%2ACKN=aa:bb:cc:dd:ee:ff\r\n"):
            with self.subTest(data=data):
                assert parse_search_response(data) == "aa:bb:cc:dd:ee:ff"
        assert parse_search_response("%2ACKN=aa:bb:cc:dd:ee:ff") == "aa:bb:cc:dd:ee:ff"

    def test_not_a_response(self) -> None:
        for data in ("", "\r", "garbage", "%2SRCH\r", "%1ACKN=00:11:22:33:44:55\r", "%2ACKN\r"):
            with self.subTest(data=data):
                line = data.rstrip("\r\n")
                with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                    parse_search_response(data)
                assert str(err.value) == f"unexpected search response: {line}"

    def test_not_a_mac_address(self) -> None:
        for mac in (
            "",
            "ERR1",
            "00:11:22:33:44",
            "00:11:22:33:44:55:66",
            "00:11:22:33:44:5G",
            "00-11-22-33-44-55",
            " 00:11:22:33:44:55",
            "001122334455",
        ):
            with self.subTest(mac=mac):
                with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                    parse_search_response(f"%2ACKN={mac}\r")
                assert str(err.value) == "unexpected MAC address in search response"


class SourceAddressTests(unittest.TestCase):
    """The address a datagram came from is something `PJLink(address=...)` can connect to."""

    @staticmethod
    def test_ipv4() -> None:
        assert source_address(("192.168.1.20", 4352)) == "192.168.1.20"

    @staticmethod
    def test_ipv6() -> None:
        assert source_address(("2001:db8::1", 4352, 0, 0)) == "2001:db8::1"

    @staticmethod
    def test_ipv6_link_local_gets_its_interface() -> None:
        """Without the scope id, `fe80::1` does not say which network it is on."""
        assert source_address(("fe80::1", 4352, 0, 3)) == "fe80::1%3"

    @staticmethod
    def test_scope_is_not_added_twice() -> None:
        assert source_address(("fe80::1%eth0", 4352, 0, 3)) == "fe80::1%eth0"


class ResultTests(unittest.TestCase):
    @staticmethod
    def test_result_is_a_value() -> None:
        """Results compare and hash by content, so searches of several networks can be merged in a set."""
        assert aiopjlink2.SearchResult("1.2.3.4", MAC) == aiopjlink2.SearchResult("1.2.3.4", MAC)
        assert len({aiopjlink2.SearchResult("1.2.3.4", MAC), aiopjlink2.SearchResult("1.2.3.4", MAC)}) == 1
        with pytest.raises(dataclasses.FrozenInstanceError):
            aiopjlink2.SearchResult("1.2.3.4", MAC).address = "5.6.7.8"  # type: ignore[misc]

    @staticmethod
    def test_public_api() -> None:
        for name in ("search", "SearchResult"):
            assert name in aiopjlink2.__all__

    @staticmethod
    def test_defaults_follow_the_spec() -> None:
        """UDP port 4352 on both sides (Fig. 1) and 30 seconds of listening (§3.2.1)."""
        defaults = {name: p.default for name, p in inspect.signature(aiopjlink2.search).parameters.items()}
        assert defaults["port"] == 4352
        assert defaults["local_port"] == 4352
        assert math.isclose(defaults["duration_seconds"], 30.0)
        assert defaults["broadcast_address"] == "255.255.255.255"


class SearchTests(unittest.IsolatedAsyncioTestCase):
    """A search finds the projectors that answer, and only those."""

    @staticmethod
    async def test_finds_a_projector() -> None:
        async with udp_projector(ACKN) as server:
            # No local address: listens on every interface, as the default does.
            results = await search_all(**search_arguments(server, local_address=None))
        assert results == [aiopjlink2.SearchResult(LOCALHOST, MAC)]
        assert [data for data, _ in server.requests] == [SEARCH_REQUEST]

    @staticmethod
    async def test_mac_address_is_lower_case() -> None:
        async with udp_projector(b"%2ACKN=AA:BB:CC:DD:EE:FF\r") as server:
            results = await search_all(**search_arguments(server))
        assert results[0].mac_address == "aa:bb:cc:dd:ee:ff"

    @staticmethod
    async def test_several_answers_in_the_order_they_came() -> None:
        async with udp_projector(ACKN, b"%2ACKN=AA:BB:CC:DD:EE:FF\r") as server:
            results = await search_all(**search_arguments(server))
        assert [r.mac_address for r in results] == [MAC, "aa:bb:cc:dd:ee:ff"]

    @staticmethod
    async def test_repeated_answer_is_reported_once() -> None:
        async with udp_projector(ACKN, ACKN, b"%2ACKN=00:11:22:33:44:55\r") as server:
            results = await search_all(**search_arguments(server))
        assert len(results) == 1

    async def test_a_flood_of_answers_cannot_use_up_memory(self) -> None:
        """Answers with made-up MAC addresses are dropped beyond the limit: the first ones are the ones kept."""
        queue: asyncio.Queue[aiopjlink2.SearchResult] = asyncio.Queue()
        protocol = _SearchProtocol(queue)
        dropped = 5
        with self.assertLogs("aiopjlink2", level="DEBUG") as logs:
            for number in range(_MAX_SEARCH_RESULTS + dropped):
                protocol.datagram_received(numbered_answer(number), (LOCALHOST, 4352))
        assert queue.qsize() == _MAX_SEARCH_RESULTS
        assert queue.get_nowait().mac_address == "00:11:22:33:00:00"
        assert sum("dropping search response" in line for line in logs.output) == dropped

    async def test_a_repeat_is_still_a_repeat_when_the_limit_is_reached(self) -> None:
        """A projector that answered in time is not reported as dropped when it answers again."""
        queue: asyncio.Queue[aiopjlink2.SearchResult] = asyncio.Queue()
        protocol = _SearchProtocol(queue)
        for number in range(_MAX_SEARCH_RESULTS):
            protocol.datagram_received(numbered_answer(number), (LOCALHOST, 4352))
        with self.assertLogs("aiopjlink2", level="DEBUG") as logs:
            protocol.datagram_received(numbered_answer(0), (LOCALHOST, 4352))
        assert queue.qsize() == _MAX_SEARCH_RESULTS
        output = "\n".join(logs.output)
        assert "ignoring repeated search response" in output
        assert "dropping" not in output

    async def test_other_datagrams_are_ignored(self) -> None:
        """Anyone on the network can send to port 4352: that is no reason to fail."""
        junk = (b"", b"garbage", b"\xff\xfe\xfd\r", b"%2SRCH\r", b"%1ACKN=" + MAC.encode() + b"\r", b"%2ACKN=zz\r")
        async with udp_projector(*junk, ACKN) as server:
            # An exception in the protocol would not fail the search: asyncio logs it and carries on.
            with self.assertNoLogs("asyncio", level="ERROR"):
                results = await search_all(**search_arguments(server))
        assert results == [aiopjlink2.SearchResult(LOCALHOST, MAC)]

    @staticmethod
    async def test_nobody_answers() -> None:
        """The search ends after `duration_seconds`, with nothing found."""
        async with udp_projector() as server:
            start = time.monotonic()
            results = await search_all(**search_arguments(server, duration_seconds=0.3))
            elapsed = time.monotonic() - start
        assert results == []
        assert elapsed >= 0.25
        assert elapsed < 1.5

    @staticmethod
    async def test_listens_for_the_whole_duration() -> None:
        """Projectors answer after a random delay (§3.2.1): an answer in the last moments still counts."""
        async with udp_projector(ACKN, delay_seconds=0.5) as server:
            start = time.monotonic()
            results = await search_all(**search_arguments(server, duration_seconds=0.9))
            elapsed = time.monotonic() - start
        assert len(results) == 1
        assert elapsed >= 0.8

    @staticmethod
    async def test_answer_after_the_duration_is_not_waited_for() -> None:
        async with udp_projector(ACKN, delay_seconds=1.5) as server:
            start = time.monotonic()
            results = await search_all(**search_arguments(server, duration_seconds=0.3))
            elapsed = time.monotonic() - start
        assert results == []
        assert elapsed < 1.2

    @staticmethod
    async def test_local_port() -> None:
        """The request is sent from `local_port`, where the answer may be expected (Fig. 1)."""
        port = unused_udp_port()
        async with udp_projector(ACKN) as server:
            await search_all(**search_arguments(server, local_port=port))
        assert server.requests[0][1] == (LOCALHOST, port)

    @staticmethod
    async def test_several_broadcast_addresses() -> None:
        """The request goes to every address, once each."""
        async with udp_projector(ACKN) as server:
            await search_all(**search_arguments(server, broadcast_address=[LOCALHOST, "127.0.0.1"]))
        assert len(server.requests) == 1

    @unittest.skipUnless(ipv6_loopback_available(), "no IPv6 loopback")
    @staticmethod
    async def test_ipv6() -> None:
        async with udp_projector(ACKN, host="::1") as server:
            results = await search_all(**search_arguments(server, broadcast_address="::1", local_address="::1"))
        assert results == [aiopjlink2.SearchResult("::1", MAC)]


class IterTests(unittest.IsolatedAsyncioTestCase):
    """`search_iter` hands over each projector as soon as it answers, and can be stopped."""

    @staticmethod
    async def test_yields_before_the_duration_is_over() -> None:
        async with udp_projector(ACKN) as server:
            start = time.monotonic()
            async with contextlib.aclosing(aiopjlink2.search(**search_arguments(server, duration_seconds=5))) as found:
                first = await anext(found)
            elapsed = time.monotonic() - start
        assert first == aiopjlink2.SearchResult(LOCALHOST, MAC)
        assert elapsed < 2

    @staticmethod
    async def test_slow_consumer_is_left_alone_and_loses_nothing() -> None:
        """The time limit is not a timer running against the caller, and answers that came in time are kept.

        Both answers arrive at once, the consumer needs longer than the whole `duration_seconds` for each of them.
        """
        async with udp_projector(ACKN, b"%2ACKN=AA:BB:CC:DD:EE:FF\r") as server:
            found: list[str] = []
            async for result in aiopjlink2.search(**search_arguments(server, duration_seconds=0.3)):
                await asyncio.sleep(0.5)
                found.append(result.mac_address)
        assert found == [MAC, "aa:bb:cc:dd:ee:ff"]

    @staticmethod
    async def test_stopping_early_releases_the_port_at_once() -> None:
        """The next search, on the same local port, must not find it still in use."""
        port = unused_udp_port()
        async with udp_projector(ACKN) as server:
            async with contextlib.aclosing(
                aiopjlink2.search(**search_arguments(server, duration_seconds=5, local_port=port)),
            ) as found:
                async for _ in found:
                    break
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind((LOCALHOST, port))

    @staticmethod
    async def test_canceling_releases_the_port_at_once() -> None:
        port = unused_udp_port()
        async with udp_projector() as server:
            task = asyncio.create_task(search_all(**search_arguments(server, duration_seconds=5, local_port=port)))
            await asyncio.wait_for(server.request_received.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind((LOCALHOST, port))

    @staticmethod
    async def test_searches_in_a_row_on_the_same_port() -> None:
        """Back to back, as when a Home Assistant config flow searches again: the port is free every time."""
        port = unused_udp_port()
        async with udp_projector(ACKN) as server:
            for _ in range(3):
                results = await search_all(**search_arguments(server, duration_seconds=0.2, local_port=port))
                assert len(results) == 1

    @staticmethod
    async def test_nothing_happens_before_the_first_iteration() -> None:
        async with udp_projector(ACKN) as server:
            aiopjlink2.search(**search_arguments(server))
        assert server.requests == []


class SearchErrorTests(unittest.IsolatedAsyncioTestCase):
    """What goes wrong on this machine is a `PJLinkNoConnectionError`; a wrong argument is a `ValueError`."""

    @staticmethod
    async def test_local_port_in_use() -> None:
        """Two searches cannot share a local port: the second one says so."""
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind((LOCALHOST, 0))
            port = blocker.getsockname()[1]
            async with udp_projector() as server:
                with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
                    await search_all(**search_arguments(server, local_port=port))
        assert str(err.value).startswith("search failed - "), str(err.value)
        assert isinstance(err.value, aiopjlink2.PJLinkConnectionError)

    @staticmethod
    async def test_local_address_not_on_this_machine() -> None:
        async with udp_projector() as server:
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
                await search_all(**search_arguments(server, local_address="192.0.2.1"))

    @staticmethod
    async def test_nothing_can_be_sent() -> None:
        """No network: reported at once, not after `duration_seconds`."""
        unreachable = OSError(errno.ENETUNREACH, "Network is unreachable")
        async with udp_projector() as server:
            with mock.patch.object(socket.socket, "sendto", side_effect=unreachable):
                start = time.monotonic()
                with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
                    await search_all(**search_arguments(server, duration_seconds=5))
        assert time.monotonic() - start < 1
        assert "Network is unreachable" in str(err.value)

    @staticmethod
    async def test_one_address_that_cannot_be_sent_to() -> None:
        """One network being down does not stop the search of the others."""
        unreachable = "198.51.100.255"
        real_sendto = socket.socket.sendto

        def flaky_sendto(sock: socket.socket, data: bytes, addr: tuple[Any, ...]) -> int:
            if addr[0] == unreachable:
                raise OSError(errno.ENETUNREACH, "Network is unreachable")
            return real_sendto(sock, data, addr)

        async with udp_projector(ACKN) as server:
            with mock.patch.object(socket.socket, "sendto", flaky_sendto):
                results = await search_all(**search_arguments(server, broadcast_address=[unreachable, LOCALHOST]))
        assert len(results) == 1

    @staticmethod
    async def test_no_socket_can_be_made() -> None:
        """E.g. a machine without IPv6: the search cannot start, and says so like any other failure of the network."""
        async with udp_projector() as server:
            with (
                mock.patch.object(socket, "socket", side_effect=OSError(errno.EAFNOSUPPORT, "not supported")),
                pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err,
            ):
                await search_all(**search_arguments(server))
        assert str(err.value) == f"search failed - [Errno {errno.EAFNOSUPPORT}] not supported"

    @staticmethod
    async def test_socket_is_not_leaked_when_the_loop_cannot_take_it() -> None:
        """The port was bound already: whatever goes wrong next, it is given back."""
        port = unused_udp_port()
        async with udp_projector() as server:
            with (
                mock.patch.object(asyncio.BaseEventLoop, "create_datagram_endpoint", side_effect=RuntimeError("x")),
                pytest.raises(RuntimeError),
            ):
                await search_all(**search_arguments(server, local_port=port))
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind((LOCALHOST, port))

    @staticmethod
    async def test_undeliverable_datagram_is_no_error() -> None:
        """The operating system may report an earlier datagram as undeliverable (ICMP). It is no reason to stop."""
        queue: asyncio.Queue[aiopjlink2.SearchResult] = asyncio.Queue()
        _SearchProtocol(queue).error_received(ConnectionRefusedError(errno.ECONNREFUSED, "refused"))
        assert queue.empty()

    async def test_invalid_arguments(self) -> None:
        """Rejected before anything is sent."""
        cases: dict[str, SearchOptions] = {
            "duration is zero": {"duration_seconds": 0},
            "duration is negative": {"duration_seconds": -1},
            "broadcast address is not an address": {"broadcast_address": "not-an-address"},
            "broadcast address is a host name": {"broadcast_address": "localhost"},
            "broadcast address is empty": {"broadcast_address": ""},
            "no broadcast address": {"broadcast_address": []},
            "IPv4 and IPv6 mixed": {"broadcast_address": [LOCALHOST, "::1"]},
            "port is zero": {"port": 0},
            "port is too large": {"port": 65536},
            "local port is negative": {"local_port": -1},
            "local port is too large": {"local_port": 65536},
            "local address is not an address": {"local_address": "not-an-address"},
            "local address is IPv6 for an IPv4 search": {"local_address": "::1"},
        }
        async with udp_projector(ACKN) as server:
            for name, overrides in cases.items():
                with self.subTest(name), pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]
                    await search_all(**search_arguments(server, **overrides))
        assert server.requests == []
