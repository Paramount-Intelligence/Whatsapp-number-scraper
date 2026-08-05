from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from app.auth import safe_compare
from app.config import settings
from app.main import app

client = TestClient(app)


def test_safe_compare():
    assert safe_compare("secret123", "secret123") is True
    assert safe_compare("secret123", "wrongtoken") is False
    assert safe_compare("", "secret123") is False
    assert safe_compare("secret123", "") is False


def test_admin_token_auth():
    settings.ADMIN_TOKEN = "test_admin_secret_98765"

    # Correct token via header
    response = client.get("/admin/qr", headers={"X-Admin-Token": "test_admin_secret_98765"})
    assert response.status_code in [200, 404]  # 200 logged in or 404 missing qr file, but NOT 401/403

    # Incorrect token
    response_bad = client.get("/admin/qr", headers={"X-Admin-Token": "invalid_secret"})
    assert response_bad.status_code == 401

    # Missing token
    response_missing = client.get("/admin/qr")
    assert response_missing.status_code == 401


def test_export_token_auth():
    settings.EXPORT_TOKEN = "test_export_secret_12345"

    # Correct token
    response = client.get("/export.csv", headers={"X-Export-Token": "test_export_secret_12345"})
    assert response.status_code == 200
    assert "phone_number" in response.text

    # Incorrect token
    response_bad = client.get("/export.csv", headers={"X-Export-Token": "wrong_export_token"})
    assert response_bad.status_code == 401
