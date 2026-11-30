import asyncio
import time
import unittest

import pytest

import aiopjlink2
from mock_projector import mock_client_server_noauth, raw_tcp_server, until_hung_up


class ConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    """One `PJLink` object can be shared between tasks."""

    @staticmethod
    async def test_concurrent_commands_are_serialised() -> None:
        """Two commands issued at the same time use one connection after the other."""
        async with mock_client_server_noauth() as (server, client):
            async with (
                server.when(b"%1POWR ?\r", respond_with=b"%1POWR=1\r"),
                server.when(b"%1CLSS ?\r", respond_with=b"%1CLSS=2\r"),
            ):
                power, pjclass = await asyncio.gather(
                    client.power.get(),
                    client.info.pjlink_class(),
                )
            assert power == aiopjlink2.Power.State.ON
            assert pjclass == aiopjlink2.PJClass.TWO

    @staticmethod
    async def test_lock_released_after_error() -> None:
        """A failed command does not block the commands that follow it."""
        async with mock_client_server_noauth() as (server, client):
            # First command fails (projector reports ERR3).
            with pytest.raises(aiopjlink2.PJLinkNotReadyError):
                async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=ERR3\r"):
                    await client.power.get()

            # The next one still works.
            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=0\r"):
                assert await client.power.get() == aiopjlink2.Power.State.OFF

    @staticmethod
    async def test_lock_released_after_deadline() -> None:
        """A command that hits the deadline does not hold up the one queued behind it."""
        timeout_seconds = 0.3

        async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await until_hung_up(reader, writer)

        async with raw_tcp_server(silent) as server:
            client = server.client(timeout_seconds=timeout_seconds)
            start = time.monotonic()
            results = await asyncio.gather(client.power.get(), client.power.get(), return_exceptions=True)
            elapsed = time.monotonic() - start

        assert all(isinstance(r, aiopjlink2.PJLinkError) for r in results), results
        assert elapsed >= timeout_seconds * 2 * 0.9  # One after the other.
        assert elapsed < timeout_seconds * 2 + 1  # One deadline each.
