"""Signed map packages (build spec section 8, rule 6; FMS-SEC-03).

The FMS signs what identifies a map package (its mapId, the floor's map sequence and the package's sha256)
with an Ed25519 key. Robots hold the public key (GET /api/map/signing-key/, set when a robot is provisioned)
and refuse a package whose signature does not verify, or whose sequence is not newer than the last they
took. The sequence counts every move of the floor's current map, rollbacks included, so rolling back is
newer too.

The private key is FLEET_MAP_SIGNING_KEY: 32 bytes, base64. Without it, and only in development, a key is
derived from SECRET_KEY so development and tests need no setup; outside development (ENVIRONMENT) the FMS
refuses to sign without one."""
import base64
import hashlib

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _private():
    raw = getattr(settings, 'FLEET_MAP_SIGNING_KEY', '')
    if raw:
        seed = base64.b64decode(raw)
        if len(seed) != 32:
            raise ImproperlyConfigured('FLEET_MAP_SIGNING_KEY must be 32 bytes, base64.')
    elif settings.ENVIRONMENT == 'development':
        seed = hashlib.sha256(('fleet map signing ' + settings.SECRET_KEY).encode()).digest()
    else:
        raise ImproperlyConfigured('Set FLEET_MAP_SIGNING_KEY to sign map packages.')
    return Ed25519PrivateKey.from_private_bytes(seed)


def message(map_id, sequence, sha256):
    return f'{map_id}|{sequence}|{sha256}'.encode()


def sign(map_id, sequence, sha256):
    return base64.b64encode(_private().sign(message(map_id, sequence, sha256))).decode()


def public_key_b64():
    return base64.b64encode(_private().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()


def verify(public_key_b64_, map_id, sequence, sha256, signature_b64):
    """What a robot does: True if the signature is the FMS's over this package."""
    try:
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64_))
        key.verify(base64.b64decode(signature_b64), message(map_id, sequence, sha256))
        return True
    except Exception:  # any failure to verify is a refusal
        return False
