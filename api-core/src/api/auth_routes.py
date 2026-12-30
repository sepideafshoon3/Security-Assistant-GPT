from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.schemas.schemas_auth import (
    AuthConfigResponse,
    AuthResponse,
    CodeSentResponse,
    CompleteSignupRequest,
    EmailCheckRequest,
    LoginRequest,
    PasswordResetRequest,
    SignupRequest,
    SignupTokenResponse,
    UserPublic,
    VerifyCodeRequest,
)
from src.db.models import EmailVerification, User
from src.db.session import get_db
from src.mail.mailer import EmailSendError, send_code_email, smtp_configured
from src.security.audit import audit_log
from src.security.auth import (
    _get_jwt_secret,
    create_access_token,
    create_signup_token,
    decode_signup_token,
    get_current_user,
    hash_password,
    verify_password,
)
from src.security.rate_limit import LOGIN_RATE_LIMIT, SIGNUP_RATE_LIMIT, limiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])

CODE_TTL_MINUTES = 10
CODE_MAX_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60

_TRUE = ("1", "true", "yes", "on")
_FALSE = ("0", "false", "no", "off")


def _signup_enabled() -> bool:
    """SIGNUP_ENABLED=0 closes registration (e.g. once you've created your own
    account) so strangers can't run up the LLM bill. Read per request, on by
    default."""
    return os.getenv("SIGNUP_ENABLED", "1").strip().lower() not in _FALSE


def _is_dev() -> bool:
    return os.getenv("APP_ENV", "development").strip().lower() in (
        "development",
        "dev",
        "local",
    )


def _email_verification_required() -> bool:
    """EMAIL_VERIFICATION=1/0 forces it on/off. Default (auto): required as
    soon as SMTP is configured, so a fresh local checkout keeps the one-step
    sign-up and a deploy with SMTP_HOST set verifies addresses."""
    raw = os.getenv("EMAIL_VERIFICATION", "auto").strip().lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    return smtp_configured()


def _password_reset_enabled() -> bool:
    # Without SMTP the code only reaches the server log, which is fine for
    # local development but useless to a real user.
    return smtp_configured() or _is_dev()


def _now() -> datetime:
    # email_verifications stores naive UTC timestamps.
    return datetime.now(UTC).replace(tzinfo=None)


def _hash_code(email: str, purpose: str, code: str) -> str:
    key = _get_jwt_secret().encode()
    return hmac.new(
        key, f"{purpose}:{email}:{code}".encode(), hashlib.sha256
    ).hexdigest()


def _auth_response(user: User) -> AuthResponse:
    return AuthResponse(
        access_token=create_access_token(user_id=user.id),
        user=UserPublic(id=user.id, email=user.email),
    )


def _find_user(db: Session, email: str) -> User | None:
    return db.query(User).filter(User.email == email).first()


async def _issue_code(db: Session, email: str, purpose: str) -> int:
    """Create and email a fresh code. Returns the resend cooldown in seconds.

    Raises 429 if a code was sent too recently, 502 if sending failed.
    """
    latest = (
        db.query(EmailVerification)
        .filter(EmailVerification.email == email, EmailVerification.purpose == purpose)
        .order_by(EmailVerification.created_at.desc())
        .first()
    )
    now = _now()
    if latest is not None and latest.created_at is not None:
        elapsed = (now - latest.created_at).total_seconds()
        if elapsed < RESEND_COOLDOWN_SECONDS:
            wait = int(RESEND_COOLDOWN_SECONDS - elapsed) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Please wait {wait} seconds before requesting another code.",
            )

    # Only the newest code is ever valid.
    db.query(EmailVerification).filter(
        EmailVerification.email == email, EmailVerification.purpose == purpose
    ).delete()

    code = f"{secrets.randbelow(1_000_000):06d}"
    record = EmailVerification(
        email=email,
        purpose=purpose,
        code_hash=_hash_code(email, purpose, code),
        attempts=0,
        expires_at=now + timedelta(minutes=CODE_TTL_MINUTES),
        created_at=now,
    )
    db.add(record)
    db.commit()

    try:
        await run_in_threadpool(send_code_email, email, code, purpose, CODE_TTL_MINUTES)
    except EmailSendError:
        db.delete(record)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="We couldn't send the email right now. Please try again shortly.",
        ) from None

    audit_log("auth_code_sent", {"purpose": purpose})
    return RESEND_COOLDOWN_SECONDS


def _consume_code(db: Session, email: str, purpose: str, code: str) -> None:
    """Check a code; on success delete it. Raises 400 on any failure."""
    record = (
        db.query(EmailVerification)
        .filter(EmailVerification.email == email, EmailVerification.purpose == purpose)
        .order_by(EmailVerification.created_at.desc())
        .first()
    )
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="That code is invalid or has expired. Request a new one.",
    )
    if record is None or record.expires_at < _now():
        raise invalid
    if record.attempts >= CODE_MAX_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Too many wrong attempts. Request a new code.",
        )
    if not hmac.compare_digest(record.code_hash, _hash_code(email, purpose, code)):
        record.attempts += 1
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That code is incorrect.",
        )
    db.delete(record)
    db.commit()


def _create_user(db: Session, email: str, password: str) -> User:
    if _find_user(db, email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        )
    user = User(email=email, password_hash=hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        ) from None
    db.refresh(user)
    audit_log("auth_signup", {"user_id": user.id})
    return user


def _require_signup_open() -> None:
    if not _signup_enabled():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Signups are currently closed.",
        )


# ============================================================
# Config (lets the console pick the right sign-up flow)
# ============================================================


@router.get("/config", response_model=AuthConfigResponse)
def auth_config() -> AuthConfigResponse:
    return AuthConfigResponse(
        signup_enabled=_signup_enabled(),
        email_verification_required=_email_verification_required(),
        password_reset_enabled=_password_reset_enabled(),
    )


# ============================================================
# Sign-up
# ============================================================


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(SIGNUP_RATE_LIMIT)
def signup(
    request: Request,
    body: SignupRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """One-step sign-up, only while email verification is off."""
    _require_signup_open()
    if _email_verification_required():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification is required. Request a code first.",
        )
    user = _create_user(db, body.email.lower(), body.password)
    return _auth_response(user)


@router.post("/signup/request-code", response_model=CodeSentResponse)
@limiter.limit(SIGNUP_RATE_LIMIT)
async def signup_request_code(
    request: Request,
    body: EmailCheckRequest,
    db: Session = Depends(get_db),
) -> CodeSentResponse:
    _require_signup_open()
    email = body.email.lower()
    if _find_user(db, email) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email already registered"
        )
    wait = await _issue_code(db, email, "signup")
    return CodeSentResponse(resend_after=wait)


@router.post("/signup/verify-code", response_model=SignupTokenResponse)
@limiter.limit(LOGIN_RATE_LIMIT)
def signup_verify_code(
    request: Request,
    body: VerifyCodeRequest,
    db: Session = Depends(get_db),
) -> SignupTokenResponse:
    _require_signup_open()
    email = body.email.lower()
    _consume_code(db, email, "signup", body.code)
    return SignupTokenResponse(signup_token=create_signup_token(email))


@router.post(
    "/signup/complete",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit(SIGNUP_RATE_LIMIT)
def signup_complete(
    request: Request,
    body: CompleteSignupRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    _require_signup_open()
    email = decode_signup_token(body.signup_token)
    user = _create_user(db, email, body.password)
    return _auth_response(user)


# ============================================================
# Login
# ============================================================


@router.post("/login", response_model=AuthResponse)
@limiter.limit(LOGIN_RATE_LIMIT)
def login(
    request: Request,
    body: LoginRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    user = _find_user(db, body.email.lower())

    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    audit_log("auth_login", {"user_id": user.id})
    return _auth_response(user)


@router.get("/me", response_model=UserPublic)
def me(
    current_user: User = Depends(get_current_user),
) -> UserPublic:
    return UserPublic(id=current_user.id, email=current_user.email)


# ============================================================
# Password reset
# ============================================================


@router.post("/password/forgot", response_model=CodeSentResponse)
@limiter.limit(SIGNUP_RATE_LIMIT)
async def password_forgot(
    request: Request,
    body: EmailCheckRequest,
    db: Session = Depends(get_db),
) -> CodeSentResponse:
    """Always answers the same way whether or not the address has an account,
    so this endpoint can't be used to find out who is registered."""
    if not _password_reset_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Password reset by email is not available.",
        )
    email = body.email.lower()
    if _find_user(db, email) is not None:
        try:
            await _issue_code(db, email, "reset")
        except HTTPException as e:
            if e.status_code != status.HTTP_429_TOO_MANY_REQUESTS:
                raise
    return CodeSentResponse(resend_after=RESEND_COOLDOWN_SECONDS)


@router.post("/password/reset", response_model=AuthResponse)
@limiter.limit(LOGIN_RATE_LIMIT)
def password_reset(
    request: Request,
    body: PasswordResetRequest,
    db: Session = Depends(get_db),
) -> AuthResponse:
    email = body.email.lower()
    _consume_code(db, email, "reset", body.code)
    user = _find_user(db, email)
    if user is None:  # account deleted between the two steps
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="That code is invalid or has expired. Request a new one.",
        )
    user.password_hash = hash_password(body.new_password)
    db.commit()
    audit_log("auth_password_reset", {"user_id": user.id})
    return _auth_response(user)
