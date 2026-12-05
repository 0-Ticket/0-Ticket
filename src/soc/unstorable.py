"""Escape strings that PostgreSQL JSON and UTF-8 text cannot store (D-049)."""

import re
from typing import Any

from soc.normalize.errors import NormalizeError

_UNSTORABLE = re.compile("[\x00\ud800-\udfff]")


class EscapeCollisionError(NormalizeError):
    """A dict key collision occurred after escaping unstorable characters."""

    def __init__(self) -> None:
        super().__init__("escape_collision")


def escape_unstorable_text(value: str) -> str:
    """Replace NUL and lone UTF-16 surrogates with their six-character D-049 escapes."""
    return _UNSTORABLE.sub(lambda match: f"\\u{ord(match.group()):04x}", value)


def escape_unstorable_values(value: Any) -> Any:
    """Escape string values recursively while retaining dict keys as supplied."""
    if isinstance(value, str):
        return escape_unstorable_text(value)
    if isinstance(value, dict):
        return {key: escape_unstorable_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [escape_unstorable_values(item) for item in value]
    return value


def escape_unstorable_preserving_collisions(value: Any) -> Any:
    """Escape strings and keys, retaining original keys only in colliding dicts.

    Agent Log uses :func:`escape_unstorable` and fails closed on a key collision.
    A records result shown to a model is still useful when two source keys would
    alias after escaping, so keep those keys distinct in that dict while
    continuing to normalize its values and independent nested dicts.
    """
    if isinstance(value, str):
        return escape_unstorable_text(value)
    if isinstance(value, list):
        return [escape_unstorable_preserving_collisions(item) for item in value]
    if isinstance(value, dict):
        owners: dict[Any, Any] = {}
        collisions: set[Any] = set()
        for key in value:
            escaped_key = escape_unstorable_text(key) if isinstance(key, str) else key
            if escaped_key in owners:
                collisions.add(key)
                collisions.add(owners[escaped_key])
            else:
                owners[escaped_key] = key
        escaped: dict[Any, Any] = {}
        for key, item in value.items():
            if key in collisions:
                escaped_key = key
            elif isinstance(key, str):
                escaped_key = escape_unstorable_text(key)
            else:
                escaped_key = key
            escaped[escaped_key] = escape_unstorable_preserving_collisions(item)
        return escaped
    return value


def escape_unstorable(value: Any) -> Any:
    """Escape string values and keys recursively, failing if escaped keys collide."""
    if isinstance(value, str):
        return escape_unstorable_text(value)
    if isinstance(value, dict):
        escaped: dict[Any, Any] = {}
        for key, item in value.items():
            new_key = escape_unstorable(key)
            if new_key in escaped:
                raise EscapeCollisionError
            escaped[new_key] = escape_unstorable(item)
        return escaped
    if isinstance(value, list):
        return [escape_unstorable(item) for item in value]
    return value
