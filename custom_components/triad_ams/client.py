"""Async TCP client for the Triad AMS. One short session per refresh or command, never kept open.

The AMS is known to hang up under unfriendly clients and Control4 holds its own connection, so this
client opens a connection only when it has something to say, serialises everything behind one lock,
and closes right after.
"""
from __future__ import annotations

import asyncio
import logging

from . import protocol
from .protocol import OutputState, VolumeCurve

_LOGGER = logging.getLogger(__name__)

CONNECT_TIMEOUT = 4.0
REPLY_TIMEOUT = 2.0
WRITE_SETTLE = 0.25           # pause after each SET frame: a frame sent right after a source change was ignored by the amp


class TriadError(Exception):
    """Could not talk to the amp."""


class TriadClient:
    def __init__(self, host: str, port: int, curve: VolumeCurve | None = None) -> None:
        self.host = host
        self.port = port
        self.curve = curve or VolumeCurve()
        self._lock = asyncio.Lock()

    async def _open(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        try:
            return await asyncio.wait_for(asyncio.open_connection(self.host, self.port), CONNECT_TIMEOUT)
        except (OSError, asyncio.TimeoutError) as err:
            raise TriadError(f"Cannot connect to {self.host}:{self.port}: {err}") from err

    @staticmethod
    async def _exchange(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, frame: bytes) -> str:
        """Send one frame and read its null terminated reply. Returns '' if the amp stays silent."""
        writer.write(frame)
        await writer.drain()
        try:
            data = await asyncio.wait_for(reader.readuntil(b"\x00"), REPLY_TIMEOUT)
        except asyncio.TimeoutError:
            return ""
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError) as err:
            raise TriadError(f"Connection lost: {err}") from err
        return data.decode("latin-1").strip("\x00").strip()

    async def _run(self, frames: list[bytes], write: bool = False) -> list[str]:
        """Send frames in order, one reply each, on one connection.

        Not every AMS firmware is known to answer several commands per connection. If the amp goes silent
        (or hangs up) after a frame, that frame is retried once on a fresh connection, so the worst case is
        one short connection per frame, which is exactly how the amp was verified. If the amp stays silent on
        the fresh connection too, the session stops with TriadError instead of waiting out every frame.
        """
        async with self._lock:
            reader, writer = await self._open()
            try:
                replies: list[str] = []
                for frame in frames:
                    reply = ""
                    try:
                        reply = await self._exchange(reader, writer, frame)
                    except (TriadError, OSError):
                        pass
                    if not reply:
                        self._close(writer)
                        reader, writer = await self._open()
                        reply = await self._exchange(reader, writer, frame)
                        if not reply:
                            raise TriadError(f"Amp did not answer {frame.hex(' ')}")
                    replies.append(reply)
                    if write:
                        await asyncio.sleep(WRITE_SETTLE)
                return replies
            except (OSError, ConnectionError) as err:
                raise TriadError(f"Communication error: {err}") from err
            finally:
                self._close(writer)

    @staticmethod
    def _close(writer: asyncio.StreamWriter) -> None:
        try:
            writer.close()
        except (OSError, RuntimeError):
            pass

    async def read_outputs(self, outputs: list[int]) -> dict[int, OutputState]:
        """Read source, volume and mute of the given 1-based outputs in one session."""
        frames: list[bytes] = []
        owners: list[int] = []
        for out in outputs:
            for cmd in (protocol.CMD_SOURCE, protocol.CMD_VOLUME, protocol.CMD_MUTE):
                frames.append(protocol.get_frame(cmd, out))
                owners.append(out)
        replies = await self._run(frames)
        states = {out: OutputState() for out in outputs}
        for out, reply in zip(owners, replies, strict=True):
            if not protocol.parse_reply(reply, states[out], out):
                _LOGGER.debug("Unparsed reply for Out[%d]: %r", out, reply)
        for state in states.values():
            if state.volume_db is not None:
                state.volume_value = self.curve.to_value(state.volume_db)
        return states

    async def read_eq(self, outputs: list[int]) -> dict[int, dict[str, float | None]]:
        """Read bass, treble and balance (dB) of the given 1-based outputs in one session.

        A value the amp did not answer, or that could not be parsed, is None.
        """
        frames: list[bytes] = []
        owners: list[tuple[int, str]] = []
        for out in outputs:
            for kind in protocol.EQ_KINDS:
                frames.append(protocol.eq_get_frame(kind, out))
                owners.append((out, kind))
        replies = await self._run(frames)
        result: dict[int, dict[str, float | None]] = {out: {} for out in outputs}
        for (out, kind), reply in zip(owners, replies, strict=True):
            value = protocol.parse_eq(kind, reply, out)
            if value is None:
                _LOGGER.debug("Unparsed %s reply for Out[%d]: %r", kind, out, reply)
            result[out][kind] = value
        return result

    async def read_loudness(self, outputs: list[int]) -> dict[int, bool | None]:
        """Loudness on/off of the given 1-based outputs in one session. None where the amp gave no usable answer."""
        replies = await self._run([protocol.loudness_get_frame(out) for out in outputs])
        return {out: protocol.parse_loudness(reply, out) for out, reply in zip(outputs, replies, strict=True)}

    async def read_mono(self, outputs: list[int]) -> dict[int, bool | None]:
        """Stereo/mono (True = mono, False = stereo) of the given 1-based outputs in one session."""
        replies = await self._run([protocol.mono_get_frame(out) for out in outputs])
        return {out: protocol.parse_mono(reply, out) for out, reply in zip(outputs, replies, strict=True)}

    async def read_peq(self, outputs: list[int]) -> dict[int, dict[str, float | None]]:
        """Read 5-band PEQ gains (dB) of the given 1-based outputs in one session."""
        frames: list[bytes] = []
        owners: list[tuple[int, str]] = []
        for out in outputs:
            for kind in protocol.PEQ_KINDS:
                frames.append(protocol.peq_get_frame(kind, out))
                owners.append((out, kind))
        replies = await self._run(frames)
        result: dict[int, dict[str, float | None]] = {out: {} for out in outputs}
        for (out, kind), reply in zip(owners, replies, strict=True):
            value = protocol.parse_peq(kind, reply, out)
            if value is None:
                _LOGGER.debug("Unparsed %s reply for Out[%d]: %r", kind, out, reply)
            result[out][kind] = value
        return result

    async def read_peq_config(self, outputs: list[int]) -> tuple[dict[int, dict[str, str | None]], dict[int, dict[str, str | None]]]:
        """Read 5-band PEQ center frequencies and Q factors of the given outputs."""
        frames: list[bytes] = []
        owners: list[tuple[str, int, str]] = []
        for out in outputs:
            for kind in protocol.PEQ_FREQ_KINDS:
                frames.append(protocol.peq_freq_get_frame(kind, out))
                owners.append(("freq", out, kind))
            for kind in protocol.PEQ_Q_KINDS:
                frames.append(protocol.peq_q_get_frame(kind, out))
                owners.append(("q", out, kind))
        replies = await self._run(frames)
        freqs: dict[int, dict[str, str | None]] = {out: {} for out in outputs}
        qs: dict[int, dict[str, str | None]] = {out: {} for out in outputs}
        for (section, out, kind), reply in zip(owners, replies, strict=True):
            if section == "freq":
                freqs[out][kind] = protocol.parse_peq_freq(kind, reply, out)
            else:
                qs[out][kind] = protocol.parse_peq_q(kind, reply, out)
        return freqs, qs

    async def read_limits(self, outputs: list[int]) -> tuple[dict[int, int | None], dict[int, int | None]]:
        """Read Max Volume and Turn-on Volume (converted to 0..100 scale via VolumeCurve)."""
        frames: list[bytes] = []
        owners: list[tuple[str, int]] = []
        for out in outputs:
            frames.append(protocol.max_volume_get_frame(out))
            owners.append(("max", out))
            frames.append(protocol.turn_on_volume_get_frame(out))
            owners.append(("turn_on", out))
        replies = await self._run(frames)
        max_vol: dict[int, int | None] = {out: None for out in outputs}
        turn_on: dict[int, int | None] = {out: None for out in outputs}
        for (which, out), reply in zip(owners, replies, strict=True):
            if which == "max":
                db = protocol.parse_max_volume(reply, out)
                max_vol[out] = self.curve.to_value(db) if db is not None else None
            else:
                db = protocol.parse_turn_on_volume(reply, out)
                turn_on[out] = self.curve.to_value(db) if db is not None else None
        return max_vol, turn_on

    async def read_groups(self, outputs: list[int]) -> dict[int, str | None]:
        """Read hardware group assignment for each output."""
        replies = await self._run([protocol.group_get_frame(out) for out in outputs])
        return {out: protocol.parse_group(reply, out) for out, reply in zip(outputs, replies, strict=True)}

    async def read_input_gains(self, inputs: list[int]) -> dict[int, float | None]:
        """Read input gain (0..12 dB) for each configured 1-based input."""
        if not inputs:
            return {}
        replies = await self._run([protocol.input_gain_get_frame(inp) for inp in inputs])
        return {inp: protocol.parse_input_gain(reply, inp) for inp, reply in zip(inputs, replies, strict=True)}

    async def write(self, frames: list[bytes]) -> list[str]:
        """Send set frames; raises TriadError if the amp answers 'Command error' or nothing."""
        replies = await self._run(frames, write=True)
        for frame, reply in zip(frames, replies, strict=True):
            self._learn_volume(frame, reply)
        for frame, reply in zip(frames, replies, strict=True):
            if not reply or protocol.is_error(reply):
                raise TriadError(f"Amp rejected {frame.hex(' ')}: {reply!r}")
        return replies

    def _learn_volume(self, frame: bytes, reply: str) -> None:
        """A volume (or limit) SET reply carries the exact dB of the value just written: remember it."""
        if len(frame) != 7 or frame[3] != 0x03:
            return
        out = frame[5] + 1
        if frame[4] == protocol.CMD_VOLUME:
            parsed = protocol.parse_set_volume(reply)
            if parsed and parsed[0] == out:
                self.curve.learn(frame[6], parsed[1])
        elif frame[4] == protocol.CMD_MAX_VOLUME:
            db = protocol.parse_max_volume(reply, out)
            if db is not None:
                self.curve.learn(frame[6], db)
        elif frame[4] == protocol.CMD_TURN_ON_VOLUME:
            db = protocol.parse_turn_on_volume(reply, out)
            if db is not None:
                self.curve.learn(frame[6], db)
