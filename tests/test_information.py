import unittest

import pytest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class InfoGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink projector information queries."""

    @staticmethod
    async def test_software_version() -> None:
        """Get the software version number string."""
        async with mock_client_server_noauth() as (server, client):
            # Version provided.
            async with server.when(b"%2SVER ?\r", respond_with=b"%2SVER=24011273HQWWV105\r"):
                version = await client.info.software_version()
                assert version == "24011273HQWWV105"

            # No version provided.
            async with server.when(b"%2SVER ?\r", respond_with=b"%2SVER=\r"):
                version = await client.info.software_version()
                assert version is None

    @staticmethod
    async def test_serial_number() -> None:
        """Get the device serial number string."""
        async with mock_client_server_noauth() as (server, client):
            # Serial number provided.
            async with server.when(b"%2SNUM ?\r", respond_with=b"%2SNUM=XA3C2400119\r"):
                serial_number = await client.info.serial_number()
                assert serial_number == "XA3C2400119"

            # No serial number provided.
            async with server.when(b"%2SNUM ?\r", respond_with=b"%2SNUM=\r"):
                serial_number = await client.info.serial_number()
                assert serial_number is None

    @staticmethod
    async def test_pjlink_class() -> None:
        """Query the PJLink class support."""
        async with mock_client_server_noauth() as (server, client):
            # Class 1 query (default).
            async with server.when(b"%1CLSS ?\r", respond_with=b"%1CLSS=1\r"):
                assert await client.info.pjlink_class() == aiopjlink2.PJClass.ONE

            # Class 2 support from class 1 query (default).
            async with server.when(b"%1CLSS ?\r", respond_with=b"%1CLSS=2\r"):
                assert await client.info.pjlink_class() == aiopjlink2.PJClass.TWO

            # Class 2 support from a class 2 query.
            async with server.when(b"%2CLSS ?\r", respond_with=b"%2CLSS=2\r"):
                response = await client.info.pjlink_class(pjclass=aiopjlink2.PJClass.TWO)
                assert response == aiopjlink2.PJClass.TWO

            # Unexpected class.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1CLSS ?\r", respond_with=b"%1CLSS=9\r"):
                    await client.info.pjlink_class()
            assert str(err.value) == "unexpected PJLink class"

    @staticmethod
    async def test_info_other() -> None:
        """Query the "other" info."""
        async with mock_client_server_noauth() as (server, client):
            # Test from spec excel sheet.
            async with server.when(b"%1INFO ?\r", respond_with=b"%1INFO=PJLink\r"):
                assert await client.info.other_information() == "PJLink"

            # Test actual projector response.
            async with server.when(b"%1INFO ?\r", respond_with=b"%1INFO=105.105.---\r"):
                assert await client.info.other_information() == "105.105.---"

            # Test no extra info.
            async with server.when(b"%1INFO ?\r", respond_with=b"%1INFO=\r"):
                assert await client.info.other_information() is None

    @staticmethod
    async def test_product_name() -> None:
        """Query the product name information."""
        async with mock_client_server_noauth() as (server, client):
            # Test from actual projector.
            async with server.when(b"%1INF2 ?\r", respond_with=b"%1INF2=EPSON PU1007B/PU1007W\r"):
                assert await client.info.product_name() == "EPSON PU1007B/PU1007W"

            # Test no extra info.
            async with server.when(b"%1INF2 ?\r", respond_with=b"%1INF2=\r"):
                assert await client.info.product_name() is None

    @staticmethod
    async def test_manufacturer_name() -> None:
        """Query the manufacturer name information."""
        async with mock_client_server_noauth() as (server, client):
            # Test from actual projector.
            async with server.when(b"%1INF1 ?\r", respond_with=b"%1INF1=EPSON\r"):
                assert await client.info.manufacturer_name() == "EPSON"

            # Test no extra info.
            async with server.when(b"%1INF1 ?\r", respond_with=b"%1INF1=\r"):
                assert await client.info.manufacturer_name() is None

    @staticmethod
    async def test_projector_name() -> None:
        """Query the projector name information."""
        async with mock_client_server_noauth() as (server, client):
            # Test from actual projector.
            async with server.when(b"%1NAME ?\r", respond_with=b"%1NAME=EBB13648\r"):
                assert await client.info.projector_name() == "EBB13648"

            # Test no extra info.
            async with server.when(b"%1NAME ?\r", respond_with=b"%1NAME=\r"):
                assert await client.info.projector_name() is None
