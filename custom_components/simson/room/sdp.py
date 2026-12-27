"""The part of SDP that Simson phones use: G.711 audio and H.264 video, with SDES keys."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from .srtp import SUITE, key_params, parse_key_params

DIRECTIONS = ("sendrecv", "sendonly", "recvonly", "inactive")
_REVERSED = {"sendonly": "recvonly", "recvonly": "sendonly"}


@dataclass
class Media:
    kind: str
    port: int
    protocol: str
    payloads: list[int]
    address: str = ""
    direction: str = "sendrecv"
    codecs: dict[int, str] = field(default_factory=dict)
    formats: dict[int, str] = field(default_factory=dict)
    crypto: list[tuple[str, bytes]] = field(default_factory=list)  # (tag, key) for the supported suite
    rtcp_mux: bool = False

    @property
    def secure(self) -> bool:
        return "SAVP" in self.protocol

    def payload(self, codec: str) -> int | None:
        """The payload number of a codec, preferring H.264 with packetization mode 1."""
        found = [number for number in self.payloads if self.codecs.get(number, "").upper().startswith(codec.upper() + "/")]
        if codec == "PCMU" and 0 in self.payloads and 0 not in found:
            found.insert(0, 0)
        found.sort(key=lambda number: codec == "H264" and "packetization-mode=1" not in self.formats.get(number, ""))
        return found[0] if found else None


def reverse(direction: str) -> str:
    return _REVERSED.get(direction, direction)


def parse(body: bytes | str) -> list[Media]:
    text = body.decode("utf-8", "replace") if isinstance(body, bytes) else body
    if len(text) > 65536 or not text.startswith("v=0"):
        raise ValueError("Not a session description")
    address, session_direction = "", "sendrecv"
    result: list[Media] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        kind, _, value = line.partition("=")
        media = result[-1] if result else None
        if kind == "c":
            match = re.fullmatch(r"IN IP4 (\d{1,3}(?:\.\d{1,3}){3})(?:/.*)?", value.strip())
            if match and media:
                media.address = match[1]
            elif match:
                address = match[1]
        elif kind == "m":
            parts = value.split()
            if len(parts) < 4 or len(result) >= 8:
                raise ValueError("Unsupported media line")
            result.append(Media(parts[0], int(parts[1].split("/")[0]), parts[2],
                                [int(item) for item in parts[3:] if item.isdecimal()], address, session_direction))
        elif kind == "a":
            name, _, detail = value.strip().partition(":")
            if name in DIRECTIONS:
                if media:
                    media.direction = name
                else:
                    session_direction = name
            elif media is None:
                continue
            elif name == "rtcp-mux":
                media.rtcp_mux = True
            elif name in ("rtpmap", "fmtp"):
                number, _, description = detail.partition(" ")
                if number.isdecimal():
                    (media.codecs if name == "rtpmap" else media.formats)[int(number)] = description.strip()
            elif name == "crypto":
                parts = detail.split()
                if len(parts) >= 3 and parts[1] == SUITE:
                    try:
                        media.crypto.append((parts[0], parse_key_params(parts[2])))
                    except ValueError:
                        continue
    return result


def _lines(media: Media) -> list[str]:
    rows = [f"m={media.kind} {media.port} {media.protocol} {' '.join(map(str, media.payloads))}"]
    if not media.port:
        return rows
    rows.append(f"c=IN IP4 {media.address}")
    for number in media.payloads:
        if number in media.codecs:
            rows.append(f"a=rtpmap:{number} {media.codecs[number]}")
        if number in media.formats:
            rows.append(f"a=fmtp:{number} {media.formats[number]}")
    if media.kind == "audio":
        rows.append("a=ptime:20")
    else:
        rows += [f"a=rtcp-fb:{media.payloads[0]} nack pli", f"a=rtcp-fb:{media.payloads[0]} ccm fir"]
    rows += [f"a=crypto:{tag} {SUITE} {key_params(key)}" for tag, key in media.crypto]
    if media.rtcp_mux:
        rows.append("a=rtcp-mux")
    rows.append(f"a={media.direction}")
    return rows


def build(address: str, session: int, version: int, media: list[Media]) -> bytes:
    rows = ["v=0", f"o=simson {session} {version} IN IP4 {address}", "s=Simson", f"c=IN IP4 {address}", "t=0 0"]
    for item in media:
        rows += _lines(item)
    return ("\r\n".join(rows) + "\r\n").encode()


def audio(port: int, address: str, key: bytes | None, *, tag: str = "1", tones: int = 101) -> Media:
    return Media("audio", port, "RTP/SAVP" if key else "RTP/AVP", [0, tones], address, "sendrecv",
                 {0: "PCMU/8000", tones: "telephone-event/8000"}, {tones: "0-16"}, [(tag, key)] if key else [], True)


def video(port: int, address: str, key: bytes | None, *, tag: str = "1", payload: int = 96, direction: str = "sendrecv") -> Media:
    return Media("video", port, "RTP/SAVP" if key else "RTP/AVP", [payload], address, direction,
                 {payload: "H264/90000"}, {payload: "profile-level-id=42e01f;packetization-mode=1;level-asymmetry-allowed=1"},
                 [(tag, key)] if key else [], True)


def rejected(offered: Media) -> Media:
    """Decline one offered line. Its position must stay in the answer."""
    return Media(offered.kind, 0, offered.protocol, offered.payloads[:1] or [0])
