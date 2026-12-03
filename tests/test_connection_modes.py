"""Connection handling: one connection reused for several commands, or one connection per command.

The spec allows both (§5.3, §5.4); `persistent` chooses. These tests count the connections a
projector sees and check that a reused connection never gives a wrong answer.
"""

import asyncio
import hashlib
import time
import unittest
from collections.abc import Sequence
from typing import TypedDict, Unpack
from unittest import mock

import pytest

import aiopjlink2
from aiopjlink2.client import _Session
from mock_projector import RawServer, raw_tcp_server

POWER_ON_RESPONSE = b"%1POWR=1\r"
TIMEOUT_SECONDS = 2.0


class ClientOptions(TypedDict, total=False):
    """Options varied by the connection-mode tests."""

    persistent: bool
    idle_timeout_seconds: float


class FakeProjector:
    """A projector that answers every command, counts connections and records the lines it receives.

    `replies` are used in order for the commands received (on whatever connection); once they run out
    the answer is `POWER_ON_RESPONSE`. `delays_seconds` maps a command number (from 0) to seconds to wait before
    answering.
    When `response_gate` is set, replies wait until that event is set.
    """

    def __init__(
        self,
        *,
        token: bytes | None = None,
        replies: Sequence[bytes] = (),
        delays_seconds: dict[int, float] | None = None,
        response_gate: asyncio.Event | None = None,
        hang_up_after_answer: bool = False,
    ) -> None:
        self.token = token
        self.replies = list(replies)
        self.delays_seconds = delays_seconds or {}
        self.response_gate = response_gate
        self.hang_up_after_answer = hang_up_after_answer
        self.connections = 0
        self.open_connections = 0
        self.lines: list[bytes] = []
        self.command_received = asyncio.Event()
        self.connection_closed = asyncio.Event()

    async def wait_for_closed_connections(self, count: int) -> None:
        while self.connections - self.open_connections < count:
            self.connection_closed.clear()
            if self.connections - self.open_connections >= count:
                break
            await asyncio.wait_for(self.connection_closed.wait(), timeout=5)

    async def __call__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self.open_connections += 1
        try:
            await self._serve_client(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open_connections -= 1
            writer.close()
            self.connection_closed.set()

    async def _serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        greeting = b"PJLINK 0\r" if self.token is None else b"PJLINK 1 " + self.token + b"\r"
        writer.write(greeting)
        await writer.drain()
        while True:
            should_hang_up = await self._handle_next_command(reader, writer)
            if should_hang_up:
                break

    async def _handle_next_command(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> bool:
        line = await reader.readuntil(b"\r")
        number = len(self.lines)
        self.lines.append(line)
        self.command_received.set()
        await asyncio.sleep(self.delays_seconds.get(number, 0))
        if self.response_gate is not None:
            await self.response_gate.wait()
        reply = self.replies[number] if number < len(self.replies) else POWER_ON_RESPONSE
        writer.write(reply)
        await writer.drain()
        return self.hang_up_after_answer


def client_for_server(
    server: RawServer,
    timeout_seconds: float = TIMEOUT_SECONDS,
    **options: Unpack[ClientOptions],
) -> aiopjlink2.PJLink:
    return server.client(timeout_seconds=timeout_seconds, **options)


class PersistentTests(unittest.IsolatedAsyncioTestCase):
    """The default: the connection is kept for the next command."""

    @staticmethod
    async def test_default_is_persistent() -> None:
        assert aiopjlink2.PJLink(address="127.0.0.1").persistent
        assert not aiopjlink2.PJLink(address="127.0.0.1", persistent=False).persistent

    @staticmethod
    async def test_follow_up_commands_reuse_the_connection() -> None:
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            for _ in range(3):
                assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 1
        assert len(projector.lines) == 3

    @staticmethod
    async def test_concurrent_commands_share_the_connection() -> None:
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            results = await asyncio.gather(*(link.power.get() for _ in range(5)))
        assert results == [aiopjlink2.Power.State.ON] * 5
        assert projector.connections == 1

    @staticmethod
    async def test_digest_is_sent_with_the_first_command_only() -> None:
        """§5.3: after the first command the authentication data may be left out."""
        projector = FakeProjector(token=b"21d0e96e")
        digest = hashlib.md5(b"21d0e96eabc123").hexdigest().encode()
        async with raw_tcp_server(projector) as server:
            link = server.client(
                password="abc123",
                timeout_seconds=TIMEOUT_SECONDS,
                authentication=aiopjlink2.PJAuth.MD5,
            )
            await link.power.get()
            await link.power.get()
            assert projector.lines == [digest + b"%1POWR ?\r", b"%1POWR ?\r"]

            # A new connection has to authenticate again.
            await link.close()
            await link.power.get()
            await link.close()
            assert projector.lines[2] == digest + b"%1POWR ?\r"

    @staticmethod
    async def test_projector_error_keeps_the_connection() -> None:
        """ERR3 is a complete answer: the connection is fine and carries the next command."""
        projector = FakeProjector(replies=[b"%1POWR=ERR3\r"])
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            with pytest.raises(aiopjlink2.PJLinkNotReadyError):
                await link.power.get()
            assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 1

    @staticmethod
    async def test_timeout_drops_the_connection() -> None:
        """A late answer must not be taken for the answer to the next command."""
        projector = FakeProjector(replies=[b"%1POWR=0\r"], delays_seconds={0: TIMEOUT_SECONDS * 1.4})
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
                await link.power.get()
            # The late "0" would be read here if the connection had been kept.
            assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 2

    @staticmethod
    async def test_canceled_command_drops_the_connection() -> None:
        """Same for a command whose caller gave up (e.g. a canceled service call)."""
        response_gate = asyncio.Event()
        projector = FakeProjector(replies=[b"%1POWR=0\r"], response_gate=response_gate)
        async with raw_tcp_server(projector) as server, client_for_server(server, timeout_seconds=10) as link:
            task = asyncio.create_task(link.power.get())
            await asyncio.wait_for(projector.command_received.wait(), timeout=5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            response_gate.set()
            assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 2

    @staticmethod
    async def test_connection_closed_by_the_projector_is_replaced() -> None:
        """The projector drops a silent connection (§5.4): the next command connects again, no error."""
        projector = FakeProjector(hang_up_after_answer=True)
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            for connection_number in range(3):
                assert await link.power.get() == aiopjlink2.Power.State.ON
                await projector.wait_for_closed_connections(connection_number + 1)
        assert projector.connections == 3

    @staticmethod
    async def test_query_is_repeated_when_the_kept_connection_is_dead() -> None:
        """The projector hangs up right when the next query is sent: it is repeated on a new connection."""
        projector = FakeProjector(hang_up_after_answer=True)
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            await link.power.get()
            await projector.wait_for_closed_connections(1)
            # Pretend not to have noticed the hang-up yet, as when it happens in the same instant.
            with mock.patch.object(_Session, "usable", new_callable=mock.PropertyMock, return_value=True):
                assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 2

    @staticmethod
    async def test_command_that_changes_something_is_not_repeated() -> None:
        """The projector may have carried it out before it hung up, so the caller gets the error."""
        projector = FakeProjector(hang_up_after_answer=True)
        async with raw_tcp_server(projector) as server, client_for_server(server) as link:
            await link.power.get()
            await projector.wait_for_closed_connections(1)
            with (
                mock.patch.object(_Session, "usable", new_callable=mock.PropertyMock, return_value=True),
                pytest.raises(aiopjlink2.PJLinkConnectionClosedError),
            ):
                await link.power.turn_on()
            # The failed connection was dropped: the next command works.
            assert await link.power.get() == aiopjlink2.Power.State.ON
        # One connection for the first query, one for the last. A repeat would have needed a third.
        assert projector.connections == 2

    @staticmethod
    async def test_idle_connection_is_released() -> None:
        """A connection nobody uses is given back, so another controller can get in."""
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server, client_for_server(server, idle_timeout_seconds=0.1) as link:
            await link.power.get()
            assert projector.open_connections == 1
            await projector.wait_for_closed_connections(1)
            assert projector.open_connections == 0
            assert await link.power.get() == aiopjlink2.Power.State.ON
        assert projector.connections == 2

    @staticmethod
    async def test_idle_timeout_must_be_positive() -> None:
        for bad in (0, -1):
            with pytest.raises(ValueError, match="idle_timeout_seconds must be positive"):
                aiopjlink2.PJLink(address="127.0.0.1", idle_timeout_seconds=bad)

    @staticmethod
    async def test_short_idle_timeout_gives_one_connection_per_burst() -> None:
        """Three commands at once share a connection, which is closed before the next poll.

        This is what the Home Assistant integration did before it used this library: one connection
        per update, and still only one authentication per update.
        """
        projector = FakeProjector(token=b"21d0e96e")
        digest = hashlib.md5(b"21d0e96eabc123").hexdigest().encode()
        async with raw_tcp_server(projector) as server:
            link = server.client(
                password="abc123",
                timeout_seconds=TIMEOUT_SECONDS,
                idle_timeout_seconds=0.2,
                authentication=aiopjlink2.PJAuth.MD5,
            )
            for poll in range(3):  # Three polls.
                for _ in range(3):  # Three commands per poll.
                    await link.power.get()
                await projector.wait_for_closed_connections(poll + 1)
                assert projector.open_connections == 0
        assert projector.connections == 3
        # The digest went out once per connection, not once per command.
        assert sum(line.startswith(digest) for line in projector.lines) == 3
        assert len(projector.lines) == 9

    @staticmethod
    async def test_close_releases_the_connection() -> None:
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server:
            link = client_for_server(server)
            await link.power.get()
            await link.close()
            await link.close()  # Safe to repeat.
            await projector.wait_for_closed_connections(1)
            assert projector.open_connections == 0

            # Still usable: it connects again.
            assert await link.power.get() == aiopjlink2.Power.State.ON
            await link.close()
        assert projector.connections == 2

    @staticmethod
    async def test_close_before_any_command() -> None:
        await aiopjlink2.PJLink(address="127.0.0.1").close()

    @staticmethod
    async def test_close_is_bounded() -> None:
        """A connection that never finishes closing does not stall `close`."""

        async def hang(*_args: object, **_kwargs: object) -> None:
            await asyncio.sleep(3600)

        async with raw_tcp_server(FakeProjector()) as server:
            link = client_for_server(server)
            await link.power.get()
            with (
                mock.patch("aiopjlink2.client._CLOSE_TIMEOUT_SECONDS", 0.1),
                mock.patch.object(asyncio.StreamWriter, "wait_closed", hang),
            ):
                start = time.monotonic()
                await link.close()
            assert time.monotonic() - start < 1


class PerCommandTests(unittest.IsolatedAsyncioTestCase):
    """`persistent=False`: every command has a connection of its own, as §5.4 describes."""

    @staticmethod
    async def test_every_command_opens_and_closes_a_connection() -> None:
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server:
            link = client_for_server(server, persistent=False)
            for connection_number in range(3):
                assert await link.power.get() == aiopjlink2.Power.State.ON
                await projector.wait_for_closed_connections(connection_number + 1)
                assert projector.open_connections == 0
        assert projector.connections == 3

    @staticmethod
    async def test_idle_timeout_does_not_apply() -> None:
        projector = FakeProjector()
        async with raw_tcp_server(projector) as server:
            link = client_for_server(server, persistent=False, idle_timeout_seconds=30)
            await link.power.get()
            await link.power.get()
            await projector.wait_for_closed_connections(2)
            assert projector.open_connections == 0
        assert projector.connections == 2

    @staticmethod
    async def test_digest_is_sent_with_every_command() -> None:
        projector = FakeProjector(token=b"21d0e96e")
        digest = hashlib.md5(b"21d0e96eabc123").hexdigest().encode()
        async with raw_tcp_server(projector) as server:
            link = server.client(
                password="abc123",
                timeout_seconds=TIMEOUT_SECONDS,
                persistent=False,
                authentication=aiopjlink2.PJAuth.MD5,
            )
            await link.power.get()
            await link.power.get()
        assert projector.lines == [digest + b"%1POWR ?\r"] * 2

    @staticmethod
    async def test_close_does_nothing() -> None:
        async with raw_tcp_server(FakeProjector()) as server:
            link = client_for_server(server, persistent=False)
            await link.close()
            await link.power.get()
            await link.close()
