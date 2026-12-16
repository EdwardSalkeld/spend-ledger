"""Normalize common masked-card labels without inferring missing digits."""

import re

CARD_LABEL = re.compile(
    r"^\s*(?:(?:visa|mastercard|credit\s+card|debit\s+card|card)"
    r"(?:\s+ending(?:\s+in)?\s*|[\s•*xX-]*))?(\d{4})\s*$",
    re.IGNORECASE,
)


def normalize_card(value: str | None) -> str | None:
    if value is None:
        return None
    match = CARD_LABEL.fullmatch(value)
    return f"Card ending {match.group(1)}" if match else value
