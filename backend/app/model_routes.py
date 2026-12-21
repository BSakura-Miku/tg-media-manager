from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .auth import env_bool
from .db import save_settings
from .model_manager import (
    MODEL_REGISTRY,
    delete_model,
    model_catalog,
    sha256_setting_key,
    source_setting_key,
    validate_download_url,
)

router = APIRouter()


class ModelSourceRequest(BaseModel):
    model_id: str
    url: str = ""
    sha256: str = ""


class ModelManifestRequest(BaseModel):
    url: str = ""


@router.get("/api/models")
def api_models() -> dict:
    return model_catalog()


@router.delete("/api/models/{model_id}")
def api_delete_model(model_id: str) -> dict:
    try:
        return delete_model(model_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/models/source")
def api_save_model_source(req: ModelSourceRequest) -> dict:
    spec = MODEL_REGISTRY.get(req.model_id)
    if not spec:
        raise HTTPException(status_code=404, detail="Unknown model")
    if spec.get("kind") not in {"file", "archive"}:
        raise HTTPException(status_code=400, detail="Only file and archive models can use custom source URLs")
    url = req.url.strip()
    sha256 = req.sha256.strip()
    if sha256 and (len(sha256) != 64 or any(char not in "0123456789abcdefABCDEF" for char in sha256)):
        raise HTTPException(status_code=400, detail="SHA256 must be a 64-character hex string")
    if url:
        try:
            validate_download_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if env_bool("MODEL_REQUIRE_SHA256_CUSTOM", True) and not sha256:
            raise HTTPException(status_code=400, detail="A SHA256 checksum is required for custom model URLs")
    save_settings({
        source_setting_key(req.model_id): url,
        sha256_setting_key(req.model_id): sha256,
    })
    return model_catalog()


@router.post("/api/models/manifest-source")
def api_save_model_manifest_source(req: ModelManifestRequest) -> dict:
    url = req.url.strip()
    if url:
        try:
            validate_download_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    save_settings({"model_manifest_url": url})
    return model_catalog()
