import asyncio
import contextlib
import time
import unittest
from unittest import mock

import pytest

import aiopjlink2
from mock_projector import client_for, raw_tcp_server, until_hung_up, unused_port

TIMEOUT_SECONDS = 0.5


async def hang(*_args: object, **_kwargs: object) -> None:
    """Stand-in for a coroutine that never completes (until it is canceled)."""
    await asyncio.sleep(3600)


def make_client(port: int, *, persistent: bool = True) -> aiopjlink2.PJLink:
    return client_for(port, timeout_seconds=TIMEOUT_SECONDS, persistent=persistent)


class TimeoutTests(unittest.IsolatedAsyncioTestCase):
    """One overall deadline per command, and the error names the phase that ran out of time."""

    @staticmethod
    async def _expect_timeout(port: int, exc_type: type[Exception] = aiopjlink2.PJLinkNoConnectionError) -> str:
        """Run a command on `port`, return the exception and check it took about one timeout."""
        start = time.monotonic()
        with pytest.raises(exc_type) as err:
            await make_client(port).power.get()
        assert time.monotonic() - start < TIMEOUT_SECONDS * 2
        return str(err.value)

    async def test_connect_phase(self) -> None:
        with mock.patch.object(asyncio, "open_connection", hang):
            message = await self._expect_timeout(unused_port())
        assert message == "timeout - projector did not accept the connection in time"

    async def test_greeting_phase(self) -> None:
        async with raw_tcp_server(until_hung_up) as server:
            message = await self._expect_timeout(server.port)
        assert message == "timeout - projector did not send a welcome message in time"

    async def test_send_phase(self) -> None:
        async def greet_only(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")  # No drain(): it is patched out below.
            await until_hung_up(reader, writer)

        async with raw_tcp_server(greet_only) as server:
            with mock.patch.object(asyncio.StreamWriter, "drain", hang):
                message = await self._expect_timeout(server.port)
        assert message == "timeout - projector did not accept the command in time"

    async def test_response_phase(self) -> None:
        async def no_answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            await until_hung_up(reader, writer)

        async with raw_tcp_server(no_answer) as server:
            message = await self._expect_timeout(server.port)
        assert message == "timeout - projector did not respond in time"

    @staticmethod
    async def test_deadline_covers_the_whole_command() -> None:
        """Phases that are each within the timeout, but together exceed it, still time out."""
        stage_delay_seconds = TIMEOUT_SECONDS * 0.7

        async def slow(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await asyncio.sleep(stage_delay_seconds)
            writer.write(b"PJLINK 0\r")
            await reader.readuntil(b"\r")
            await asyncio.sleep(stage_delay_seconds)
            with contextlib.suppress(ConnectionError):
                writer.write(b"%1POWR=0\r")
                await writer.drain()
            await until_hung_up(reader, writer)

        async with raw_tcp_server(slow) as server:
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError):
                await make_client(server.port).power.get()

    @staticmethod
    async def test_close_is_bounded() -> None:
        """A connection that never finishes closing does not stall the command (one connection per command)."""

        async def answer(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            writer.write(b"%1POWR=0\r")
            await writer.drain()
            await until_hung_up(reader, writer)

        async with raw_tcp_server(answer) as server:
            start = time.monotonic()
            with mock.patch.object(asyncio.StreamWriter, "wait_closed", hang):
                status = await make_client(server.port, persistent=False).power.get()
            elapsed = time.monotonic() - start
        assert status == aiopjlink2.Power.State.OFF
        assert elapsed < 2
