import asyncio
import hashlib
import re
import secrets
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, status, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import settings
from app.auth import hash_password, verify_password, create_access_token
from app.dependencies import require_current_user
from app.schemas import (
    ForgotPasswordRequest,
    MessageResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    SignupResponse,
    TokenResponse,
    UserLogin,
    UserResponse,
    UserSignup,
    VerifyEmailRequest,
)
from app.database.connection import get_db, init_db
from app.database.models import AuthToken, User
from app.services import email_service
from app.services.email_service import EmailDeliveryError
from app.services.persistence_service import MEDIA_TTL_HOURS, get_persistence_service
from app.api.findings import router as findings_router
from app.api.projects import router as projects_router
from app.api.repositories import router as repositories_router
from app.api.storage import router as storage_router
from app.api.test_runs import router as test_runs_router

_CLEANUP_INTERVAL_SECONDS = 1800  # 30 minutes
_VERIFY_TOKEN_TTL_MINUTES = 60 * 24  # 24 hours
_RESET_TOKEN_TTL_MINUTES = 30  # 30 minutes
_RESEND_COOLDOWN_SECONDS = 60

_ALLOWED_ORIGIN_RE = re.compile(
    r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|"
    r"https://agenticswarm-frontend[a-z0-9-]*\.vercel\.app|"
    r"https://([a-z0-9-]+\.)?shazamalsaif\.dev)$",
    re.IGNORECASE,
)


def _as_utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _hash_auth_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _resolve_frontend_base_url(request: Request) -> str:
    if settings.FRONTEND_URL:
        return settings.FRONTEND_URL
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin and _ALLOWED_ORIGIN_RE.match(origin):
        return origin
    return "https://agenticswarm-frontend.vercel.app"


def _issue_auth_token(
    db: Session,
    user_id: int,
    purpose: str,
    ttl_minutes: int,
    enforce_cooldown: bool = False,
) -> str:
    now = datetime.now(timezone.utc)
    if enforce_cooldown:
        latest = (
            db.query(AuthToken)
            .filter(
                AuthToken.user_id == user_id,
                AuthToken.purpose == purpose,
                AuthToken.used_at.is_(None),
            )
            .order_by(AuthToken.created_at.desc())
            .first()
        )
        if latest and latest.created_at is not None:
            age_seconds = (now - _as_utc(latest.created_at)).total_seconds()
            if age_seconds < _RESEND_COOLDOWN_SECONDS:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Please wait 60 seconds before requesting another email.",
                )

    # Invalidate prior unused tokens for the same user + purpose
    db.query(AuthToken).filter(
        AuthToken.user_id == user_id,
        AuthToken.purpose == purpose,
        AuthToken.used_at.is_(None),
    ).update({"used_at": now}, synchronize_session=False)

    raw_token = secrets.token_urlsafe(32)
    db.add(
        AuthToken(
            user_id=user_id,
            token_hash=_hash_auth_token(raw_token),
            purpose=purpose,
            expires_at=now + timedelta(minutes=ttl_minutes),
            created_at=now,
        )
    )
    db.flush()
    return raw_token


def _consume_auth_token(db: Session, raw_token: str, purpose: str) -> tuple[AuthToken, User]:
    now = datetime.now(timezone.utc)
    token_hash = _hash_auth_token(raw_token.strip())
    token_row = (
        db.query(AuthToken)
        .filter(
            AuthToken.token_hash == token_hash,
            AuthToken.purpose == purpose,
            AuthToken.used_at.is_(None),
        )
        .first()
    )
    if not token_row or token_row.expires_at is None or _as_utc(token_row.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This link is invalid or has expired. Please request a new email.",
        )

    user = db.query(User).filter(User.id == token_row.user_id).first()
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account not found or deactivated.",
        )
    return token_row, user


async def _screenshot_cleanup_loop() -> None:
    """Periodically strip expired screenshots/DOM/videos while keeping reports and findings."""
    while True:
        await asyncio.sleep(_CLEANUP_INTERVAL_SECONDS)
        try:
            res = await asyncio.to_thread(
                get_persistence_service().purge_expired_screenshots,
                MEDIA_TTL_HOURS,
            )
            if res.get("screenshots_removed") or res.get("videos_removed") or res.get("runs_cleaned"):
                print(f"[AgentSwarm] TTL cleanup: {res}")
        except Exception as exc:
            print(f"[AgentSwarm] TTL cleanup warning: {exc}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Application startup and shutdown events.
    Initializes PostgreSQL tables, runs idempotent migrations,
    purges legacy unowned/expired media, and schedules 12-hour TTL cleanup.
    """
    print("[AgentSwarm] Initializing database tables...")
    try:
        init_db()
        print("[AgentSwarm] Database tables verified.")
    except Exception as e:
        print(f"[AgentSwarm] Database init warning: {e}")

    try:
        cleanup = get_persistence_service().purge_expired_screenshots(max_age_hours=MEDIA_TTL_HOURS)
        if cleanup.get("screenshots_removed") or cleanup.get("videos_removed") or cleanup.get("runs_cleaned"):
            print(f"[AgentSwarm] Startup TTL cleanup: {cleanup}")
    except Exception as e:
        print(f"[AgentSwarm] Startup TTL cleanup warning: {e}")

    cleanup_task = asyncio.create_task(_screenshot_cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task
        print("[AgentSwarm] Backend shutting down.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
)

# Configure CORS so front-end (whether opened as a file or local dev server) can talk to backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    """Format Pydantic 422 validation errors into clean human-readable strings."""
    errors = []
    for err in exc.errors():
        loc = err.get("loc", [])
        field = loc[-1] if loc else ""
        msg = err.get("msg", "Invalid input")
        if "Value error, " in msg:
            msg = msg.replace("Value error, ", "")
        errors.append(f"{field}: {msg}" if field and field != "body" else msg)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": " • ".join(errors)},
    )


# ---------------------------------------------------------------------------
# Authentication Endpoints
# ---------------------------------------------------------------------------

@app.post("/api/auth/login", response_model=TokenResponse, summary="User Login")
def login(credentials: UserLogin, db: Session = Depends(get_db)):
    """Authenticate a user by email and password against PostgreSQL."""
    email_clean = str(credentials.email).strip().lower()
    try:
        user = db.query(User).filter(User.email == email_clean).first()
    except OperationalError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )

    if not user or not verify_password(credentials.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account has been deactivated",
        )

    if settings.REQUIRE_EMAIL_VERIFICATION and not getattr(user, "email_verified", True):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email not verified. Please check your inbox for the confirmation link or resend it.",
        )

    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@app.post("/api/auth/signup", response_model=SignupResponse, status_code=status.HTTP_201_CREATED, summary="User Registration")
def signup(userData: UserSignup, request: Request, db: Session = Depends(get_db)):
    """Register a new user and send a 24-hour email confirmation link when enabled."""
    email_clean = str(userData.email).strip().lower()
    now = datetime.now(timezone.utc)
    try:
        existing = db.query(User).filter(User.email == email_clean).first()
        if existing:
            if not getattr(existing, "email_verified", True):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="An account with this email already exists. Please verify your email or click Resend confirmation email.",
                )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email already exists",
            )

        require_verif = settings.REQUIRE_EMAIL_VERIFICATION
        new_user = User(
            email=email_clean,
            hashed_password=hash_password(userData.password),
            full_name=userData.full_name,
            email_verified=not require_verif,
            email_verified_at=None if require_verif else now,
        )
        db.add(new_user)
        db.flush()

        if require_verif:
            raw_token = _issue_auth_token(db, new_user.id, "verify_email", _VERIFY_TOKEN_TTL_MINUTES)
            frontend_base = _resolve_frontend_base_url(request)
            verify_url = f"{frontend_base}/verify-email?token={raw_token}"
            try:
                email_service.send_verification_email(new_user.email, verify_url, new_user.full_name)
            except EmailDeliveryError as exc:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail=str(exc),
                )
            db.commit()
            return SignupResponse(
                message="Confirmation link sent! Please check your email inbox (and Spam folder) to activate your account.",
                email=new_user.email,
                requires_verification=True,
            )

        db.commit()
        db.refresh(new_user)
    except OperationalError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )

    access_token = create_access_token(data={"sub": str(new_user.id), "email": new_user.email})
    return SignupResponse(
        message="Account created successfully.",
        email=new_user.email,
        requires_verification=False,
        access_token=access_token,
        token_type="bearer",
        user=UserResponse.model_validate(new_user),
    )


@app.post("/api/auth/verify-email", response_model=TokenResponse, summary="Verify Email Address")
def verify_email(payload: VerifyEmailRequest, db: Session = Depends(get_db)):
    """Consume a one-time email verification token, activate the account, and return a JWT."""
    try:
        token_row, user = _consume_auth_token(db, payload.token, "verify_email")
        now = datetime.now(timezone.utc)
        user.email_verified = True
        user.email_verified_at = now
        token_row.used_at = now
        db.commit()
        db.refresh(user)
    except OperationalError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )

    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@app.post("/api/auth/resend-verification", response_model=MessageResponse, summary="Resend Verification Email")
def resend_verification(payload: ResendVerificationRequest, request: Request, db: Session = Depends(get_db)):
    """Send a fresh 24-hour email confirmation link for unverified accounts."""
    generic = MessageResponse(
        message="If an unverified account exists for that email, a confirmation link has been sent."
    )
    email_clean = str(payload.email).strip().lower()
    try:
        user = db.query(User).filter(User.email == email_clean).first()
        if not user or not user.is_active or getattr(user, "email_verified", True):
            return generic

        raw_token = _issue_auth_token(
            db,
            user.id,
            "verify_email",
            _VERIFY_TOKEN_TTL_MINUTES,
            enforce_cooldown=True,
        )
        frontend_base = _resolve_frontend_base_url(request)
        verify_url = f"{frontend_base}/verify-email?token={raw_token}"
        try:
            email_service.send_verification_email(user.email, verify_url, user.full_name)
        except EmailDeliveryError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            )
        db.commit()
    except OperationalError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )
    return generic


@app.post("/api/auth/forgot-password", response_model=MessageResponse, summary="Request Password Reset Link")
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    """Send a 30-minute one-time password reset link to the user's email address."""
    generic = MessageResponse(
        message="If an account exists for that email, a password reset link has been sent."
    )
    email_clean = str(payload.email).strip().lower()
    try:
        user = db.query(User).filter(User.email == email_clean).first()
        if not user or not user.is_active:
            return generic

        raw_token = _issue_auth_token(
            db,
            user.id,
            "reset_password",
            _RESET_TOKEN_TTL_MINUTES,
            enforce_cooldown=True,
        )
        frontend_base = _resolve_frontend_base_url(request)
        reset_url = f"{frontend_base}/reset-password?token={raw_token}"
        try:
            email_service.send_password_reset_email(user.email, reset_url, user.full_name)
        except EmailDeliveryError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            )
        db.commit()
    except OperationalError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )
    return generic


@app.post("/api/auth/reset-password", response_model=MessageResponse, summary="Reset Password With Token")
def reset_password(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Consume a one-time reset token and update the user's password."""
    try:
        token_row, user = _consume_auth_token(db, payload.token, "reset_password")
        now = datetime.now(timezone.utc)
        user.hashed_password = hash_password(payload.new_password)
        if not getattr(user, "email_verified", True):
            user.email_verified = True
            user.email_verified_at = now
        token_row.used_at = now
        db.commit()
    except OperationalError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )
    return MessageResponse(
        message="Password updated successfully. You can now sign in with your new password."
    )


@app.get("/api/auth/me", response_model=UserResponse, summary="Get Current Authenticated User")
def get_current_user(current_user: User = Depends(require_current_user)):
    """Validate the incoming JWT token and return the authenticated user's profile."""
    return UserResponse.model_validate(current_user)


@app.get("/api/health", summary="Health Check")
def health_check(db: Session = Depends(get_db)):
    """Check API and PostgreSQL connectivity."""
    try:
        from sqlalchemy import text
        db.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception:
        db_status = "offline"

    return {
        "status": "online",
        "database": db_status,
        "version": settings.VERSION,
    }


# ---------------------------------------------------------------------------
# Register AgentSwarm Feature Routers
# ---------------------------------------------------------------------------
app.include_router(projects_router)
app.include_router(repositories_router)
app.include_router(findings_router)
app.include_router(test_runs_router)
app.include_router(storage_router)

# ---------------------------------------------------------------------------
# Serve Frontend Static Assets
# ---------------------------------------------------------------------------
FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"
if (FRONTEND_DIR / "index.html").is_file():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
