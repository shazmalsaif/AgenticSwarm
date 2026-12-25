import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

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
from app.schemas import UserLogin, UserSignup, UserResponse, TokenResponse
from app.database.connection import get_db, init_db
from app.database.models import User
from app.services.persistence_service import MEDIA_TTL_HOURS, get_persistence_service
from app.api.findings import router as findings_router
from app.api.projects import router as projects_router
from app.api.repositories import router as repositories_router
from app.api.storage import router as storage_router
from app.api.test_runs import router as test_runs_router

_CLEANUP_INTERVAL_SECONDS = 1800  # 30 minutes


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
    Initializes PostgreSQL tables, runs idempotent user_id migrations,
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

    access_token = create_access_token(data={"sub": str(user.id), "email": user.email})
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
    )


@app.post("/api/auth/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED, summary="User Registration")
def signup(userData: UserSignup, db: Session = Depends(get_db)):
    """Register a new user in PostgreSQL and immediately return an access token."""
    email_clean = str(userData.email).strip().lower()
    try:
        existing = db.query(User).filter(User.email == email_clean).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An account with this email already exists",
            )

        new_user = User(
            email=email_clean,
            hashed_password=hash_password(userData.password),
            full_name=userData.full_name,
        )
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
    except OperationalError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL is offline",
        )

    access_token = create_access_token(data={"sub": str(new_user.id), "email": new_user.email})
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        user=UserResponse.model_validate(new_user),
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
