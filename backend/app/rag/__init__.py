"""Hybrid Code-Aware RAG package: repository indexing, code retrieval, and failure diagnosis."""

from .code_retriever import CodeRetriever, RetrievedCodeChunk
from .diagnosis import CodeAwareDiagnosis, RepositoryDiagnosisEngine
from .repository_indexer import IndexResult, IndexedChunk, RepositoryIndexer, SourceFileInput, compute_code_embedding

__all__ = [
    "CodeAwareDiagnosis",
    "CodeRetriever",
    "IndexResult",
    "IndexedChunk",
    "RepositoryDiagnosisEngine",
    "RepositoryIndexer",
    "RetrievedCodeChunk",
    "SourceFileInput",
    "compute_code_embedding",
]
