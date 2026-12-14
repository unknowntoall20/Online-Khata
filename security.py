import hashlib
import hmac
import os
import secrets
import time

import jwt

TOKEN_HOURS = 12


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
    return f"pbkdf2${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 240_000)
        return hmac.compare_digest(calc.hex(), digest_hex)
    except Exception:
        return False


def _secret(conn) -> str:
    env = os.getenv("JWT_SECRET", "").strip()
    if env:
        return env
    row = conn.execute("SELECT value FROM settings WHERE key='jwt_secret'").fetchone()
    if row:
        return row["value"]
    value = secrets.token_hex(32)
    conn.execute("INSERT INTO settings(key, value) VALUES('jwt_secret', ?)", (value,))
    conn.commit()
    return value


def make_token(conn, owner_id: int) -> str:
    payload = {"sub": str(owner_id), "exp": int(time.time()) + TOKEN_HOURS * 3600}
    return jwt.encode(payload, _secret(conn), algorithm="HS256")


def read_token(conn, token: str):
    try:
        data = jwt.decode(token, _secret(conn), algorithms=["HS256"])
        return int(data["sub"])
    except Exception:
        return None
