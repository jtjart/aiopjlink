"""Information queries (§4.10 NAME, §4.11 INF1, §4.12 INF2, §4.13 INFO, §4.14 CLSS, §4.15 SNUM, §4.16 SVER)."""

from aiopjlink2.enums import PJClass
from aiopjlink2.exceptions import PJLinkUnexpectedValueError

from ._sender import CommandSender


class Information:
    """Gathers information about the projector.

    A projector that has no information to give (no serial number, no name, ...) answers with an empty text (§4.10 -
    §4.13, §4.15, §4.16). The free-text queries report that as `None`, so it cannot be mistaken for a value.
    """

    # The queries for free text use `transmit`, not `query_status`: unlike for a status, `OK` is a legitimate answer
    # there (a projector may be called "OK"). Only `CLSS` is a status.

    def __init__(self, sender: CommandSender) -> None:
        """Initialize the information command handler."""
        self._sender = sender

    async def _query_text(self, command: str, pjclass: PJClass) -> str | None:
        """Query a free-text value.

        Returns:
            The text, or None if the projector answered with an empty text.
        """
        return await self._sender.transmit(command, "?", pjclass) or None

    async def software_version(self) -> str | None:
        """Request the software version of the projector (§4.16).

        Returns:
            The version string, formatted as the manufacturer chooses, or None if the projector has none.
        """
        return await self._query_text("SVER", PJClass.TWO)

    async def serial_number(self) -> str | None:
        """Request the projector serial number (§4.15).

        Returns:
            The serial number string, formatted as the manufacturer chooses, or None if the projector has none.
        """
        return await self._query_text("SNUM", PJClass.TWO)

    async def pjlink_class(self, pjclass: PJClass = PJClass.ONE) -> PJClass:
        """Get the PJLink class number of the projector as a `PJClass` (§4.14).

        Returns:
            The PJLink class reported by the projector.

        Raises:
            PJLinkUnexpectedValueError: The projector returned an unknown PJLink class.
        """
        try:
            return PJClass(await self._sender.query_status("CLSS", pjclass))
        except ValueError as err:
            msg = "unexpected PJLink class"
            raise PJLinkUnexpectedValueError(msg) from err

    async def other_information(self) -> str | None:
        """Query the other information the manufacturer gives about the projector or display (§4.13).

        Returns:
            The information string, or None if none is available.
        """
        return await self._query_text("INFO", PJClass.ONE)

    async def product_name(self) -> str | None:
        """Get product name information string (e.g. EPSON PU1007B/PU1007W) as in (§4.12).

        Returns:
            The product name, or None if none is available.
        """
        return await self._query_text("INF2", PJClass.ONE)

    async def manufacturer_name(self) -> str | None:
        """Get manufacturer name information string (e.g. EPSON) as in (§4.11).

        Returns:
            The manufacturer name, or None if none is available.
        """
        return await self._query_text("INF1", PJClass.ONE)

    async def projector_name(self) -> str | None:
        """Get projector name information string (e.g. EBB13648) as in (§4.10).

        Returns:
            The projector name, or None if none is available.
        """
        return await self._query_text("NAME", PJClass.ONE)
