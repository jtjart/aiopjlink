import unittest

import pytest

import aiopjlink2
from mock_projector import mock_tcp_pjlink


class PowerGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink power control behaves as expected."""

    @staticmethod
    async def test_state_enum_coercion() -> None:
        """Do the enums behave logically."""
        assert bool(aiopjlink2.Power.State.ON)
        assert not bool(aiopjlink2.Power.State.OFF)
        assert aiopjlink2.Power.State.ON
        assert not aiopjlink2.Power.State.OFF

        # Power status (truthy).
        assert aiopjlink2.Power.State.ON
        assert aiopjlink2.Power.State.WARMING

        # Power status (falsy).
        assert not aiopjlink2.Power.State.COOLING
        assert not aiopjlink2.Power.State.OFF

    async def test_power_get(self) -> None:
        """Get power status."""

        # Start server with no auth.
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client()
            self.addAsyncCleanup(client.close)

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=0\r"):
                status = await client.power.get()
                assert status == aiopjlink2.Power.State.OFF

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=1\r"):
                status = await client.power.get()
                assert status == aiopjlink2.Power.State.ON

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=2\r"):
                status = await client.power.get()
                assert status == aiopjlink2.Power.State.COOLING

            async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=3\r"):
                status = await client.power.get()
                assert status == aiopjlink2.Power.State.WARMING

            # Unexpected power result.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1POWR ?\r", respond_with=b"%1POWR=A\r"):
                    await client.power.get()
            assert str(err.value) == "unexpected power state"

    async def test_power_set(self) -> None:
        """Set power status."""

        # Start server with no auth.
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client()
            self.addAsyncCleanup(client.close)

            async with server.when(b"%1POWR 1\r", respond_with=b"%1POWR=OK\r"):
                await client.power.set(aiopjlink2.Power.State.ON)

            async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=OK\r"):
                await client.power.set(aiopjlink2.Power.State.OFF)

            async with server.when(b"%2POWR 1\r", respond_with=b"%2POWR=OK\r"):
                await client.power.set(aiopjlink2.Power.State.ON, pjclass=aiopjlink2.PJClass.TWO)

            async with server.when(b"%2POWR 0\r", respond_with=b"%2POWR=OK\r"):
                await client.power.set(aiopjlink2.Power.State.OFF, pjclass=aiopjlink2.PJClass.TWO)

            # Power set unavailable (test duplicated in test_response_parsing)
            with pytest.raises(aiopjlink2.PJLinkNotReadyError) as err_not_ready:
                async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=ERR3\r"):
                    await client.power.set(client.power.State.OFF)
            assert str(err_not_ready.value) == "unavailable in the current state"

            # Power set not possible (test duplicated in test_response_parsing)
            with pytest.raises(aiopjlink2.PJLinkMalfunctionError) as err_device_failure:
                async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=ERR4\r"):
                    await client.power.set(client.power.State.OFF)
            assert str(err_device_failure.value) == "projector or display failure"

            # Unexpected projector reply to a sensible message.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err_unexpected_response_parameter:
                async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=UGH\r"):
                    await client.power.set(aiopjlink2.Power.State.OFF)
            assert str(err_unexpected_response_parameter.value) == "expected OK response"

            # Only `ON` and `OFF` can be set.
            with pytest.raises(ValueError, match=r"expected Power\.State\.ON or Power\.State\.OFF") as err_value_error:
                async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=OK\r"):
                    await client.power.set(aiopjlink2.Power.State.COOLING)
            assert str(err_value_error.value) == "expected Power.State.ON or Power.State.OFF"

    async def test_power_shortcuts(self) -> None:
        """Set power status."""

        # Start server with no auth.
        async with mock_tcp_pjlink() as server:
            server.open_and_send(b"PJLINK 0\r")
            client = server.client()
            self.addAsyncCleanup(client.close)

            async with server.when(b"%1POWR 1\r", respond_with=b"%1POWR=OK\r"):
                await client.power.turn_on()

            async with server.when(b"%1POWR 0\r", respond_with=b"%1POWR=OK\r"):
                await client.power.turn_off()
