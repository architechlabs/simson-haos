"""SRTP and SRTCP with AES_CM_128_HMAC_SHA1_80 (RFC 3711), keyed through SDP (RFC 4568)."""

from __future__ import annotations

import base64
import hmac
import secrets
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SUITE = "AES_CM_128_HMAC_SHA1_80"
TAG = 10
_REPLAY = 128


def new_key() -> bytes:
    """Sixteen bytes of master key followed by fourteen bytes of salt."""
    return secrets.token_bytes(30)


def key_params(key: bytes) -> str:
    return "inline:" + base64.b64encode(key).decode()


def parse_key_params(text: str) -> bytes:
    """Read the first inline key and ignore its lifetime."""
    if not text.startswith("inline:"):
        raise ValueError("Unsupported SRTP key method")
    value = text[7:].split("|", 1)[0].split(";", 1)[0]
    key = base64.b64decode(value + "=" * (-len(value) % 4), validate=True)
    if len(key) != 30:
        raise ValueError("Unsupported SRTP key length")
    return key


def _keystream(key: bytes, iv: int, data: bytes) -> bytes:
    return Cipher(algorithms.AES(key), modes.CTR(iv.to_bytes(16, "big"))).encryptor().update(data)


def _derive(master: bytes, label: int, size: int) -> bytes:
    salt = int.from_bytes(master[16:], "big")
    return _keystream(master[:16], (salt ^ (label << 48)) << 16, bytes(size))


def _header_size(packet: bytes) -> int:
    if len(packet) < 12 or packet[0] >> 6 != 2:
        raise ValueError("Not an RTP packet")
    size = 12 + 4 * (packet[0] & 15)
    if packet[0] & 16:
        if len(packet) < size + 4:
            raise ValueError("Truncated RTP header")
        size += 4 + 4 * struct.unpack_from("!H", packet, size + 2)[0]
    if len(packet) < size:
        raise ValueError("Truncated RTP header")
    return size


class Srtp:
    """One direction of one media stream."""

    def __init__(self, master: bytes) -> None:
        self._key = _derive(master, 0, 16)
        self._auth = _derive(master, 1, 20)
        self._salt = int.from_bytes(_derive(master, 2, 14), "big") << 16
        self._rtcp_key = _derive(master, 3, 16)
        self._rtcp_auth = _derive(master, 4, 20)
        self._rtcp_salt = int.from_bytes(_derive(master, 5, 14), "big") << 16
        self._highest: dict[int, int] = {}
        self._seen: dict[int, int] = {}
        self._rtcp_index = 0

    def _index(self, ssrc: int, sequence: int) -> int:
        highest = self._highest.get(ssrc)
        if highest is None:
            return sequence
        rollover, last = highest >> 16, highest & 0xFFFF
        if last < 0x8000:
            if sequence - last > 0x8000 and rollover:
                rollover -= 1
        elif last - 0x8000 > sequence:
            rollover += 1
        return rollover << 16 | sequence

    def _advance(self, ssrc: int, index: int) -> None:
        highest = self._highest.get(ssrc)
        if highest is None or index > highest:
            shift = _REPLAY if highest is None else index - highest
            self._seen[ssrc] = (self._seen.get(ssrc, 0) << min(shift, _REPLAY) | 1) & (1 << _REPLAY) - 1
            self._highest[ssrc] = index
        else:
            self._seen[ssrc] |= 1 << highest - index

    def protect(self, packet: bytes) -> bytes:
        size = _header_size(packet)
        sequence, ssrc = struct.unpack_from("!H4xI", packet, 2)
        index = self._index(ssrc, sequence)
        self._advance(ssrc, index)
        body = packet[:size] + _keystream(self._key, self._salt ^ ssrc << 64 ^ index << 16, packet[size:])
        return body + hmac.digest(self._auth, body + struct.pack("!I", index >> 16), "sha1")[:TAG]

    def unprotect(self, packet: bytes) -> bytes:
        """Return the plain packet. Raises ValueError when it is forged, repeated or malformed."""
        if len(packet) < 12 + TAG:
            raise ValueError("Truncated SRTP packet")
        body, tag = packet[:-TAG], packet[-TAG:]
        size = _header_size(body)
        sequence, ssrc = struct.unpack_from("!H4xI", body, 2)
        index = self._index(ssrc, sequence)
        expected = hmac.digest(self._auth, body + struct.pack("!I", index >> 16 & 0xFFFFFFFF), "sha1")[:TAG]
        if not hmac.compare_digest(tag, expected):
            raise ValueError("SRTP authentication failed")
        highest = self._highest.get(ssrc)
        if highest is not None and index <= highest:
            age = highest - index
            if age >= _REPLAY or self._seen[ssrc] >> age & 1:
                raise ValueError("Repeated SRTP packet")
        self._advance(ssrc, index)
        return body[:size] + _keystream(self._key, self._salt ^ ssrc << 64 ^ index << 16, body[size:])

    def protect_rtcp(self, packet: bytes) -> bytes:
        ssrc = struct.unpack_from("!I", packet, 4)[0]
        self._rtcp_index = self._rtcp_index + 1 & 0x7FFFFFFF
        index = self._rtcp_index
        iv = self._rtcp_salt ^ ssrc << 64 ^ index << 16
        body = packet[:8] + _keystream(self._rtcp_key, iv, packet[8:]) + struct.pack("!I", index | 0x80000000)
        return body + hmac.digest(self._rtcp_auth, body, "sha1")[:TAG]
