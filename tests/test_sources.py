import unittest

import aiopjlink2
from mock_projector import mock_client_server_noauth


class SourcesGroup(unittest.IsolatedAsyncioTestCase):
    """PJLink input source control and enumeration behaves as expected."""

    async def test_enum(self) -> None:
        """Ensure the enumeration matches the spec."""
        self.assertEqual(aiopjlink2.Sources.Mode.RGB.value, "1")
        self.assertEqual(aiopjlink2.Sources.Mode.VIDEO.value, "2")
        self.assertEqual(aiopjlink2.Sources.Mode.DIGITAL.value, "3")
        self.assertEqual(aiopjlink2.Sources.Mode.STORAGE.value, "4")
        self.assertEqual(aiopjlink2.Sources.Mode.NETWORK.value, "5")
        self.assertEqual(aiopjlink2.Sources.Mode.INTERNAL.value, "6")

    async def test_inpt(self) -> None:
        """Check the INPT instructions work."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=31\r"):
                mode, index = await client.sources.get()
                self.assertEqual(mode, client.sources.Mode.DIGITAL)
                self.assertEqual(index, "1")

            async with server.when(b"%1INPT 21\r", respond_with=b"%1INPT=OK\r"):
                await client.sources.set(aiopjlink2.Sources.Mode.VIDEO, "1")

            # Bad response: wrong length.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=311\r"):
                    await client.sources.get()
            self.assertEqual(str(err.exception), "expected 2 INPT response characters")

            # Bad response: unknown input mode.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%1INPT ?\r", respond_with=b"%1INPT=91\r"):
                    await client.sources.get()
            self.assertEqual(str(err.exception), "unexpected input source mode")

    async def test_inpt_index_is_checked(self) -> None:
        """The index of the answer must be one the protocol has, like the indexes of `available()` are."""
        async with mock_client_server_noauth() as (server, client):
            for response in (b"%1INPT=30\r", b"%1INPT=3-\r", b"%1INPT=3 \r"):
                with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%1INPT ?\r", respond_with=response):
                        await client.sources.get()
                self.assertEqual(str(err.exception), "unexpected input source index")

            # Class 2 goes up to Z, and a lower case letter is read as the upper case one.
            async with server.when(b"%2INPT ?\r", respond_with=b"%2INPT=6Z\r"):
                self.assertEqual(
                    await client.sources.get(pjclass=aiopjlink2.PJClass.TWO), (aiopjlink2.Sources.Mode.INTERNAL, "Z")
                )
            async with server.when(b"%2INPT ?\r", respond_with=b"%2INPT=3a\r"):
                self.assertEqual(
                    await client.sources.get(pjclass=aiopjlink2.PJClass.TWO), (aiopjlink2.Sources.Mode.DIGITAL, "A")
                )

    async def test_inst_class1(self) -> None:
        """Test that available sources can be enumerated."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%1INST ?\r", respond_with=b"%1INST=11 31 32 41 52 56\r"):
                sources = await client.sources.available()

                self.assertEqual(len(sources), 6)

                mode, index = sources[0]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.RGB)
                self.assertEqual(index, "1")

                mode, index = sources[1]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.DIGITAL)
                self.assertEqual(index, "1")

                mode, index = sources[2]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.DIGITAL)
                self.assertEqual(index, "2")

                mode, index = sources[3]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.STORAGE)
                self.assertEqual(index, "1")

                mode, index = sources[4]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.NETWORK)
                self.assertEqual(index, "2")

                mode, index = sources[5]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.NETWORK)
                self.assertEqual(index, "6")

            # Unparsable list from the projector.
            for response in (b"%1INST=\r", b"%1INST=91\r", b"%1INST=111\r"):
                with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%1INST ?\r", respond_with=response):
                        await client.sources.available()
                self.assertEqual(str(err.exception), "unable to parse available sources")

    async def test_inst_innm_class2(self) -> None:
        """Test that available sources and their names can be enumerated."""
        async with mock_client_server_noauth() as (server, client):
            # Class 2 lists the sources like Class 1 does, so this is brief.
            async with server.when(b"%2INST ?\r", respond_with=b"%2INST=11 31 32 41 52 56\r"):
                sources = await client.sources.available(pjclass=aiopjlink2.PJClass.TWO)
                self.assertEqual(len(sources), 6)

            # Get the names of a display source (values taken from actual projector output).
            async with server.when(b"%2INNM ?31\r", respond_with=b"%2INNM=DVI-D\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, "1")
                self.assertEqual(name, "DVI-D")

            # Accept integers (because we are liberal in what we accept).
            async with server.when(b"%2INNM ?31\r", respond_with=b"%2INNM=DVI-D\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, 1)
                self.assertEqual(name, "DVI-D")

            # Integers above 9 are converted to letters: 11 is "B".
            async with server.when(b"%2INNM ?3B\r", respond_with=b"%2INNM=HDMI\r"):
                name = await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, 11)
                self.assertEqual(name, "HDMI")

            # Reject invalid indexes (before hitting the server).
            for bad_index in ("11", 0, 36):
                with self.assertRaises(ValueError):
                    await client.sources.get_source_name(aiopjlink2.Sources.Mode.DIGITAL, bad_index)

            async with (
                server.when(b"%2INST ?\r", respond_with=b"%2INST=11\r"),
                server.when(b"%2INNM ?11\r", respond_with=b"%2INNM=Computer\r"),
            ):
                named_sources = await client.sources.available_with_names()
                self.assertEqual(len(named_sources), 1)
                mode, index, source_name = named_sources[0]
                self.assertEqual(mode, aiopjlink2.Sources.Mode.RGB)
                self.assertEqual(index, "1")
                self.assertEqual(source_name, "Computer")

            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2INST ?\r", respond_with=b"%2INST=30\r"):
                    await client.sources.available(pjclass=aiopjlink2.PJClass.TWO)
            self.assertEqual(str(err.exception), "unable to parse available sources")

            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2INST ?\r", respond_with=b"%2INST=30\r"):
                    await client.sources.available_with_names()
            self.assertEqual(str(err.exception), "unable to parse available sources")

    async def test_inpt_index_forms(self) -> None:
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
            with self.assertRaises(ValueError):
                await client.sources.set(mode, "11")
            with self.assertRaises(ValueError):
                await client.sources.set(mode, 0)

    async def test_ires(self) -> None:
        """Test that the resolution of the current input can be received."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=100x200\r"):
                width, height = await client.sources.resolution()
                self.assertEqual(width, 100)
                self.assertEqual(height, 200)

            # `-` means there is no signal input.
            with self.assertRaises(aiopjlink2.PJLinkProjectorError) as err:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=-\r"):
                    await client.sources.resolution()
            self.assertEqual(str(err.exception), "no signal input")

            # `*` means the signal is unknown.
            with self.assertRaises(aiopjlink2.PJLinkProjectorError) as err:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=*\r"):
                    await client.sources.resolution()
            self.assertEqual(str(err.exception), "unknown signal")

            # Bad response from the projector.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err_unexpected_response_parameter:
                async with server.when(b"%2IRES ?\r", respond_with=b"%2IRES=\r"):
                    width, height = await client.sources.resolution()
            self.assertIn("unable to parse resolution", str(err_unexpected_response_parameter.exception))

    async def test_rres(self) -> None:
        """Test that the recommended resolution for the current input can be received."""
        async with mock_client_server_noauth() as (server, client):
            async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=1920x1080\r"):
                width, height = await client.sources.recommended_resolution()
                self.assertEqual(width, 1920)
                self.assertEqual(height, 1080)

            # Bad response from the projector.
            with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=\r"):
                    width, height = await client.sources.recommended_resolution()
            self.assertIn("unable to parse resolution", str(err.exception))

    async def test_resolution_is_exactly_two_numbers(self) -> None:
        """A resolution is `<width>x<height>`: more or fewer than two numbers is not a resolution."""
        async with mock_client_server_noauth() as (server, client):
            for response in (b"%2IRES=1920\r", b"%2IRES=1920x1080x60\r", b"%2IRES=axb\r", b"%2IRES=1920x\r"):
                with self.assertRaises(aiopjlink2.PJLinkUnexpectedValueError) as err:
                    async with server.when(b"%2IRES ?\r", respond_with=response):
                        await client.sources.resolution()
                self.assertIn("unable to parse resolution", str(err.exception))

            # The separator may be upper case.
            async with server.when(b"%2RRES ?\r", respond_with=b"%2RRES=1280X720\r"):
                self.assertEqual(await client.sources.recommended_resolution(), (1280, 720))
