from __future__ import annotations

import hashlib
import secrets


def new_token() -> str:
    """Jeton aléatoire (256 bits). Affiché UNE seule fois ; seul son empreinte est stockée."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
