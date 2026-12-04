import unittest

import pytest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class FreezeGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink freeze behavior activates and reports correctly."""

    @staticmethod
    async def test_set() -> None:
        """Screen freezes and unfreezes."""
        async with mock_client_server_noauth() as (server, client):
            # Expected.
            async with server.when(b"%2FREZ 1\r", respond_with=b"%2FREZ=OK\r"):
                await client.freeze.set(freeze=True)
            async with server.when(b"%2FREZ 0\r", respond_with=b"%2FREZ=OK\r"):
                await client.freeze.set(freeze=False)

            # Unexpected.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2FREZ 1\r", respond_with=b"%2FREZ=UGH\r"):
                    await client.freeze.set(freeze=True)
            assert str(err.value) == "expected OK response"

    @staticmethod
    async def test_get() -> None:
        """Getting the current freeze state."""
        async with mock_client_server_noauth() as (server, client):
            # Expected.
            async with server.when(b"%2FREZ ?\r", respond_with=b"%2FREZ=0\r"):
                assert not await client.freeze.get()
            async with server.when(b"%2FREZ ?\r", respond_with=b"%2FREZ=1\r"):
                assert await client.freeze.get()

            # Unexpected.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2FREZ ?\r", respond_with=b"%2FREZ=2\r"):
                    await client.freeze.get()
            assert str(err.value) == "unexpected freeze state"
