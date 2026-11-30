import unittest

import pytest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class FilterGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink filter reports correctly."""

    @staticmethod
    async def test_hours() -> None:
        """Get the correct filter hours."""
        async with mock_client_server_noauth() as (server, client):
            # Valid filter.
            async with server.when(b"%2FILT ?\r", respond_with=b"%2FILT=100\r"):
                hours = await client.filter.hours()
                assert hours == 100

            # No filter handled correctly.
            with pytest.raises(aiopjlink2.PJLinkNotSupportedError) as err:
                async with server.when(b"%2FILT ?\r", respond_with=b"%2FILT=ERR1\r"):
                    hours = await client.filter.hours()
            assert str(err.value) == "no filter"

            # Unparsable usage time.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err_unexpected_response_parameter:
                async with server.when(b"%2FILT ?\r", respond_with=b"%2FILT=abc\r"):
                    hours = await client.filter.hours()
            assert str(err_unexpected_response_parameter.value) == "filter usage not parsable"

    @staticmethod
    async def test_replacement_model() -> None:
        """Get a list of replacement filter models."""
        async with mock_client_server_noauth() as (server, client):
            # One replacement.
            async with server.when(b"%2RFIL ?\r", respond_with=b"%2RFIL=SampleFilter\r"):
                models = await client.filter.replacement_models()
                assert len(models) == 1
                assert models[0] == "SampleFilter"

            # Two replacements.
            async with server.when(b"%2RFIL ?\r", respond_with=b"%2RFIL=SampleFilter ELPAF46\r"):
                models = await client.filter.replacement_models()
                assert len(models) == 2
                assert models[0] == "SampleFilter"
                assert models[1] == "ELPAF46"

            # No replacements.
            async with server.when(b"%2RFIL ?\r", respond_with=b"%2RFIL=\r"):
                models = await client.filter.replacement_models()
                assert len(models) == 0
