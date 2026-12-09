"""Version de l'application : À MODIFIER À CHAQUE PUBLICATION.

Elle est annoncée au serveur de synchronisation (en-tête X-App-Version) ; c'est avec elle que
le serveur décide si ce poste doit être mis à jour (voir app/core/update_policy.py).
"""

from __future__ import annotations

import re

APP_VERSION = "1.4.0"

_VERSION = re.compile(r"^\s*v?(\d+(?:\.\d+){0,3})")


def parse_version(text: str | None) -> tuple[int, int, int, int]:
    """(1, 4, 0, 0) pour « 1.4 » ; (0, 0, 0, 0) si absent ou illisible."""
    match = _VERSION.match(text or "")
    if match is None:
        return (0, 0, 0, 0)
    parts = [int(p) for p in match.group(1).split(".")]
    parts += [0] * (4 - len(parts))
    return (parts[0], parts[1], parts[2], parts[3])


def is_older(version: str | None, target: str | None) -> bool:
    return parse_version(version) < parse_version(target)
