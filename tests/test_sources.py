import unittest

import pytest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class SourcesGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink input source control and enumeration behaves as expected."""

    @staticmethod
    async def test_enum() -> None:
        """Ensure the enumeration matches the spec."""
        assert aiopjlink2.Sources.Mode.RGB.value == "1"
        assert aiopjlink2.Sources.Mode.VIDEO.value == "2"
        assert aiopjlink2.Sources.Mode.DIGITAL.value == "3"
        assert aiopjlink2.Sources.Mode.STORAGE.value == "4"
        assert aiopjlink2.Sources.Mode.NETWORK.value == "5"
        assert aiopjlink2.Sources.Mode.INTERNAL.value == "6"

    @staticmethod
    async def test_inpt() -> None:
        """Check the INPT instructions work."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=31\r"):
                mode, index = await client.sources.get()
                assert mode == client.sources.Mode.DIGITAL
                assert index == "1"

            async with server.when(b"%1INPT 21\r", respond_with=b"%1INPT=OK\r"):
                await client.sources.set(aiopjlink2.Sources.Mode.VIDEO, "1")

            # Bad response: wrong length.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=311\r"):
                    await client.sources.get()
            assert str(err.value) == "expected 2 INPT response characters"

            # Bad response: unknown input mode.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=91\r"):
                    await client.sources.get()
            assert str(err.value) == "unexpected input source mode"

    @staticmethod
    async def test_inpt_index_is_checked() -> None:
        """The index of the answer must be one the protocol has, like the indexes of `available()` are."""
        async with mock_client_server_noauth() as (server, client):
            for response in (b"%1INPT=30\r", b"%1INPT=3-\r", b"%1INPT=3 \r"):
                with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%1INPT ?\r", respond_with=response):
                        await client.sources.get()
                assert str(err.value) == "unexpected input source index"

            # Class 2 goes up to Z, and a lower case letter is read as the upper case one.
            async with server.when(b"%2INPT ?\r", respond_with=b"%2INPT=6Z\r"):
                assert await client.sources.get(pjclass=aiopjlink2.PJClass.TWO) == (
                    aiopjlink2.Sources.Mode.INTERNAL,
                    "Z",
                )
            async with server.when(b"%2INPT ?\r", respond_with=b"%2INPT=3a\r"):
                assert await client.sources.get(pjclass=aiopjlink2.PJClass.TWO) == (
                    aiopjlink2.Sources.Mode.DIGITAL,
                    "A",
                )

    @staticmethod
    async def test_inst_class1() -> None:
        """Test that available sources can be enumerated."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%1INST ?\r", respond_with=b"%1INST=11 31 32 41 52 56\r"):
                sources = await client.sources.available()

                assert len(sources) == 6

                mode, index = sources[0]
                assert mode == aiopjlink2.Sources.Mode.RGB
                assert index == "1"

                mode, index = sources[1]
                assert mode == aiopjlink2.Sources.Mode.DIGITAL
                assert index == "1"

                mode, index = sources[2]
                assert mode == aiopjlink2.Sources.Mode.DIGITAL
                assert index == "2"

                mode, index = sources[3]
                assert mode == aiopjlink2.Sources.Mode.STORAGE
                assert index == "1"

                mode, index = sources[4]
                assert mode == aiopjlink2.Sources.Mode.NETWORK
                assert index == "2"

                mode, index = sources[5]
                assert mode == aiopjlink2.Sources.Mode.NETWORK
                assert index == "6"

            # Unparsable list from the projector.
            for response in (b"%1INST=\r", b"%1INST=91\r", b"%1INST=111\r"):
                with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%1INST ?\r", respond_with=response):
                        await client.sources.available()
                assert str(err.value) == "unable to parse available sources"

    @staticmethod
    async def test_inst_innm_class2() -> None:
        """Test that available sources and their names can be enumerated."""
        async with mock_client_server_noauth() as (server, client):
            # Class 2 lists the sources like Class 1 does, so this is brief.
            async with server.when(b"%2INST ?\r", respond_with=b"%2INST=11 31 32 41 52 56\r"):
                sources = await client.sources.available(pjclass=aiopjlink2.PJClass.TWO)
                assert len(sources) == 6

            # Get the names of a display source (values taken from actual projector output).
            async with server.when(b"%2INNM ?31\r", respond_with=b"%2INNM=DVI-D\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, "1")
                assert name == "DVI-D"

            # Accept integers (because we are liberal in what we accept).
            async with server.when(b"%2INNM ?31\r", respond_with=b"%2INNM=DVI-D\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, 1)
                assert name == "DVI-D"

            # Integers above 9 are converted to letters: 11 is "B".
            async with server.when(b"%2INNM ?3B\r", respond_with=b"%2INNM=HDMI\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, 11)
                assert name == "HDMI"

            # Reject invalid indexes (before hitting the server).
            for bad_index in ("11", 0, 36):
                with pytest.raises(ValueError, match="index"):
                    await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, bad_index)

            async with (
                server.when(b"%2INST ?\r", respond_with=b"%2INST=11\r"),
                server.when(b"%2INNM ?11\r", respond_with=b"%2INNM=Computer\r"),
            ):
                named_sources = await client.sources.available_with_names()
                assert len(named_sources) == 1
                mode, index, source_name = named_sources[0]
                assert mode == aiopjlink2.Sources.Mode.RGB
                assert index == "1"
                assert source_name == "Computer"

            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2INST ?\r", respond_with=b"%2INST=30\r"):
                    await client.sources.available(pjclass=aiopjlink2.PJClass.TWO)
            assert str(err.value) == "unable to parse available sources"

            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2INST ?\r", respond_with=b"%2INST=30\r"):
                    await client.sources.available_with_names()
            assert str(err.value) == "unable to parse available sources"

    @staticmethod
    async def test_inpt_index_forms() -> None:
        """Setting a source accepts digits, letters (any case) and integers."""
        async with mock_client_server_noauth() as (server, client):
            mode = aiopjlink2.Sources.Mode.VIDEO

            # Digit as string and as int.
            async with server.when(b"%1INPT 21\r", respond_with=b"%1INPT=OK\r"):
                await client.sources.set(mode, "1")
            async with server.when(b"%1INPT 21\r", respond_with=b"%1INPT=OK\r"):
                await client.sources.set(mode, 1)

            # Lower case is converted to upper case (Class 2 sources).
            async with server.when(b"%2INPT 2A\r", respond_with=b"%2INPT=OK\r"):
                await client.sources.set(mode, "a", pjclass=aiopjlink2.PJClass.TWO)

            # Integers above 9 are converted to letters.
            async with server.when(b"%2INPT 2B\r", respond_with=b"%2INPT=OK\r"):
                await client.sources.set(mode, 11, pjclass=aiopjlink2.PJClass.TWO)

            # Invalid indexes are rejected before anything is sent.
            with pytest.raises(ValueError, match="index"):
                await client.sources.set(mode, "11")
            with pytest.raises(ValueError, match="index"):
                await client.sources.set(mode, 0)

    @staticmethod
    async def test_ires() -> None:
        """Test that the resolution of the current input can be received."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=100x200\r"):
                width, height = await client.sources.resolution()
                assert width == 100
                assert height == 200

            # `-` means there is no signal input.
            with pytest.raises(aiopjlink2.PJLinkProjectorError) as err:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=-\r"):
                    await client.sources.resolution()
            assert str(err.value) == "no signal input"

            # `*` means the signal is unknown.
            with pytest.raises(aiopjlink2.PJLinkProjectorError) as err:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=*\r"):
                    await client.sources.resolution()
            assert str(err.value) == "unknown signal"

            # Bad response from the projector.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err_unexpected_response_parameter:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=\r"):
                    width, height = await client.sources.resolution()
            assert "unable to parse resolution" in str(err_unexpected_response_parameter.value)

    @staticmethod
    async def test_rres() -> None:
        """Test that the recommended resolution for the current input can be received."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=1920x1080\r"):
                width, height = await client.sources.recommended_resolution()
                assert width == 1920
                assert height == 1080

            # Bad response from the projector.
            with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=\r"):
                    width, height = await client.sources.recommended_resolution()
            assert "unable to parse resolution" in str(err.value)

    @staticmethod
    async def test_resolution_is_exactly_two_numbers() -> None:
        """A resolution is `<width>x<height>`: more or fewer than two numbers is not a resolution."""
        async with mock_client_server_noauth() as (server, client):
            for response in (b"%2IRES=1920\r", b"%2IRES=1920x1080x60\r", b"%2IRES=axb\r", b"%2IRES=1920x\r"):
                with pytest.raises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%2IRES ?\r", respond_with=response):
                        await client.sources.resolution()
                assert "unable to parse resolution" in str(err.value)

            # The separator may be upper case.
            async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=1280X720\r"):
                assert await client.sources.recommended_resolution() == (1280, 720)
