#!/usr/bin/env python3
"""
One-time setup / password change.
Creates public_key.pem (used by the daily job to lock the data) and key.enc.json
(the matching private key, itself locked with your password).
Usage:  python generator/set_password.py "YourNewPassword"
Then commit both files. Old posters stay readable only with the old password.
"""
import base64, json, os, sys
from pathlib import Path
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ROOT = Path(__file__).resolve().parent.parent
pw = sys.argv[1] if len(sys.argv) > 1 else input("New password: ")
priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
(ROOT / "public_key.pem").write_bytes(priv.public_key().public_bytes(
    serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
der = priv.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
salt, iv, it = os.urandom(16), os.urandom(12), 600_000
key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=it).derive(pw.encode())
e = lambda x: base64.b64encode(x).decode()
(ROOT / "key.enc.json").write_text(json.dumps({"v": 1, "iter": it, "salt": e(salt), "iv": e(iv),
                                              "ct": e(AESGCM(key).encrypt(iv, der, None))}))
print("Wrote public_key.pem and key.enc.json — commit both, then run the workflow once.")
