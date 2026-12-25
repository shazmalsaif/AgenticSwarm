from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
from ..config import settings

# Configure engine with search_path pointing to agenticswarm schema and fast connect timeout
connect_args = {
    "options": "-csearch_path=agenticswarm,public",
    "connect_timeout": 2,
}

engine = create_engine(
    settings.DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
    echo=False
)

# Session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Declarative Base for models
Base = declarative_base()

# Tracks whether native pgvector extension is active on the connected PostgreSQL server
PGVECTOR_AVAILABLE: bool = False


def is_pgvector_available() -> bool:
    return PGVECTOR_AVAILABLE


def get_db():
    """
    FastAPI dependency yielding database session per request.
    Ensures session is properly closed after response.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """
    Ensures the schema exists, creates all defined database tables,
    and opportunistically enables pgvector when supported by PostgreSQL.
    """
    global PGVECTOR_AVAILABLE
    with engine.connect() as conn:
        conn.execute(text("CREATE SCHEMA IF NOT EXISTS agenticswarm;"))
        conn.commit()

    # Import models so Base registers them before create_all
    from . import models  # noqa: F401
    Base.metadata.create_all(bind=engine)

    # Idempotent column migrations + one-time purge of unowned legacy/demo rows
    with engine.connect() as mconn:
        mconn.execute(text("ALTER TABLE agenticswarm.users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN NOT NULL DEFAULT TRUE;"))
        mconn.execute(text("ALTER TABLE agenticswarm.users ALTER COLUMN email_verified SET DEFAULT FALSE;"))
        mconn.execute(text("ALTER TABLE agenticswarm.users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ;"))
        mconn.execute(text("ALTER TABLE agenticswarm.repositories ADD COLUMN IF NOT EXISTS user_id INTEGER;"))
        mconn.execute(text("CREATE INDEX IF NOT EXISTS ix_repositories_user_id ON agenticswarm.repositories (user_id);"))
        mconn.execute(text("ALTER TABLE agenticswarm.test_runs ADD COLUMN IF NOT EXISTS user_id INTEGER;"))
        mconn.execute(text("CREATE INDEX IF NOT EXISTS ix_test_runs_user_id ON agenticswarm.test_runs (user_id);"))
        mconn.execute(text("ALTER TABLE agenticswarm.findings ADD COLUMN IF NOT EXISTS user_id INTEGER;"))
        mconn.execute(text("CREATE INDEX IF NOT EXISTS ix_findings_user_id ON agenticswarm.findings (user_id);"))
        mconn.execute(
            text(
                "DELETE FROM agenticswarm.code_chunks "
                "WHERE repo_id IN (SELECT id FROM agenticswarm.repositories WHERE user_id IS NULL);"
            )
        )
        mconn.execute(
            text(
                "DELETE FROM agenticswarm.code_graphs "
                "WHERE repo_id IN (SELECT id FROM agenticswarm.repositories WHERE user_id IS NULL);"
            )
        )
        mconn.execute(text("DELETE FROM agenticswarm.repositories WHERE user_id IS NULL;"))
        mconn.execute(text("DELETE FROM agenticswarm.findings WHERE user_id IS NULL;"))
        mconn.execute(text("DELETE FROM agenticswarm.test_runs WHERE user_id IS NULL;"))
        mconn.execute(text("DELETE FROM agenticswarm.users WHERE email = 'demo@agentswarm.dev';"))
        mconn.commit()

    # Opportunistically enable pgvector extension and native vector column if allowed
    try:
        with engine.connect() as vconn:
            vconn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
            vconn.execute(
                text(
                    "ALTER TABLE agenticswarm.code_chunks "
                    "ADD COLUMN IF NOT EXISTS embedding_vec vector(128);"
                )
            )
            vconn.commit()
            PGVECTOR_AVAILABLE = True
    except Exception:
        PGVECTOR_AVAILABLE = False
