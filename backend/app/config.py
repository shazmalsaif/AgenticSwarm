import os
from pathlib import Path
from dotenv import load_dotenv

# Locate and load .env file
BASE_DIR = Path(__file__).resolve().parent.parent
env_path = BASE_DIR / ".env"
load_dotenv(dotenv_path=env_path)

class Settings:
    PROJECT_NAME: str = "AgentSwarm API"
    VERSION: str = "1.0.0"
    
    # Database (loaded strictly from .env)
    DATABASE_URL: str = (os.getenv("DATABASE_URL") or "").strip()
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL environment variable is not set. Please define it in backend/.env")
    
    # JWT & Auth
    SECRET_KEY: str = os.getenv("SECRET_KEY", "agentswarm_super_secret_jwt_key_2026_x99!a@")
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    REQUIRE_EMAIL_VERIFICATION: bool = (os.getenv("REQUIRE_EMAIL_VERIFICATION") or "true").strip().lower() not in (
        "0",
        "false",
        "no",
    )

    # Email delivery (Plan 2: Gmail SMTP App Password; switchable to Plan 1: Resend via .env)
    FRONTEND_URL: str = (os.getenv("FRONTEND_URL") or "").strip().rstrip("/")
    EMAIL_PROVIDER: str = (os.getenv("EMAIL_PROVIDER") or "auto").strip().lower()
    SMTP_HOST: str = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    SMTP_PORT: int = int(os.getenv("SMTP_PORT") or "587")
    SMTP_USER: str = (os.getenv("SMTP_USER") or "").strip()
    SMTP_PASSWORD: str = (os.getenv("SMTP_PASSWORD") or "").replace(" ", "").strip()
    EMAIL_FROM: str = (os.getenv("EMAIL_FROM") or "").strip()
    RESEND_API_KEY: str = (os.getenv("RESEND_API_KEY") or "").strip()
    
    # CORS
    CORS_ORIGINS: list[str] = [
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "http://localhost:5500",
        "http://127.0.0.1:5500",
        "http://localhost:3000",
        "null",  # file:// origins
        "*"
    ]

settings = Settings()

