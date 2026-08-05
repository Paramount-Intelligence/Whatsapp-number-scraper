import re
from typing import Optional


def normalize_phone_number(raw_phone: Optional[str]) -> Optional[str]:
    """Normalizes raw phone number string into international format with leading '+'.

    Rules:
    - Strip whitespace, hyphens, parentheses, brackets, dots, and non-numeric chars except leading '+'
    - Must contain valid digits (at least 7 digits for phone numbers)
    - Always prepends '+' if missing and valid digits exist
    - Returns None if input is invalid or blank

    Examples:
    - "+92 300 1234567" -> "+923001234567"
    - "+1 (555) 019-2831" -> "+15550192831"
    - "923001234567" -> "+923001234567"
    """
    if not raw_phone:
        return None

    cleaned = raw_phone.strip()
    if not cleaned:
        return None

    # Check if leading plus exists
    has_leading_plus = cleaned.startswith("+")

    # Remove all non-digit characters
    digits_only = re.sub(r"\D", "", cleaned)

    # Minimum standard phone length (E.164 min is usually 7 digits, max 15)
    if not digits_only or len(digits_only) < 7:
        return None

    # Normalize to +<digits>
    normalized = f"+{digits_only}"
    return normalized


def is_valid_phone_number(phone: Optional[str]) -> bool:
    """Check whether a normalized phone number string is valid."""
    if not phone:
        return False
    return bool(re.match(r"^\+\d{7,15}$", phone))
