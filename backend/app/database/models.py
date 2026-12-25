from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, Text
from sqlalchemy.sql import func
from .connection import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    full_name = Column(String(255), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    email_verified = Column(Boolean, default=False, nullable=False)
    email_verified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), onupdate=func.now(), nullable=True)

    def __repr__(self):
        return f"<User id={self.id} email={self.email}>"


class AuthToken(Base):
    """One-time hashed token for email confirmation and password reset links."""

    __tablename__ = "auth_tokens"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=False)
    token_hash = Column(String(64), unique=True, index=True, nullable=False)
    purpose = Column(String(32), index=True, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class RepositoryRecord(Base):
    """Persisted GitHub/Git repository connected to an AgentSwarm project."""

    __tablename__ = "repositories"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=True)
    project_id = Column(String(64), index=True, nullable=True)
    repo_url = Column(String(1024), nullable=False)
    branch = Column(String(120), nullable=False, default="main")
    framework = Column(String(32), nullable=False, default="playwright")
    test_directory = Column(String(255), nullable=False, default="e2e")
    auto_pr_enabled = Column(Boolean, default=False, nullable=False)
    index_summary_json = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CodeChunkRecord(Base):
    """Indexed repository code chunk for hybrid lexical + vector RAG retrieval."""

    __tablename__ = "code_chunks"

    id = Column(String(96), primary_key=True, index=True)
    repo_id = Column(String(64), index=True, nullable=False)
    file_path = Column(String(512), index=True, nullable=False)
    language = Column(String(40), nullable=False, default="text")
    chunk_type = Column(String(40), index=True, nullable=False, default="source")
    start_line = Column(Integer, nullable=False, default=1)
    end_line = Column(Integer, nullable=False, default=1)
    symbols_json = Column(JSON, nullable=False, default=list)
    selectors_json = Column(JSON, nullable=False, default=list)
    content = Column(Text, nullable=False)
    embedding_json = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class CodeGraphRecord(Base):
    """Persisted directed code knowledge graph (JSON/JSONB) for Graph RAG traversal."""

    __tablename__ = "code_graphs"

    repo_id = Column(String(64), primary_key=True, index=True)
    node_count = Column(Integer, nullable=False, default=0)
    edge_count = Column(Integer, nullable=False, default=0)
    graph_json = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TestRunRecord(Base):
    """Persisted AgentSwarm test execution artifact."""

    __tablename__ = "test_runs"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=True)
    project_id = Column(String(64), index=True, nullable=True)
    target_url = Column(String(1024), nullable=False)
    status = Column(String(32), index=True, nullable=False)
    provider = Column(String(64), nullable=True)
    model_name = Column(String(128), nullable=True)
    payload_json = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class FindingRecord(Base):
    """Persisted triaged failure and self-healing patch."""

    __tablename__ = "findings"

    id = Column(String(64), primary_key=True, index=True)
    user_id = Column(Integer, index=True, nullable=True)
    project_id = Column(String(64), index=True, nullable=True)
    test_run_id = Column(String(64), index=True, nullable=True)
    category = Column(String(64), index=True, nullable=False)
    severity = Column(String(32), index=True, nullable=False)
    status = Column(String(32), index=True, nullable=False, default="open")
    needs_healing = Column(Boolean, default=False, nullable=False)
    payload_json = Column(JSON, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

