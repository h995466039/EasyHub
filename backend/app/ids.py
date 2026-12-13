"""Opaque, immutable identifiers. IDs never encode names or ordering."""

from __future__ import annotations

import secrets


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def new_request_id() -> str:
    return f"req_{secrets.token_hex(4)}"


def new_token() -> str:
    return secrets.token_urlsafe(32)
