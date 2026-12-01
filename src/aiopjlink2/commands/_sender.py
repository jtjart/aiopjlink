"""Sending one command to the projector and reading its answer the way the command groups need it."""

from collections.abc import Awaitable, Callable

from aiopjlink2._protocol import PJCommand
from aiopjlink2.enums import PJClass
from aiopjlink2.exceptions import PJLinkNotReadyError, PJLinkNotSupportedError, PJLinkUnexpectedValueError

TransmitCommand = Callable[[PJCommand], Awaitable[str]]
"""Sends one command and returns the response parameter: what `PJLink` gives to the command groups."""


class CommandSender:
    """What every command group uses to talk to the projector.

    A group is given one instead of inheriting these methods, so it only contains what is particular to its
    own commands. The sender adds to what `PJLink` transmits what the spec says about the meaning of answers
    (`ERR1` for "no lamp", `OK` where a value was asked for, ...).
    """

    def __init__(self, transmit_command: TransmitCommand) -> None:
        self._transmit_command = transmit_command

    async def transmit(
        self,
        command: str,
        parameter: str,
        pjclass: PJClass,
        *,
        not_supported_message: str | None = None,
    ) -> str:
        """Transmit a command and return the response parameter.

        The spec gives `ERR1` a specific meaning for some commands ("no lamp", "speaker not installed", ...).
        Pass that meaning as `not_supported_message` and a `PJLinkNotSupportedError` raised for this command
        carries it as its message.

        Returns:
            The response parameter.

        Raises:
            PJLinkNotSupportedError: The projector returned ERR1 for the command.
        """
        try:
            return await self._transmit_command(PJCommand(command, parameter, pjclass))
        except PJLinkNotSupportedError as err:
            # Without a command it is not the projector's `ERR1` (it is also raised for a projector that lacks
            # SHA256), so its own message is the right one.
            if not_supported_message is not None and err.command is not None:
                raise PJLinkNotSupportedError(not_supported_message, command=command) from err
            raise

    async def query_status(self, command: str, pjclass: PJClass, *, not_supported_message: str | None = None) -> str:
        """Query a status value (numbers, flags, lists - never free text) and return the response parameter.

        Some projectors answer `OK` instead of a value while they are not ready (just after a state
        change, or in standby). `OK` is not a valid answer to a query, so it is reported as `PJLinkNotReadyError`
        ("unavailable in the current state"), exactly as if the projector had said so.

        Do not use this for queries that return free text (names, serial numbers, ...): `OK` is a valid value there.
        See `transmit` for `not_supported_message`.

        Returns:
            The response parameter.

        Raises:
            PJLinkNotReadyError: The projector returned OK to a status query.
        """
        response_parameter = await self.transmit(command, "?", pjclass, not_supported_message=not_supported_message)
        if response_parameter.upper() == "OK":
            msg = "projector answered a status query with OK"
            raise PJLinkNotReadyError(msg, command=command)
        return response_parameter

    async def transmit_expecting_ok(
        self,
        command: str,
        parameter: str,
        pjclass: PJClass,
        *,
        not_supported_message: str | None = None,
    ) -> None:
        """Transmit a command and check the response is OK.

        See `transmit` for `not_supported_message`.

        Raises:
            PJLinkUnexpectedValueError: The projector did not answer OK.
        """
        response_parameter = await self.transmit(
            command,
            parameter,
            pjclass,
            not_supported_message=not_supported_message,
        )
        if response_parameter.upper() != "OK":
            msg = "expected OK response"
            raise PJLinkUnexpectedValueError(msg)
