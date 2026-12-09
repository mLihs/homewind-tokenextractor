"""Strip secrets from a log a user will send to us."""

from __future__ import annotations

from typing import Iterable


def mask_serial(serial: str) -> str:
    if len(serial) <= 4:
        return "****"
    return ("*" * (len(serial) - 4)) + serial[-4:]


def mask_text(text: str, *, serial: str = "", secrets: Iterable[str] = ()) -> str:
    """Replace email, password, token and the local credential.

    Only values of 8 characters or more are replaced, so a short password cannot
    wipe ordinary status words such as ``OFF``. The serial keeps its last four
    characters.
    """
    for secret in sorted({s for s in secrets if s and len(s) >= 8}, key=len, reverse=True):
        text = text.replace(secret, "****")
    if serial:
        variants = {serial, serial.upper(), serial.lower()}
        for variant in variants:
            if variant:
                text = text.replace(variant, mask_serial(variant) if len(variant) > 4 else "****")
    return text
