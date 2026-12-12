"""Generate the Ed25519 keypair for the orchestrator -> Tool Router call token
(PV-AUTH-04). Prints two env lines:

  CALL_TOKEN_PRIVATE_KEY=...  -> services/orchestrator/.env ONLY
  CALL_TOKEN_PUBLIC_KEY=...   -> services/tool-router/.env

Never give the private key to the Tool Router: the whole point is that the
router can verify tokens but not mint them.
"""

import base64

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

key = Ed25519PrivateKey.generate()
private_raw = key.private_bytes(
    serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
)
public_raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
print(f"CALL_TOKEN_PRIVATE_KEY={base64.b64encode(private_raw).decode()}")
print(f"CALL_TOKEN_PUBLIC_KEY={base64.b64encode(public_raw).decode()}")
