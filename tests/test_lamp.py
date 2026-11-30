import unittest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class LampGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink lamps report correctly."""

    async def test_status(self) -> None:
        """Lamp status parses correctly for common values."""
        async with mock_client_server_noauth() as (server, client):
            # Two lamps (from PJLink test excel sheet)
            async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=8253 1 13442 1\r"):
                lamps = await client.lamps.status()
                assert len(lamps) == 2

                hours, state = lamps[0]
                assert hours == 8253
                assert state == aiopjlink2.Lamp.State.ON

                hours, state = lamps[1]
                assert hours == 13442
                assert state == aiopjlink2.Lamp.State.ON

            # One lamp off
            async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=8253 0\r"):
                lamps = await client.lamps.status()
                assert len(lamps) == 1
                hours, state = lamps[0]
                assert hours == 8253
                assert state == aiopjlink2.Lamp.State.OFF

            # No lamps in the projector.
            with self.assertRaises(aiopjlink2.PJLinkNotSupportedError):
                async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=ERR1\r"):
                    lamps = await client.lamps.status()

            # Unparsable feedback from projector.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=1 0 10\r"):
                    lamps = await client.lamps.status()
            assert str(err.exception) == "unparsable lamp status"

            # No lamp at all in the answer.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=\r"):
                    lamps = await client.lamps.status()
            assert str(err.exception) == "unparsable lamp status"

            # A lamp state that does not exist.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=100 3\r"):
                    lamps = await client.lamps.status()
            assert str(err.exception) == "unparsable lamp status"

    @staticmethod
    async def test_hours() -> None:
        """The hours accelerator gets the correct lamp hours."""
        # Two lamps (from PJLink test excel sheet)
        async with (
            mock_client_server_noauth() as (server, client),
            server.when(b"%1LAMP ?\r", respond_with=b"%1LAMP=8253 1 13442 1\r"),
        ):
            hours = await client.lamps.hours()
            assert hours == 8253

    @staticmethod
    async def test_replacement_model() -> None:
        """Get a list of replacement lamp models."""
        async with mock_client_server_noauth() as (server, client):
            # One replacement.
            async with server.when(b"%2RLMP ?\r", respond_with=b"%2RLMP=SampleLamp\r"):
                models = await client.lamps.replacement_models()
                assert len(models) == 1
                assert models[0] == "SampleLamp"

            # Two replacements.
            async with server.when(b"%2RLMP ?\r", respond_with=b"%2RLMP=SampleLamp RC11\r"):
                models = await client.lamps.replacement_models()
                assert len(models) == 2
                assert models[0] == "SampleLamp"
                assert models[1] == "RC11"

            # No replacements.
            async with server.when(b"%2RLMP ?\r", respond_with=b"%2RLMP=\r"):
                models = await client.lamps.replacement_models()
                assert len(models) == 0
