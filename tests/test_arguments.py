"""A `PJLink` with an unusable argument is refused when it is made: nothing is connected to, and nothing is sent."""

import unittest

import aiopjlink2
from mock_projector import LOCALHOST


class ArgumentTests(unittest.TestCase):
    def test_timeout_must_be_positive(self) -> None:
        """A deadline of zero or less would fail every command with a misleading "did not accept the connection"."""
        for bad in (0, -1, -0.5):
            with self.subTest(timeout_seconds=bad), self.assertRaises(ValueError) as err:
                aiopjlink2.PJLink(address=LOCALHOST, timeout_seconds=bad)
            self.assertEqual(str(err.exception), "timeout_seconds must be positive")

    def test_port_must_be_a_tcp_port(self) -> None:
        for bad in (0, -1, 65536):
            with self.subTest(port=bad), self.assertRaises(ValueError) as err:
                aiopjlink2.PJLink(address=LOCALHOST, port=bad)
            self.assertEqual(str(err.exception), "port must be between 1 and 65535")

    def test_the_limits_themselves_are_accepted(self) -> None:
        for port in (1, 65535):
            with self.subTest(port=port):
                aiopjlink2.PJLink(address=LOCALHOST, port=port)
        aiopjlink2.PJLink(address=LOCALHOST, timeout_seconds=0.001)

    def test_the_defaults_are_accepted(self) -> None:
        link = aiopjlink2.PJLink(address=LOCALHOST)
        self.assertTrue(link.persistent)
