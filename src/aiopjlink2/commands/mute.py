"""Audio and video mute (§4.5 AVMT, §4.6 AVMT ?)."""

from aiopjlink2.enums import PJClass
from aiopjlink2.exceptions import PJLinkUnexpectedValueError

from ._sender import CommandSender


class Mute:
    """Control audio and visual track mute status (§4.5, §4.6).

    If the mute function is individually executed or canceled for the models
    that do not have audio or video mute functions, "ERR 2" (out of parameter range) is returned.
    """

    def __init__(self, sender: CommandSender) -> None:
        """Initialize the mute command handler."""
        self._sender = sender

    async def status(self) -> tuple[bool, bool]:
        """Query the audio and video mute status (§4.6).

        Returns:
            A ``(video, audio)`` pair; each value is True when that track is muted.

        Raises:
            PJLinkUnexpectedValueError: The projector returned an unknown mute status.
        """
        mute_code = await self._sender.query_status("AVMT", PJClass.ONE)
        if mute_code == "11":
            return True, False
        if mute_code == "21":
            return False, True
        if mute_code == "31":
            return True, True
        if mute_code == "30":
            return False, False
        # Not defined as a query response (§4.6), but some projectors report "not muted" like this
        if mute_code in {"10", "20"}:
            return False, False
        msg = "unexpected mute response"
        raise PJLinkUnexpectedValueError(msg)

    async def video(self, *, mute: bool) -> None:
        """Set if the video track should be muted (True to mute, False to unmute)."""
        parameter = "1" if mute else "0"
        await self._sender.transmit_expecting_ok("AVMT", f"1{parameter}", pjclass=PJClass.ONE)

    async def audio(self, *, mute: bool) -> None:
        """Set if the audio track should be muted (True to mute, False to unmute)."""
        parameter = "1" if mute else "0"
        await self._sender.transmit_expecting_ok("AVMT", f"2{parameter}", pjclass=PJClass.ONE)

    async def both(self, *, mute: bool) -> None:
        """Set if the AV tracks should be muted (True to mute, False to unmute)."""
        parameter = "1" if mute else "0"
        await self._sender.transmit_expecting_ok("AVMT", f"3{parameter}", pjclass=PJClass.ONE)

    async def set(self, *, video: bool | None, audio: bool | None) -> None:
        """Enable or disable mute for each track (the call mirrors the output of `status`).

        Args:
            video: True to mute, False to unmute, None to leave the video track as it is.
            audio: True to mute, False to unmute, None to leave the audio track as it is.
        """
        if video is None and audio is None:
            return

        if video is not None and audio is not None and bool(video) == bool(audio):
            await self.both(mute=video)
            return

        if video is not None:
            await self.video(mute=video)
        if audio is not None:
            await self.audio(mute=audio)
