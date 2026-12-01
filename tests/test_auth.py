import asyncio
import hashlib
import unittest
from unittest.mock import patch

import pytest

import aiopjlink2
from aiopjlink2._debug import redact_debug_payload
from aiopjlink2.client import _Session
from mock_projector import client_for, mock_tcp_pjlink, raw_tcp_server, unused_port


class DebugLoggingTests(unittest.TestCase):
    """The redaction helper hides the one-time auth token in debug logs."""

    @staticmethod
    def test_debug_redaction() -> None:
        assert redact_debug_payload("PJLINK 1 123456") == "PJLINK 1 <redacted>"
        assert redact_debug_payload("PJLINK 0\r") == "PJLINK 0\r"


class AuthTests(unittest.IsolatedAsyncioTestCase):
    """PJLink authentication behaves as expected."""

    async def test_auth_none(self) -> None:
        """Tests a connection with no authentication."""

        # Start server with no auth.
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=0\r"):
                client = server.client()
                self.addAsyncCleanup(client.close)
                value = await client.power.get()
                assert value == aiopjlink2.Power.State.OFF

    @staticmethod
    async def test_auth_malformed() -> None:
        """Tests the projector sending back a malformed welcome message generates a `PJLinkProtocolError`."""

        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK XXX\r")
            link = server.client()

            with pytest.raises(aiopjlink2.PJLinkProtocolError):
                await link.power.get()

    @staticmethod
    async def test_auth_malformed_security_message() -> None:
        """Auth is announced (`1`) but the token is not separated by a space: `PJLinkProtocolError`."""

        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 1X21d0e96e\r")
            link = server.client(password="abc123")

            # Rejected before any command (or password hash) is sent.
            with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                await link.power.get()
            assert "unrecognized auth method" in str(err.value)

    @staticmethod
    async def test_auth_no_welcome() -> None:
        """A projector that accepts the connection but sends no welcome message is a `PJLinkNoConnectionError`."""

        async with mock_tcp_pjlink() as server:
            link = server.client(timeout_seconds=0.5)
            # No `open_and_send`: the projector accepts the connection but sends no welcome message.
            # That is the same error as for a missing response to a command.
            with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
                await link.power.get()

            assert "welcome message" in str(err.value)

    @staticmethod
    async def test_auth_no_server() -> None:
        """Tests that the client honors the timeout if no server responds to the connection."""

        # CONDITION 1: Nothing listens on the port: refused, or a timeout where the OS drops the packet.
        link = client_for(unused_port(), timeout_seconds=0.5)
        with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
            await link.power.get()
        # Accept either error message for compatibility
        assert str(err.value).startswith("timeout - projector did not accept the connection in time") or str(
            err.value,
        ).startswith("connection failed"), f"Unexpected error message: {err.value!s}"

        # CONDITION 2: The host cannot be reached by the OS.
        link = aiopjlink2.PJLink(address="0.0.0.0", port=unused_port(), password=None, timeout_seconds=0.5)
        with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
            await link.power.get()
        assert "connection failed" in str(err.value)

    async def test_auth_valid_pw(self) -> None:
        """Tests a connection with valid authentication."""

        # Server sends the auth challenge: token='21d0e96e'; password='abc123'
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 1 21d0e96e\r")

            # The digest the projector expects in front of the command: MD5 of the token followed by the password.
            salted_password = hashlib.md5(b"21d0e96eabc123").hexdigest().encode()
            cmd = bytes(salted_password) + b"%1POWR ?\r"
            async with server.when(cmd, respond_with=b"%1POWR=0\r"):
                link = server.client(password="abc123", authentication=aiopjlink2.PJAuth.MD5)
                self.addAsyncCleanup(link.close)
                await link.power.get()

    @staticmethod
    async def test_auth_invalid_pw() -> None:
        """Tests a connection with invalid authentication."""

        # Server sends the auth challenge: token='21d0e96e'; password='abc123'
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 1 21d0e96e\r")

            # The client sends the digest of the wrong password, which the projector rejects.
            salted_password = hashlib.md5(b"21d0e96eINVALIDPW").hexdigest().encode()
            cmd = bytes(salted_password) + b"%1POWR ?\r"
            async with server.when(cmd, respond_with=b"PJLINK ERRA\r"):
                link = server.client(password="INVALIDPW", authentication=aiopjlink2.PJAuth.MD5)
                with pytest.raises(aiopjlink2.PJLinkAuthenticationError):
                    await link.power.get()

    @staticmethod
    async def test_auth_missing_pw() -> None:
        """Tests a projector that wants a password when none was given."""

        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 1 21d0e96e\r")
            link = server.client()

            with pytest.raises(aiopjlink2.PJLinkAuthenticationError) as err:
                await link.power.get()
            assert str(err.value) == "password required"

    @staticmethod
    async def test_auth_wrong_password_projector_hangs_up() -> None:
        """A projector that closes instead of sending ERRA is reported as a password problem."""

        async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 1 21d0e96e\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            writer.close()

        async with raw_tcp_server(hang_up) as server:
            link = server.client(password="wrong", timeout_seconds=2.0)
            with pytest.raises(aiopjlink2.PJLinkAuthenticationError):
                await link.power.get()

    @staticmethod
    async def test_send_failure_is_not_reported_as_a_password_error() -> None:
        """A failure while sending the digest is a connection error, not a rejected password."""

        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 1 21d0e96e\r")
            await writer.drain()
            await reader.read()
            writer.close()

        async def fail_send(link: aiopjlink2.PJLink, session: _Session, command_line: str) -> None:
            session.digest_sent = True
            msg = "simulated send failure"
            raise aiopjlink2.PJLinkConnectionClosedError(msg)

        async with raw_tcp_server(handler) as server:
            link = server.client(timeout_seconds=0.5)
            with (
                patch.object(aiopjlink2.PJLink, "_send", fail_send),
                pytest.raises(aiopjlink2.PJLinkConnectionClosedError),
            ):
                await link.power.get()

    @staticmethod
    async def test_hang_up_after_successful_auth_is_a_connection_error() -> None:
        """Once the password has worked, a later hang-up is not blamed on the password."""
        connections = 0

        async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            nonlocal connections
            connections += 1
            writer.write(b"PJLINK 1 21d0e96e\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            if connections == 1:
                writer.write(b"%1POWR=1\r")
                await writer.drain()
            writer.close()

        async with raw_tcp_server(handler) as server:
            link = server.client(
                password="abc123",
                timeout_seconds=0.5,
                persistent=False,
                authentication=aiopjlink2.PJAuth.MD5,
            )
            await link.power.get()
            with pytest.raises(aiopjlink2.PJLinkConnectionClosedError):
                await link.power.get()
