"""The status notification protocol (§3.3): the projector sends UDP datagrams, the controller only listens.

The listener is given a free local port (`local_port`) instead of 4352, so tests neither collide with a real
PJLink service nor with each other, and can run in parallel. A datagram is sent to it from a plain UDP socket.
"""

import asyncio
import contextlib
import dataclasses
import errno
import socket
import unittest
from collections.abc import AsyncGenerator
from typing import TypedDict, Unpack
from unittest import mock

import pytest

import aiopjlink2
from aiopjlink2 import (
    ErrorsChanged,
    InputChanged,
    LinkUp,
    Notification,
    PowerChanged,
    listen_notifications,
)
from aiopjlink2._notify import _MAX_PENDING_NOTIFICATIONS, _NotificationProtocol, parse_event
from aiopjlink2._protocol import parse_mac_address, split_notification
from mock_projector import LOCALHOST, ipv6_loopback_available, search_all, unused_udp_port

MAC = "00:11:22:33:44:55"
MAX_WAIT_SECONDS = 2.0
"""The most a test waits for a notification that is expected to arrive."""
LISTENER_START_TIMEOUT_SECONDS = 10.0
"""The most a test waits for the listener to bind its socket."""

ALL_OK = dict.fromkeys(aiopjlink2.Errors.Category, aiopjlink2.Errors.Level.OK)


class ListenerOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by `listen_notifications`."""

    local_address: str | None
    local_port: int


def send_datagram(port: int, datagram: bytes, *, host: str = LOCALHOST) -> None:
    """Send one datagram to `host`, as a projector would."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.sendto(datagram, (host, port))


def listener_arguments(port: int, **overrides: Unpack[ListenerOptions]) -> ListenerOptions:
    """Arguments that make the listener listen on `port` of the loopback interface only."""
    result: ListenerOptions = {"local_address": LOCALHOST, "local_port": port}
    result.update(overrides)
    return result


async def wait_until_bound(port: int, host: str = LOCALHOST) -> None:
    """Wait until a listener owns `port`, rather than assuming it started after a fixed delay."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    async with asyncio.timeout(LISTENER_START_TIMEOUT_SECONDS):
        while True:
            with socket.socket(family, socket.SOCK_DGRAM) as sock:
                try:
                    sock.bind((host, port))
                except OSError:
                    return
            await asyncio.sleep(0.01)


async def take_notifications(notifications: AsyncGenerator[Notification, None], count: int) -> list[Notification]:
    """The next `count` notifications, but never wait for longer than `MAX_WAIT_SECONDS` for them."""
    async with asyncio.timeout(MAX_WAIT_SECONDS):
        return [await anext(notifications) for _ in range(count)]


async def start_listening(**arguments: Unpack[ListenerOptions]) -> None:
    """Start a listener and wait for its first notification, for tests that expect starting it to fail.

    If it starts after all, nothing is ever sent to it: the test then fails after `MAX_WAIT_SECONDS` instead of
    waiting forever.
    """
    async with contextlib.aclosing(listen_notifications(**arguments)) as found, asyncio.timeout(MAX_WAIT_SECONDS):
        await anext(found)


async def listen_and_send(
    port: int,
    *datagrams: bytes,
    count: int,
    **overrides: Unpack[ListenerOptions],
) -> list[Notification]:
    """Listen on `port`, send the datagrams to the address listened on, and return the first `count` notifications."""
    async with contextlib.aclosing(listen_notifications(**listener_arguments(port, **overrides))) as found:
        pending = asyncio.ensure_future(take_notifications(found, count))
        local_address = overrides.get("local_address", LOCALHOST)
        bind_address = local_address if local_address is not None else "0.0.0.0"
        await wait_until_bound(port, bind_address)
        for datagram in datagrams:
            send_datagram(port, datagram, host=local_address or LOCALHOST)
        return await pending


class WireFormatTests(unittest.TestCase):
    """The datagrams are the ones in §3.3.2."""

    @staticmethod
    def test_split() -> None:
        assert split_notification("%2POWR=1\r") == ("POWR", "1")
        assert split_notification("%2ERST=000000\r") == ("ERST", "000000")

    def test_split_is_lenient_about_case_and_line_end(self) -> None:
        """Postel's law, as for the search response: a datagram needs no CR to end it."""
        for data in ("%2powr=1\r", "%2POWR=1", "%2POWR=1\r\n"):
            with self.subTest(data=data):
                assert split_notification(data) == ("POWR", "1")

    @staticmethod
    def test_empty_parameter() -> None:
        with pytest.raises(aiopjlink2.PJLinkProtocolError):
            split_notification("%2POWR=\r")

    def test_not_a_notification(self) -> None:
        # The search start instruction and a Class 1 line are not notifications either.
        for data in ("", "\r", "garbage", "%2SRCH\r", "%1POWR=1\r", "%2POWR 1\r", "%2POW=1\r", "2POWR=1\r"):
            with self.subTest(data=data):
                line = data.rstrip("\r\n")
                with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                    split_notification(data)
                assert str(err.value) == f"unexpected status notification: {line}"

    def test_mac_address(self) -> None:
        assert parse_mac_address("AA:BB:CC:DD:EE:FF") == "aa:bb:cc:dd:ee:ff"
        for text in ("", "00:11:22:33:44", "00-11-22-33-44-55", "001122334455", "00:11:22:33:44:5G"):
            with self.subTest(text=text):
                assert parse_mac_address(text) is None


class ParseEventTests(unittest.TestCase):
    """Every notification in §3.3.2 becomes an event, and nothing else does."""

    @staticmethod
    def test_link_up() -> None:
        assert parse_event(f"%2LKUP={MAC}\r") == LinkUp(MAC)
        assert parse_event("%2lkup=AA:BB:CC:DD:EE:FF\r") == LinkUp("aa:bb:cc:dd:ee:ff")

    @staticmethod
    def test_errors() -> None:
        assert parse_event("%2ERST=000000\r") == ErrorsChanged(ALL_OK)
        event = parse_event("%2ERST=101020\r")
        assert event == ErrorsChanged(
            {
                aiopjlink2.Errors.Category.FAN: aiopjlink2.Errors.Level.WARN,
                aiopjlink2.Errors.Category.LAMP: aiopjlink2.Errors.Level.OK,
                aiopjlink2.Errors.Category.TEMP: aiopjlink2.Errors.Level.WARN,
                aiopjlink2.Errors.Category.COVER: aiopjlink2.Errors.Level.OK,
                aiopjlink2.Errors.Category.FILTER: aiopjlink2.Errors.Level.ERROR,
                aiopjlink2.Errors.Category.OTHER: aiopjlink2.Errors.Level.OK,
            },
        )

    @staticmethod
    def test_power() -> None:
        assert parse_event("%2POWR=1\r") == PowerChanged(powered_on=True)
        assert parse_event("%2POWR=0\r") == PowerChanged(powered_on=False)

    @staticmethod
    def test_input() -> None:
        assert parse_event("%2INPT=31\r") == InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "1")
        # Class 2 indexes go up to Z (§3.3.2: "11 to 6Z").
        assert parse_event("%2INPT=6Z\r") == InputChanged(aiopjlink2.Sources.Mode.INTERNAL, "Z")
        # As for the answer to a query, a lower case letter is read as the upper case one.
        assert parse_event("%2INPT=3a\r") == InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "A")

    def test_invalid_protocol(self) -> None:
        """Not what a projector would send: `PJLinkProtocolError`."""
        for data in ("%2LKUP=nonsense\r", "%2LKUP=\r", "%2LKUP=00:11:22:33:44\r", "%2ACKN=" + MAC + "\r", "%2XXXX=1\r"):
            with self.subTest(data=data), pytest.raises(aiopjlink2.PJLinkProtocolError):
                parse_event(data)

    def test_invalid_value(self) -> None:
        """A notification, but with a value that does not exist: `PJLinkUnexpectedValueError`."""
        cases = {
            "%2POWR=2\r": "unexpected power status notification",  # Cooling is not a notifiable state.
            "%2POWR=OK\r": "unexpected power status notification",
            "%2ERST=00000\r": "unexpected number of error types reported",
            "%2ERST=0000000\r": "unexpected number of error types reported",
            "%2ERST=003000\r": "unknown error level",
            "%2INPT=3\r": "expected 2 INPT response characters",
            "%2INPT=311\r": "expected 2 INPT response characters",
            "%2INPT=91\r": "unexpected input source mode",
            "%2INPT=30\r": "unexpected input source index",
            "%2INPT=3-\r": "unexpected input source index",
        }
        for data, message in cases.items():
            with self.subTest(data=data):
                with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    parse_event(data)
                assert str(err.value) == message

    @staticmethod
    def test_events_are_values() -> None:
        assert PowerChanged(powered_on=True) == PowerChanged(powered_on=True)
        assert PowerChanged(powered_on=True) != PowerChanged(powered_on=False)
        with pytest.raises(dataclasses.FrozenInstanceError):
            LinkUp(MAC).mac_address = "aa:bb:cc:dd:ee:ff"  # type: ignore[misc]

    @staticmethod
    def test_public_api() -> None:
        for name in (
            "listen_notifications",
            "Notification",
            "NotificationEvent",
            "LinkUp",
            "ErrorsChanged",
            "PowerChanged",
            "InputChanged",
        ):
            assert name in aiopjlink2.__all__


class ListenTests(unittest.IsolatedAsyncioTestCase):
    """The listener yields what projectors send, and only that."""

    @staticmethod
    async def test_every_kind_of_notification() -> None:
        port = unused_udp_port()
        found = await listen_and_send(
            port,
            f"%2LKUP={MAC}\r".encode(),
            b"%2ERST=000000\r",
            b"%2POWR=1\r",
            b"%2INPT=32\r",
            count=4,
        )
        assert found == [
            Notification(LOCALHOST, LinkUp(MAC)),
            Notification(LOCALHOST, ErrorsChanged(ALL_OK)),
            Notification(LOCALHOST, PowerChanged(powered_on=True)),
            Notification(LOCALHOST, InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "2")),
        ]

    @staticmethod
    async def test_listens_on_every_interface_by_default() -> None:
        port = unused_udp_port()
        found = await listen_and_send(port, b"%2POWR=0\r", count=1, local_address=None)
        assert found == [Notification(LOCALHOST, PowerChanged(powered_on=False))]

    @staticmethod
    async def test_repeated_notification_is_reported_every_time() -> None:
        """Unlike a search answer, a repeat can be a real second change (on, off, on): nothing is merged."""
        port = unused_udp_port()
        found = await listen_and_send(port, b"%2POWR=1\r", b"%2POWR=1\r", count=2)
        assert len(found) == 2

    @staticmethod
    async def test_lenient_notifications() -> None:
        port = unused_udp_port()
        found = await listen_and_send(port, b"%2powr=1", b"%2INPT=31\r\n", count=2)
        assert [n.event for n in found] == [
            PowerChanged(powered_on=True),
            InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "1"),
        ]

    async def test_other_datagrams_are_ignored(self) -> None:
        """Anyone on the network can send to port 4352, and the search protocol uses it as well."""
        junk = (
            b"",
            b"garbage",
            b"\xff\xfe\xfd\r",
            b"%2SRCH\r",  # The search start instruction (e.g. a broadcast looped back).
            f"%2ACKN={MAC}\r".encode(),  # A search response.
            b"%1POWR=1\r",  # Class 1 has no notifications.
            b"%2POWR=2\r",  # A notification with a value that does not exist.
            b"%2ERST=3\r",
            b"%2LKUP=zz\r",
            b"%2XXXX=1\r",
        )
        port = unused_udp_port()
        # An exception in the protocol would not fail the listener: asyncio logs it and carries on.
        with self.assertNoLogs("asyncio", level="ERROR"):
            found = await listen_and_send(port, *junk, b"%2POWR=1\r", count=1)
        assert found == [Notification(LOCALHOST, PowerChanged(powered_on=True))]

    async def test_what_is_ignored_is_logged(self) -> None:
        """So that it can be seen what the projector sends."""
        port = unused_udp_port()
        with self.assertLogs("aiopjlink2", level="DEBUG") as logs:
            await listen_and_send(port, b"%2POWR=2\r", b"%2POWR=1\r", count=1)
        output = "\n".join(logs.output)
        assert "ignoring datagram from 127.0.0.1: unexpected power status notification" in output
        assert "status notification from 127.0.0.1: PowerChanged(powered_on=True)" in output

    async def test_a_slow_consumer_cannot_use_up_memory(self) -> None:
        """When more are waiting than the queue holds, the newest are dropped: the oldest are the ones kept."""
        queue: asyncio.Queue[Notification] = asyncio.Queue(2)
        protocol = _NotificationProtocol(queue)
        with self.assertLogs("aiopjlink2", level="DEBUG") as logs:
            for index in "1234":
                protocol.datagram_received(f"%2INPT=3{index}\r".encode(), (LOCALHOST, 4352))
        assert [queue.get_nowait().event for _ in range(2)] == [
            InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "1"),
            InputChanged(aiopjlink2.Sources.Mode.DIGITAL, "2"),
        ]
        assert queue.empty()
        assert sum("dropping status notification" in line for line in logs.output) == 2

        # Taking some makes room again.
        protocol.datagram_received(b"%2POWR=1\r", (LOCALHOST, 4352))
        assert queue.get_nowait().event == PowerChanged(powered_on=True)

    @staticmethod
    async def test_the_listener_bounds_its_queue() -> None:
        """What keeps a flood on the open port from filling memory is that the listener's queue has a limit."""
        port = unused_udp_port()
        with mock.patch("aiopjlink2._notify.asyncio.Queue", wraps=asyncio.Queue) as queue_class:
            await listen_and_send(port, b"%2POWR=1\r", count=1)
        queue_class.assert_called_once_with(_MAX_PENDING_NOTIFICATIONS)
        assert _MAX_PENDING_NOTIFICATIONS > 0

    @staticmethod
    async def test_nothing_happens_before_the_first_iteration() -> None:
        port = unused_udp_port()
        listen_notifications(**listener_arguments(port))
        # The port is still free: nothing was bound.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((LOCALHOST, port))

    @unittest.skipUnless(ipv6_loopback_available(), "no IPv6 loopback")
    @staticmethod
    async def test_ipv6() -> None:
        port = unused_udp_port()
        found = await listen_and_send(port, b"%2POWR=1\r", count=1, local_address="::1")
        assert found == [Notification("::1", PowerChanged(powered_on=True))]


class ReleaseTests(unittest.IsolatedAsyncioTestCase):
    """The port is given back as soon as the listener is done, so that the next one can use it."""

    @staticmethod
    async def test_closing_releases_the_port_at_once() -> None:
        port = unused_udp_port()
        await listen_and_send(port, b"%2POWR=1\r", count=1)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((LOCALHOST, port))

    @staticmethod
    async def test_canceling_releases_the_port_at_once() -> None:
        port = unused_udp_port()

        async def listen_forever() -> None:
            async for _ in listen_notifications(**listener_arguments(port)):
                pass

        task = asyncio.create_task(listen_forever())
        await wait_until_bound(port)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            async with asyncio.timeout(MAX_WAIT_SECONDS):
                await task
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((LOCALHOST, port))

    @staticmethod
    async def test_listening_again_on_the_same_port() -> None:
        """Back to back, as when an integration is reloaded: the port is free every time."""
        port = unused_udp_port()
        for _ in range(3):
            found = await listen_and_send(port, b"%2POWR=1\r", count=1)
            assert len(found) == 1

    @staticmethod
    async def test_socket_is_not_leaked_when_the_loop_cannot_take_it() -> None:
        """The port was bound already: whatever goes wrong next, it is given back."""
        port = unused_udp_port()
        with (
            mock.patch.object(asyncio.BaseEventLoop, "create_datagram_endpoint", side_effect=RuntimeError("x")),
            pytest.raises(RuntimeError),
        ):
            await start_listening(**listener_arguments(port))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((LOCALHOST, port))


class ListenErrorTests(unittest.IsolatedAsyncioTestCase):
    """What goes wrong on this machine is a `PJLinkNoConnectionError`; a wrong argument is a `ValueError`."""

    @staticmethod
    async def test_local_port_in_use() -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as blocker:
            blocker.bind((LOCALHOST, 0))
            port = blocker.getsockname()[1]
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
                await start_listening(**listener_arguments(port))
        assert str(err.value).startswith("listening for notifications failed - "), str(err.value)
        assert isinstance(err.value, aiopjlink2.PJLinkConnectionError)

    @staticmethod
    async def test_only_one_listener_per_port() -> None:
        port = unused_udp_port()
        async with contextlib.aclosing(listen_notifications(**listener_arguments(port))) as first:
            pending = asyncio.ensure_future(take_notifications(first, 1))
            await asyncio.sleep(0)
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
                await start_listening(**listener_arguments(port))
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pending

    @staticmethod
    async def test_search_cannot_share_the_port() -> None:
        """Both protocols use port 4352 by default, so a search needs another local port while listening."""
        port = unused_udp_port()
        async with contextlib.aclosing(listen_notifications(**listener_arguments(port))) as found:
            pending = asyncio.ensure_future(take_notifications(found, 1))
            await asyncio.sleep(0)
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
                await search_all(
                    duration_seconds=0.1,
                    broadcast_address=LOCALHOST,
                    local_address=LOCALHOST,
                    local_port=port,
                )
            pending.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await pending

    @staticmethod
    async def test_local_address_not_on_this_machine() -> None:
        with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
            await start_listening(local_address="192.0.2.1", local_port=unused_udp_port())

    @staticmethod
    async def test_no_socket_can_be_made() -> None:
        """E.g. a machine without IPv6: the listener cannot start, and says so like any other failure."""
        port = unused_udp_port()
        with (
            mock.patch.object(socket, "socket", side_effect=OSError(errno.EAFNOSUPPORT, "not supported")),
            pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err,
        ):
            await start_listening(**listener_arguments(port))
        assert str(err.value) == f"listening for notifications failed - [Errno {errno.EAFNOSUPPORT}] not supported"

    @staticmethod
    async def test_undeliverable_datagram_is_no_error() -> None:
        """The operating system may report an earlier datagram as undeliverable (ICMP). It is no reason to stop."""
        queue: asyncio.Queue[Notification] = asyncio.Queue()
        _NotificationProtocol(queue).error_received(ConnectionRefusedError(errno.ECONNREFUSED, "refused"))
        assert queue.empty()

    async def test_empty_address_is_rejected_where_the_os_resolves_it(self) -> None:
        """macOS answers `getaddrinfo("")` with a loopback address: an empty address must still be an error.

        Simulated here, so that the test means the same on every system.
        """
        loopback = [(socket.AF_INET, socket.SOCK_DGRAM, 17, "", (LOCALHOST, 4352))]
        with mock.patch.object(socket, "getaddrinfo", return_value=loopback):
            for argument in ("local_address", "broadcast_address"):
                with self.subTest(argument), pytest.raises(ValueError, match="is not a usable IP address") as err:
                    await (
                        start_listening(local_address="", local_port=unused_udp_port())
                        if argument == "local_address"
                        else search_all(broadcast_address="", duration_seconds=0.1, local_port=0)
                    )
                assert "is not a usable IP address" in str(err.value)

    async def test_invalid_arguments(self) -> None:
        """Rejected before anything is bound."""
        cases: dict[str, ListenerOptions] = {
            "port is zero": {"local_port": 0},
            "port is negative": {"local_port": -1},
            "port is too large": {"local_port": 65536},
            "address is not an address": {"local_address": "not-an-address"},
            "address is a host name": {"local_address": "localhost"},
            "address is empty": {"local_address": ""},
        }
        for name, overrides in cases.items():
            with self.subTest(name), pytest.raises(ValueError):  # ruff: ignore[pytest-raises-too-broad]
                await start_listening(**listener_arguments(unused_udp_port(), **overrides))
