"""Settings and history route handlers."""
from __future__ import annotations

import logging

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.security import HTTPBasicCredentials

from ..auth import basic_auth, is_authenticated, security
from .. import settings_manager
from .. import history_manager
from ..models import (
    AuthSettings,
    AuthSettingsUpdate,
    CodecVisibilitySettings,
    DefaultPresets,
    FolderWatchSettings,
    PasswordChange,
    PresetProfile,
    PresetProfilesResponse,
    RetentionHours,
    SetDefaultPresetRequest,
    SizeButtons,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["settings"])


@router.get("/api/settings/auth")
async def get_auth_settings(
    credentials: Optional[HTTPBasicCredentials] = Depends(security),
) -> AuthSettings:
    """Get current authentication settings (no auth required to check status).

    When authentication is enabled, omit ``auth_user`` for unauthenticated
    callers so the configured username cannot be enumerated.
    """
    settings_data = settings_manager.get_auth_settings()
    if settings_data.get("auth_enabled") and not is_authenticated(credentials):
        settings_data = {**settings_data, "auth_user": None}
    return AuthSettings(**settings_data)


@router.put("/api/settings/auth")
async def update_auth_settings(
    settings_update: AuthSettingsUpdate,
    _auth=Depends(basic_auth),
):
    """Update authentication settings"""
    try:
        settings_manager.update_auth_settings(
            auth_enabled=settings_update.auth_enabled,
            auth_user=settings_update.auth_user,
            auth_pass=settings_update.auth_pass,
        )
        return {"status": "success", "message": "Settings updated. Changes will take effect immediately."}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/settings/password")
async def change_password(
    password_change: PasswordChange,
    _auth=Depends(basic_auth),
):
    """Change the admin password"""
    if not settings_manager.verify_password(password_change.current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    
    try:
        settings_manager.update_auth_settings(
            auth_enabled=True,
            auth_pass=password_change.new_password,
        )
        return {"status": "success", "message": "Password changed successfully"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/settings/presets", dependencies=[Depends(basic_auth)])
async def get_default_presets():
    """Get persisted preset values."""
    try:
        presets = settings_manager.get_default_presets()
        return presets
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/settings/presets")
async def update_default_presets(
    presets: DefaultPresets,
    _auth=Depends(basic_auth),
):
    """Update default preset values"""
    try:
        settings_manager.update_default_presets(
            target_mb=presets.target_mb,
            video_codec=presets.video_codec,
            audio_codec=presets.audio_codec,
            preset=presets.preset,
            audio_kbps=presets.audio_kbps,
            container=presets.container,
            tune=presets.tune,
        )
        return {"status": "success", "message": "Default presets updated successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/settings/preset-profiles", dependencies=[Depends(basic_auth)])
async def get_preset_profiles() -> PresetProfilesResponse:
    try:
        data = settings_manager.get_preset_profiles()
        return PresetProfilesResponse(**data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/settings/preset-profiles")
async def add_preset_profile(profile: PresetProfile, _auth=Depends(basic_auth)):
    try:
        settings_manager.add_preset_profile(profile.dict())
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/api/settings/preset-profiles/default")
async def set_default_preset(req: SetDefaultPresetRequest, _auth=Depends(basic_auth)):
    try:
        settings_manager.set_default_preset(req.name)
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.put("/api/settings/preset-profiles/{name}")
async def update_preset_profile(name: str, updates: PresetProfile, _auth=Depends(basic_auth)):
    try:
        settings_manager.update_preset_profile(name, updates.dict())
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/api/settings/preset-profiles/{name}")
async def delete_preset_profile(name: str, _auth=Depends(basic_auth)):
    try:
        settings_manager.delete_preset_profile(name)
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/api/settings/codecs", dependencies=[Depends(basic_auth)])
async def get_codec_visibility_settings() -> CodecVisibilitySettings:
    """Get persisted codec visibility settings."""
    try:
        settings_data = settings_manager.get_codec_visibility_settings()
        return CodecVisibilitySettings(**settings_data)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/settings/codecs")
async def update_codec_visibility_settings(
    codec_settings: CodecVisibilitySettings,
    _auth=Depends(basic_auth),
):
    """Update individual codec visibility settings"""
    try:
        settings_manager.update_codec_visibility_settings(codec_settings.dict())
        return {"status": "success", "message": "Codec visibility settings updated successfully"}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/settings/history", dependencies=[Depends(basic_auth)])
async def get_history_settings():
    """Get the persisted history setting."""
    return {"enabled": settings_manager.get_history_enabled()}


@router.put("/api/settings/history")
async def update_history_settings(
    data: dict,
    _auth=Depends(basic_auth),
):
    """Update history enabled setting"""
    try:
        enabled = data.get("enabled", False)
        settings_manager.update_history_enabled(enabled)
        return {"status": "success", "enabled": enabled}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/history")
async def get_history(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    _auth=Depends(basic_auth),
):
    """Get compression history"""
    if not settings_manager.get_history_enabled():
        return {"entries": [], "enabled": False}

    entries = history_manager.get_history(limit=limit, offset=offset)
    return {"entries": entries, "enabled": True}


@router.delete("/api/history")
async def clear_history(_auth=Depends(basic_auth)):
    """Clear all history"""
    history_manager.clear_history()
    return {"status": "success", "message": "History cleared"}


@router.delete("/api/history/{task_id}")
async def delete_history_entry(task_id: str, _auth=Depends(basic_auth)):
    """Delete a specific history entry"""
    success = history_manager.delete_history_entry(task_id)
    if success:
        return {"status": "success"}
    else:
        raise HTTPException(status_code=404, detail="History entry not found")


@router.get("/api/settings/size-buttons", dependencies=[Depends(basic_auth)])
async def get_size_buttons() -> SizeButtons:
    try:
        buttons = settings_manager.get_size_buttons()
        return SizeButtons(buttons=buttons)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/settings/size-buttons")
async def update_size_buttons(size_buttons: SizeButtons, _auth=Depends(basic_auth)):
    try:
        settings_manager.update_size_buttons(size_buttons.buttons)
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get('/api/settings/folder-watch', dependencies=[Depends(basic_auth)])
async def get_folder_watch_settings():
    data = settings_manager.get_folder_watch_settings()
    try:
        from ..folder_watch import folder_watch_service
        data['status'] = folder_watch_service.status()
    except Exception:
        data['status'] = {'running': False}
    return data


@router.put('/api/settings/folder-watch')
async def update_folder_watch_settings(payload: FolderWatchSettings, _auth=Depends(basic_auth)):
    try:
        saved = settings_manager.update_folder_watch_settings(payload.dict())
        from ..folder_watch import folder_watch_service
        await folder_watch_service.reload()
        saved['status'] = folder_watch_service.status()
        return saved
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception('folder-watch settings update failed')
        raise HTTPException(status_code=500, detail='Folder Watch could not be updated') from exc


@router.get("/api/settings/retention-hours", dependencies=[Depends(basic_auth)])
async def get_retention_hours() -> RetentionHours:
    try:
        return RetentionHours(hours=settings_manager.get_retention_hours())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/settings/retention-hours")
async def update_retention_hours(req: RetentionHours, _auth=Depends(basic_auth)):
    try:
        settings_manager.update_retention_hours(req.hours)
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/api/settings/worker-concurrency", dependencies=[Depends(basic_auth)])
async def get_worker_concurrency(_auth=Depends(basic_auth)):
    """Get configured mode and effective worker concurrency."""
    return settings_manager.get_worker_concurrency_details()


@router.put("/api/settings/worker-concurrency")
async def update_worker_concurrency_endpoint(req: dict, _auth=Depends(basic_auth)):
    """Update worker concurrency (requires container restart to take effect)."""
    try:
        mode = str(req.get("mode", "")).strip().lower() or None
        requested = req.get("concurrency", "auto" if mode == "auto" else 4)
        settings_manager.update_worker_concurrency(requested, mode=mode)
        details = settings_manager.get_worker_concurrency_details()
        return {
            "status": "success",
            "message": "Concurrency updated. Restart container for changes to take effect.",
            **details,
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
