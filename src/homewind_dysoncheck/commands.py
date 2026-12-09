"""STATE-SET payloads, byte for byte as DysonFanAsync `buildStateSet`.

The text is the contract with `DysonCore.cpp`. A fan answers PUBACK for any
topic and only acts on this JSON, so the bytes must not gain spaces or a
different field order.
"""

from __future__ import annotations

import json

# Same characters as the `kHead` string in DysonCore.cpp, including the comma.
_HEAD = '{"msg":"STATE-SET","time":"2026-01-01T00:00:00Z","mode-reason":"LAPP","data":{'

REQUEST_CURRENT_STATE = '{"msg":"REQUEST-CURRENT-STATE","time":"2026-01-01T00:00:00Z"}'


def build_state_set(stage: int, power_only: bool = False) -> str:
    """Stage 0 is off. `power_only` is an ON without `fnsp`, as in the library."""
    if stage == 0:
        data = '"fpwr":"OFF","auto":"OFF"'
    elif power_only:
        data = '"fpwr":"ON","auto":"OFF","oson":"OFF"'
    else:
        data = f'"fpwr":"ON","auto":"OFF","oson":"OFF","fnsp":"{stage:04d}"'
    return _HEAD + data + "}}"


def build_hmod(value: str) -> str:
    """Same envelope as Homewind. `data` is exactly `{"hmod":"HEAT"}` or `{"hmod":"OFF"}`."""
    if value not in ("OFF", "HEAT", "AUTO"):
        raise ValueError(value)
    # The closing braces are outside the f-string: `}}` inside one would be a single `}`.
    return _HEAD + f'"hmod":"{value}"' + "}}"


def build_fields(fields: list[tuple[str, str]]) -> str:
    """Restore message: the same envelope, with the original values in a fixed order."""
    body = ",".join(f'"{key}":{json.dumps(value, ensure_ascii=False)}' for key, value in fields)
    return _HEAD + body + "}}"
