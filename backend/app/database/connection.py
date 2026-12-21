from sqlalchemy import create_engine, text
from sqlalchemy.orm import declarative_base, sessionmaker
from app.config import settings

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
