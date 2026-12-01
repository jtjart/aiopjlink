import asyncio
import unittest

import pytest

import aiopjlink2
from aiopjlink2._protocol import PJCommand, parse_response
from aiopjlink2.enums import PJClass
from mock_projector import (
    client_for,
    mock_client_server_noauth,
    mock_tcp_pjlink,
    raw_tcp_server,
    unused_port,
)


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    """PJLink protocol management behaves as expected."""

    @staticmethod
    async def test_response_parsing_high_level() -> None:
        """Check that responses are handled correctly by the client."""

        # Start server with no auth.
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client()

            # The answer names another command (`ROWP`) than the one that was asked (`POWR`).
            async with server.when(b"%1POWR ?\r", respond_with=b"%1ROWP=A\r"):
                with pytest.raises(aiopjlink2.PJLinkProtocolError):
                    await client.power.get()

    @staticmethod
    async def test_command_construction() -> None:
        """Test that command formatting accepts valid values and raises errors if out of spec."""
        # Normal commands.
        result = PJCommand("ABCD", "???", PJClass.ONE)
        assert result.line == "%1ABCD ???\r"

        result = PJCommand("EFGH", "1", PJClass.ONE)
        assert result.line == "%1EFGH 1\r"

        result = PJCommand("IJKL", "9999999", PJClass.ONE)
        assert result.line == "%1IJKL 9999999\r"

        result = PJCommand("ABCD", "?", PJClass.TWO)
        assert result.line == "%2ABCD ?\r"

        # Bad commands.
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            result = PJCommand("abcd", "?", PJClass.ONE)
        assert str(err.value) == "command is not uppercase"

        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            result = PJCommand("ABCDE", "?", PJClass.ONE)
        assert str(err.value) == "command is not 4 bytes"

        large_param = "X" * 129
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            result = PJCommand("ABCD", large_param, PJClass.ONE)
        assert str(err.value) == "command param is larger than 128 bytes"

        # The limit is 128 bytes, not 128 characters (§2.1): "é" takes two bytes in UTF-8 ...
        PJCommand("ABCD", "é" * 64, PJClass.ONE)
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            PJCommand("ABCD", "é" * 65, PJClass.ONE)
        assert str(err.value) == "command param is larger than 128 bytes"

    @staticmethod
    async def test_bad_command_rejected_before_connecting() -> None:
        """A malformed command fails fast, without touching the network."""

        # No server is running: if the library tried to connect first,
        # this would be a `PJLinkNoConnectionError` instead.
        link = client_for(unused_port(), timeout_seconds=0.5)
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            await link._transmit(PJCommand("abcd", "?", PJClass.ONE))
        assert str(err.value) == "command is not uppercase"

    @staticmethod
    async def test_oversized_command_rejected_before_connecting() -> None:
        """The UTF-8 byte limit is checked, and bad input never reaches the network."""
        link = client_for(unused_port(), timeout_seconds=0.5)
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            await link._transmit(PJCommand("NAME", "é" * 65, PJClass.ONE))
        assert str(err.value) == "command param is larger than 128 bytes"

    @staticmethod
    async def test_response_parsing() -> None:
        """Ensure that errors generate the correct responses."""

        # Valid data.
        command, parameter = parse_response(
            response_line="%1ABCD=5\r",
            expect_command="ABCD",
            expect_pjclass=PJClass.ONE,
        )
        assert command == "ABCD"
        assert parameter == "5"

        # Response too short to be a PJLink response.
        for response_line in ("", "\r", "%\r", "%1ABCD\r"):
            with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                parse_response(response_line=response_line, expect_command="ABCD", expect_pjclass=PJClass.ONE)
            assert str(err.value) == "unexpected response - too short"

        # Bad response header.
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            parse_response(response_line="#1ABCD=5\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err.value) == "unexpected response header"

        # Bad class version.
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            parse_response(response_line="%2ABCD=5\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err.value) == "unexpected response protocol class"

        # Bad separator.
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            parse_response(response_line="%1ABCD/5\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err.value) == "unexpected response separator"

        # Bad command length.
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            parse_response(response_line="%1ABCDE/5\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err.value) == "unexpected response separator"

        # Unexpected command (not the one that was asked for).
        with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
            parse_response(response_line="%1ABCD=5\r", expect_command="XXXX", expect_pjclass=PJClass.ONE)
        assert str(err.value) == "unexpected response command"

        # ERR1 - unsupported command
        with pytest.raises(aiopjlink2.PJLinkNotSupportedError) as err_not_supported:
            parse_response(response_line="%1ABCD=ERR1\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err_not_supported.value) == "unsupported command"

        # ERR2 - out of parameter
        with pytest.raises(aiopjlink2.PJLinkInvalidParameterError) as err_invalid_parameter:
            parse_response(response_line="%1ABCD=ERR2\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err_invalid_parameter.value) == "out of parameter"

        # ERR3 - unavailable in the current state
        with pytest.raises(aiopjlink2.PJLinkNotReadyError) as err_not_ready:
            parse_response(response_line="%1ABCD=ERR3\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err_not_ready.value) == "unavailable in the current state"

        # ERR4 - projector or display failure
        with pytest.raises(aiopjlink2.PJLinkMalfunctionError) as err_device_failure:
            parse_response(response_line="%1ABCD=ERR4\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err_device_failure.value) == "projector or display failure"

        # Check error parsing is case insensitive (from projector) and error
        # parsing is handled in the same way too (Postel's law).
        with pytest.raises(aiopjlink2.PJLinkMalfunctionError) as err_device_failure:
            parse_response(response_line="%1abcd=err4\r", expect_command="ABCD", expect_pjclass=PJClass.ONE)
        assert str(err_device_failure.value) == "projector or display failure"

        # Check that a response does not fail if there is a CR right after
        # an equals (e.g. §4.12 of the spec)
        command, param = parse_response(response_line="%1INF2=\r", expect_command="INF2", expect_pjclass=PJClass.ONE)
        assert command == "INF2"
        assert not param

    @staticmethod
    async def test_response_too_short() -> None:
        """A truncated response is a protocol error, not an `IndexError`."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%1POWR ?\r", respond_with=b"%\r"):
                with pytest.raises(aiopjlink2.PJLinkProtocolError) as err:
                    await client.power.get()
            assert str(err.value) == "unexpected response - too short"

    @staticmethod
    async def test_response_timeout() -> None:
        """A projector that accepts the connection but never answers the command is a `PJLinkNoConnectionError`."""
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client(timeout_seconds=0.5)

            # The mock reads the command but sends nothing back.
            async with server.when(b"%1POWR ?\r", respond_with=b""):
                with pytest.raises(aiopjlink2.PJLinkNoConnectionError) as err:
                    await client.power.get()
            assert "did not respond in time" in str(err.value)

    @staticmethod
    async def test_response_crlf_is_accepted_across_commands() -> None:
        """A projector that sends CRLF keeps the later command from choking on the leftover LF."""
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r\n")
            client = server.client(timeout_seconds=0.5)

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=1\r\n"):
                assert await client.power.get()

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=0\r\n"):
                assert not await client.power.get()

    @staticmethod
    async def test_connection_closed_before_response() -> None:
        """A projector that hangs up in the middle of a command is a `PJLinkConnectionClosedError`."""

        async def hang_up(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            writer.close()

        async with raw_tcp_server(hang_up) as server:
            client = server.client(timeout_seconds=0.5)
            with pytest.raises(aiopjlink2.PJLinkConnectionClosedError):
                await client.power.get()

    @staticmethod
    async def test_free_text_with_invalid_utf8_is_returned_safely() -> None:
        """Undecodable UTF-8 bytes are replaced instead of making `projector_name()` fail."""
        reply = b"%1NAME=B\xfcro Beamer\r"

        async with mock_client_server_noauth() as (server, client), server.when(b"%1NAME ?\r", respond_with=reply):
            assert await client.info.projector_name() == "B�ro Beamer"

    @staticmethod
    async def test_garbled_value_is_not_taken_for_a_value() -> None:
        """Replacing undecodable bytes must not let garbage pass for a status value."""
        async with (
            mock_client_server_noauth() as (server, client),
            server.when(b"%1POWR ?\r", respond_with=b"%1POWR=\xff\r"),
        ):
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError):
                await client.power.get()

    @staticmethod
    async def test_undecodable_response() -> None:
        """Bytes that are not text and not PJLink are a `PJLinkProtocolError`, not a `UnicodeDecodeError`."""

        async def send_garbage(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.write(b"PJLINK 0\r")
            await writer.drain()
            await reader.readuntil(b"\r")
            writer.write(b"\xff\xfe\xfd\r")
            await writer.drain()
            writer.close()

        async with raw_tcp_server(send_garbage) as server:
            client = server.client(timeout_seconds=0.5)
            with pytest.raises(aiopjlink2.PJLinkProtocolError):
                await client.power.get()
