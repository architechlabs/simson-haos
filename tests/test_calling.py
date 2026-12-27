import base64
import hashlib
import json

import pytest

from conftest import pure

model = pure("model")
resolve = pure("resolve")
credential = pure("credential")

TENANT = "11111111-1111-4111-8111-111111111111"
SITE = "22222222-2222-4222-8222-222222222222"

SNAPSHOT = {
    "nodes": [{"id": "n", "display_name": "Home"}],
    "endpoints": [
        {"id": "desk", "extension": "1201", "display_name": "Desk", "node_id": "n", "desired_enabled": True},
        {"id": "hall", "extension": "1202", "display_name": "Hall", "node_id": "n", "desired_enabled": True},
        {"id": "trunk", "extension": "1701", "display_name": "Office trunk", "node_id": "n", "desired_enabled": True, "gateway": True},
        {"id": "wa", "extension": "1702", "display_name": "Gateway 2", "node_id": "n", "desired_enabled": True, "gateway": True},
    ],
    "gateway_route_sets": [{"node_id": "n", "routes": [
        {"id": "r1", "enabled": True, "gateway_endpoint_id": "trunk", "outbound": {"access_prefix": "9", "source_ids": ["desk"]},
         "inbound": {"number": "+912233445566", "stages": [{"ring_seconds": 20, "targets": ["hall", "desk"]}]}},
        {"id": "r2", "enabled": True, "gateway_endpoint_id": "wa", "outbound": {"access_prefix": "*81", "source_ids": ["desk", "hall"]}},
    ]}],
}
PRESENCE = {"endpoints": [{"endpoint_id": "trunk", "state": "online"}, {"endpoint_id": "desk", "state": "offline"}, {"endpoint_id": "hall", "state": "online"}]}
NUMBERS = {
    "items": [{"id": "c1", "number": "+912233445566", "source": "carrier"},
              {"id": "c2", "number": "+918000000001", "source": "airtel", "airtel": {"gateway_configured": True, "access_code": "*8600011"}}],
    "whatsapp": [{"id": "w1", "number": "+919000000001", "name": "Reception", "calling_enabled": True, "gateway_endpoint_id": "wa"}],
}


def workspace():
    extensions = model.build_extensions(SNAPSHOT, PRESENCE)
    carrier, whatsapp = model.parse_numbers(NUMBERS["items"]), model.parse_whatsapp(NUMBERS)
    return model.Workspace(nodes={"n": "Home"}, extensions=extensions, numbers=carrier, whatsapp=whatsapp, media_node_id="media",
                           outbound_routes=model.outbound_routes(SNAPSHOT, extensions, carrier, whatsapp),
                           inbound=model.inbound_phones(SNAPSHOT, extensions))


def test_every_outgoing_line_says_what_it_is():
    lines = {line["id"]: line for line in workspace().outbound_routes}
    assert (lines["r1"]["kind"], lines["r1"]["name"], lines["r1"]["number"], lines["r1"]["online"]) == ("trunk", "Office trunk", "+912233445566", True)
    assert (lines["r2"]["kind"], lines["r2"]["name"], lines["r2"]["number"]) == ("whatsapp", "WhatsApp Reception", "+919000000001")
    assert lines["r2"]["gateway_id"] == "wa"
    assert (lines["c2"]["kind"], lines["c2"]["gateway_id"], lines["c2"]["prefix"]) == ("airtel", None, "*8600011")


def test_numbers_know_which_phones_they_ring():
    assert workspace().inbound == {"+912233445566": ["1202", "1201"]}


def test_a_call_to_an_extension_or_an_outside_number():
    ws = workspace()
    inside = resolve.plan_any_call(ws, "1202", caller="1201")
    assert (inside.node_id, inside.source_id, inside.target_id, inside.route_id, inside.number) == ("media", "desk", "hall", None, None)
    outside = resolve.plan_any_call(ws, "+91 98765-43210", caller="1201", line="Office trunk")
    assert (outside.source_id, outside.target_id, outside.route_id, outside.number) == ("desk", "trunk", "r1", "+919876543210")
    assert resolve.plan_any_call(ws, "00919876543210", caller="1202", line="*81").route_id == "r2"


def test_the_line_and_the_calling_phone_are_found_when_they_are_left_out():
    ws = workspace()
    # 1202 is online, so it is the default phone. Only WhatsApp allows it.
    assert resolve.plan_any_call(ws, "+919876543210").route_id == "r2"
    # The trunk allows only 1201, which takes over when no phone was named.
    assert resolve.plan_any_call(ws, "+919876543210", line="r1").source_extension == "1201"


@pytest.mark.parametrize(("target", "options", "message"), [
    ("9876543210", {}, "country code"),
    ("+919876543210", {"caller": "1202", "line": "Office trunk"}, "not allowed"),
    ("+919876543210", {"line": "Nowhere"}, "no outgoing line"),
    ("+919876543210", {"caller": "1201", "line": "c2"}, r"\*8600011\+919876543210"),
    ("", {}, "Enter"),
])
def test_refusals_explain_what_to_do(target, options, message):
    with pytest.raises(resolve.ResolveError, match=message):
        resolve.plan_any_call(workspace(), target, **options)


def seal(public_key: str, secret: str, context: str) -> dict:
    """What the Simson service does with a new password."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    encode = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    recipient = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), base64.urlsafe_b64decode(public_key + "="))
    once = ec.generate_private_key(ec.SECP256R1())
    data = context.encode()
    key = HKDF(hashes.SHA256(), 32, hashlib.sha256(data).digest(), b"simson/sip-credential/one-time/v1").derive(once.exchange(ec.ECDH(), recipient))
    point = once.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"algorithm": "P256-HKDF-SHA256-AES256GCM", "associated_data": context, "ephemeral_public_key": encode(point),
            "nonce": encode(b"n" * 12), "ciphertext": encode(AESGCM(key).encrypt(b"n" * 12, secret.encode(), data))}


def test_a_new_password_opens_only_for_its_own_line():
    pytest.importorskip("cryptography")
    key = credential.CredentialKey()
    assert len(key.public_key) == 87
    result = {"revision": 3, "credential_envelope": seal(key.public_key, "a-long-password", f"simson:sip-credential:v1:{TENANT}:{SITE}:desk:3")}
    assert key.open(json.loads(json.dumps(result)), TENANT, SITE, "desk") == "a-long-password"
    with pytest.raises(ValueError):
        key.open(result, TENANT, SITE, "hall")
