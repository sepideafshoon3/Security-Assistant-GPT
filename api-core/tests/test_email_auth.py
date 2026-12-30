"""Email-verified sign-up, password reset, and the SMTP mailer."""

from __future__ import annotations

import pytest


@pytest.fixture()
def outbox(monkeypatch):
    sent: list[dict] = []

    def fake_send(to_email, code, purpose, ttl_minutes):
        sent.append({"to": to_email, "code": code, "purpose": purpose})

    monkeypatch.setattr("src.api.auth_routes.send_code_email", fake_send)
    return sent


@pytest.fixture()
def verification_on(monkeypatch):
    monkeypatch.setenv("EMAIL_VERIFICATION", "1")


def test_config_reflects_settings(client, monkeypatch):
    cfg = client.get("/auth/config").json()
    assert cfg == {
        "signup_enabled": True,
        "email_verification_required": False,
        "password_reset_enabled": True,
    }
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    assert client.get("/auth/config").json()["email_verification_required"] is True


def test_verified_signup_flow(client, outbox, verification_on):
    assert (
        client.post(
            "/auth/signup", json={"email": "a@example.com", "password": "password123"}
        ).status_code
        == 403
    )

    r = client.post("/auth/signup/request-code", json={"email": "A@Example.com"})
    assert r.status_code == 200, r.text
    assert outbox[-1]["to"] == "a@example.com"
    code = outbox[-1]["code"]

    bad = client.post(
        "/auth/signup/verify-code", json={"email": "a@example.com", "code": "000000"}
    )
    if code != "000000":
        assert bad.status_code == 400

    ok = client.post(
        "/auth/signup/verify-code", json={"email": "a@example.com", "code": code}
    )
    assert ok.status_code == 200, ok.text
    token = ok.json()["signup_token"]

    done = client.post(
        "/auth/signup/complete", json={"signup_token": token, "password": "password123"}
    )
    assert done.status_code == 201, done.text
    access = done.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me.json()["email"] == "a@example.com"

    # The code was consumed.
    again = client.post(
        "/auth/signup/verify-code", json={"email": "a@example.com", "code": code}
    )
    assert again.status_code == 400


def test_resend_cooldown(client, outbox, verification_on):
    assert (
        client.post(
            "/auth/signup/request-code", json={"email": "b@example.com"}
        ).status_code
        == 200
    )
    r = client.post("/auth/signup/request-code", json={"email": "b@example.com"})
    assert r.status_code == 429
    assert len(outbox) == 1


def test_too_many_wrong_codes_locks_the_code(client, outbox, verification_on):
    client.post("/auth/signup/request-code", json={"email": "c@example.com"})
    code = outbox[-1]["code"]
    wrong = "111111" if code != "111111" else "222222"
    for _ in range(5):
        client.post(
            "/auth/signup/verify-code", json={"email": "c@example.com", "code": wrong}
        )
    # The per-IP rate limit (5/minute) would answer 429 first; we're testing
    # the per-code attempt lock here.
    from src.security.rate_limit import limiter

    limiter.reset()
    r = client.post(
        "/auth/signup/verify-code", json={"email": "c@example.com", "code": code}
    )
    assert r.status_code == 400
    assert "Too many" in r.json()["detail"]


def test_request_code_for_existing_account_is_rejected(
    client, signup, outbox, monkeypatch
):
    signup("d@example.com")
    monkeypatch.setenv("EMAIL_VERIFICATION", "1")
    r = client.post("/auth/signup/request-code", json={"email": "d@example.com"})
    assert r.status_code == 409
    assert outbox == []


def test_email_send_failure_is_reported(client, monkeypatch, verification_on):
    from src.mail.mailer import EmailSendError

    def boom(*_a, **_k):
        raise EmailSendError("connection refused")

    monkeypatch.setattr("src.api.auth_routes.send_code_email", boom)
    r = client.post("/auth/signup/request-code", json={"email": "e@example.com"})
    assert r.status_code == 502
    # A failed send must not block an immediate retry.
    r2 = client.post("/auth/signup/request-code", json={"email": "e@example.com"})
    assert r2.status_code == 502


def test_password_reset_flow(client, signup, outbox):
    signup("f@example.com", "old-password-1")

    unknown = client.post("/auth/password/forgot", json={"email": "nobody@example.com"})
    assert unknown.status_code == 200
    assert outbox == []

    r = client.post("/auth/password/forgot", json={"email": "f@example.com"})
    assert r.status_code == 200
    assert outbox[-1]["purpose"] == "reset"
    code = outbox[-1]["code"]

    reset = client.post(
        "/auth/password/reset",
        json={"email": "f@example.com", "code": code, "new_password": "new-password-1"},
    )
    assert reset.status_code == 200, reset.text
    assert reset.json()["access_token"]

    old = client.post(
        "/auth/login", json={"email": "f@example.com", "password": "old-password-1"}
    )
    assert old.status_code == 401
    new = client.post(
        "/auth/login", json={"email": "f@example.com", "password": "new-password-1"}
    )
    assert new.status_code == 200


def test_signup_code_cannot_reset_a_password(client, signup, outbox, monkeypatch):
    monkeypatch.setenv("EMAIL_VERIFICATION", "1")
    client.post("/auth/signup/request-code", json={"email": "g@example.com"})
    code = outbox[-1]["code"]
    signup_direct_off = client.post(
        "/auth/password/reset",
        json={"email": "g@example.com", "code": code, "new_password": "whatever-123"},
    )
    assert signup_direct_off.status_code == 400


def test_mailer_uses_starttls_and_login(monkeypatch):
    from src.mail import mailer

    calls: list[str] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(f"connect {host}:{port}")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ehlo(self):
            pass

        def starttls(self, context):
            calls.append("starttls")

        def login(self, user, password):
            calls.append(f"login {user}")

        def send_message(self, msg):
            calls.append(f"send to={msg['To']} from={msg['From']}")
            assert "123456" in msg.get_body(("plain",)).get_content()

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_USER", "bot@example.com")
    monkeypatch.setenv("SMTP_PASSWORD", "app-password")

    mailer.send_code_email("user@example.com", "123456", "signup", 10)

    assert calls[0] == "connect smtp.example.com:587"
    assert "starttls" in calls
    assert "login bot@example.com" in calls
    assert calls[-1].startswith("send to=user@example.com from=")
    assert "bot@example.com" in calls[-1]


def test_mailer_without_smtp_logs_the_code(monkeypatch, caplog):
    from src.mail import mailer

    with caplog.at_level("WARNING"):
        mailer.send_code_email("user@example.com", "654321", "reset", 10)
    assert "654321" in caplog.text
