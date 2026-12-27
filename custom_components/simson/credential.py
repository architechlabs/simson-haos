"""Open a SIP password that Simson sealed for this Home Assistant only."""

from __future__ import annotations

import base64
import hashlib
from typing import Any

_ALGORITHM = "P256-HKDF-SHA256-AES256GCM"
_INFO = b"simson/sip-credential/one-time/v1"


def _decode(value: Any) -> bytes:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("Invalid sealed password")
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


class CredentialKey:
    """A key that exists for one request and is never stored."""

    def __init__(self) -> None:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        self._private = ec.generate_private_key(ec.SECP256R1())
        point = self._private.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        self.public_key = base64.urlsafe_b64encode(point).rstrip(b"=").decode()

    def open(self, credential: dict[str, Any], tenant: str, site: str, endpoint: str) -> str:
        """Return the password, or raise ValueError when it belongs to another line."""
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF

        envelope = credential.get("credential_envelope") or {}
        context = f"simson:sip-credential:v1:{tenant}:{site}:{endpoint}:{credential.get('revision')}"
        if envelope.get("algorithm") != _ALGORITHM or envelope.get("associated_data") != context:
            raise ValueError("The sealed password does not match this line")
        data = context.encode()
        sender = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _decode(envelope.get("ephemeral_public_key")))
        key = HKDF(hashes.SHA256(), 32, hashlib.sha256(data).digest(), _INFO).derive(self._private.exchange(ec.ECDH(), sender))
        try:
            return AESGCM(key).decrypt(_decode(envelope.get("nonce")), _decode(envelope.get("ciphertext")), data).decode()
        except InvalidTag:
            raise ValueError("The sealed password could not be opened") from None
