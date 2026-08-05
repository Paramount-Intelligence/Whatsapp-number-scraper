import pytest
from app.phone_utils import is_valid_phone_number, normalize_phone_number


def test_normalize_pakistan_number_with_spaces():
    raw = "+92 300 1234567"
    normalized = normalize_phone_number(raw)
    assert normalized == "+923001234567"
    assert is_valid_phone_number(normalized)


def test_normalize_number_with_plus_and_parentheses():
    raw = "+1 (555) 019-2831"
    normalized = normalize_phone_number(raw)
    assert normalized == "+15550192831"
    assert is_valid_phone_number(normalized)


def test_normalize_number_with_hyphens():
    raw = "+92-300-1234567"
    normalized = normalize_phone_number(raw)
    assert normalized == "+923001234567"
    assert is_valid_phone_number(normalized)


def test_normalize_invalid_blank_or_none():
    assert normalize_phone_number("") is None
    assert normalize_phone_number(None) is None
    assert normalize_phone_number("   ") is None
    assert normalize_phone_number("abc") is None
    assert normalize_phone_number("123") is None  # Too short


def test_duplicate_normalized_comparison():
    num1 = normalize_phone_number("+92 300 1234567")
    num2 = normalize_phone_number("+92-300-1234567")
    num3 = normalize_phone_number("923001234567")

    assert num1 == num2 == num3 == "+923001234567"
