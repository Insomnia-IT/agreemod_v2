import logging

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import config
from app.services.photo_sync import PhotoSyncService
from app.utils.verify_credentials import verify_credentials


router = APIRouter()
logger = logging.getLogger(__name__)


async def get_photo_sync_service() -> PhotoSyncService:
    if config.google is None or not config.google.api_key.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Drive photo sync is not configured",
        )
    return PhotoSyncService()


@router.post(
    "/photo-sync",
    summary="Синхронизация фотографий для всех серий",
    description="Синхронизация фотографий из Google Drive для всех записей Import_series",
)
async def sync_all(
    username: Annotated[str, Depends(verify_credentials)],
    service: PhotoSyncService = Depends(get_photo_sync_service),
):
    return await service.sync_all()


@router.post(
    "/photo-sync/{record_id}",
    summary="Синхронизация фотографий для одной серии",
    description="Синхронизация фотографий из Google Drive по record_id из Import_series",
)
async def sync(
    record_id: int,
    username: Annotated[str, Depends(verify_credentials)],
    service: PhotoSyncService = Depends(get_photo_sync_service),
):
    return await service.sync(record_id)
