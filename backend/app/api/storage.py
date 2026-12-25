from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from ..database.models import User
from ..dependencies import require_current_user
from ..services.persistence_service import get_persistence_service

router = APIRouter(prefix="/api/storage", tags=["Storage"])


@router.get("/usage", summary="Get Current User Storage Usage")
def get_storage_usage(current_user: User = Depends(require_current_user)) -> dict[str, Any]:
    """Return per-user PostgreSQL/disk storage metrics and active TTL policy."""
    return get_persistence_service().get_user_storage_stats(current_user.id)


@router.delete("/media", summary="Delete All Screenshots, DOM Snapshots & Videos")
def purge_user_media_endpoint(current_user: User = Depends(require_current_user)) -> dict[str, Any]:
    """Strip screenshots, DOM snapshots, and videos for the signed-in user while preserving test reports."""
    svc = get_persistence_service()
    result = svc.purge_user_media(current_user.id)
    return {**result, "usage": svc.get_user_storage_stats(current_user.id)}


@router.delete("/history", summary="Delete All Test Run & Finding History")
def delete_user_history_endpoint(current_user: User = Depends(require_current_user)) -> dict[str, Any]:
    """Delete all test runs, findings, screenshots, and videos for the signed-in user (keeps repositories)."""
    svc = get_persistence_service()
    result = svc.delete_all_user_history(current_user.id)
    return {**result, "usage": svc.get_user_storage_stats(current_user.id)}
