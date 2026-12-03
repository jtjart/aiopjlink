"""Every way the projector can be unreachable or stop talking is a `PJLinkConnectionError`."""

import asyncio
import socket
import struct
import unittest
from unittest import mock

import pytest

import aiopjlink2
from mock_projector import PJLinkServerProtocol, RawServer, client_for, mock_tcp_pjlink, raw_tcp_server, unused_port


def _reset(writer: asyncio.StreamWriter) -> None:
    """Close the connection with a TCP RST instead of a FIN."""
    sock = writer.get_extra_info("socket")
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    writer.transport.abort()


class ConnectionErrorTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    async def _assert_connection_error(
        expected: type[aiopjlink2.PJLinkConnectionError],
        server: RawServer | PJLinkServerProtocol | None = None,
    ) -> aiopjlink2.PJLinkConnectionError:
        """Run a command on `server` (default: nothing listens) and check it fails with `expected`,
        which is also a `PJLinkConnectionError`.
        """
        client = (
            client_for(unused_port(), timeout_seconds=0.5) if server is None else server.client(timeout_seconds=0.5)
        )
        with pytest.raises(aiopjlink2.PJLinkConnectionError) as ctx:
            await client.power.get()
        assert isinstance(ctx.value, expected)
        return ctx.value

    async def test_connect_refused(self) -> None:
        """Nothing listens on the port."""
        await self._assert_connection_error(aiopjlink2.PJLinkNoConnectionError)

    async def test_connect_failure_says_why(self) -> None:
        """A refused connection or an unknown host is not called a timeout: the message carries the reason."""
        # Simulate the OS refusing the connection: some environments silently drop loopback
        # SYNs to unused ports instead, which correctly produces a connection timeout.
        refused = ConnectionRefusedError("actively refused")
        with mock.patch.object(asyncio, "open_connection", side_effect=refused):
            err = await self._assert_connection_error(aiopjlink2.PJLinkNoConnectionError)
        assert str(err).startswith("connection failed - "), str(err)
        assert "actively refused" in str(err)
        assert "timeout" not in str(err)

        # The host name does not resolve (simulated, so the test does not depend on a DNS server).
        unresolvable = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        with mock.patch.object(asyncio, "open_connection", side_effect=unresolvable):
            err = await self._assert_connection_error(aiopjlink2.PJLinkNoConnectionError)
        assert "Name or service not known" in str(err)
        assert "timeout" not in str(err)

    async def test_no_greeting(self) -> None:
        """TCP is accepted, but the projector never says `PJLINK ...`."""
        async with mock_tcp_pjlink() as server:
            err = await self._assert_connection_error(aiopjlink2.PJLinkNoConnectionError, server)
        assert "welcome message" in str(err)

    async def test_no_response_to_command(self) -> None:
        """Greeting is fine, but the command is never answered."""
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            async with server.when(b"%1POWR ?\r", respond_with=b""):
                err = await self._assert_connection_error(aiopjlink2.PJLinkNoConnectionError, server)
        assert "did not respond in time" in str(err)

    async def test_closed_before_greeting(self) -> None:
        async def close(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()

        async with raw_tcp_server(close) as server:
            await self._assert_connection_error(aiopjlink2.PJLinkConnectionClosedError, server)

    async def test_closed_after_command(self) -> None:
        async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            writer.close()

        async with raw_tcp_server(hang_up) as server:
            await self._assert_connection_error(aiopjlink2.PJLinkConnectionClosedError, server)

    async def test_reset_before_greeting(self) -> None:
        async def reset(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            _reset(writer)

        async with raw_tcp_server(reset) as server:
            await self._assert_connection_error(aiopjlink2.PJLinkConnectionClosedError, server)

    async def test_reset_after_command(self) -> None:
        async def reset(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            _reset(writer)

        async with raw_tcp_server(reset) as server:
            await self._assert_connection_error(aiopjlink2.PJLinkConnectionClosedError, server)

    @staticmethod
    async def test_bad_data_is_not_a_connection_error() -> None:
        """A projector that talks nonsense is reachable: that is a `PJLinkProtocolError`."""
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client(timeout_seconds=0.5)
            async with server.when(b"%1POWR ?\r", respond_with=b"%\r"):
                with pytest.raises(aiopjlink2.PJLinkProtocolError) as ctx:
                    await client.power.get()
        assert not isinstance(ctx.value, aiopjlink2.PJLinkConnectionError)
