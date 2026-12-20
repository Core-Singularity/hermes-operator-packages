"""Authenticated dashboard routes for Hermes Operator Phone Bridge."""

from __future__ import annotations

import asyncio
import importlib.util
import sqlite3
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field


def _load_bridge():
    mod_name = "hermes_operator_bridge_store"
    path = Path(__file__).resolve().parents[1] / "bridge.py"
    mtime = path.stat().st_mtime
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "_loaded_mtime", None) == mtime:
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load bridge.py from {path}")
    module = importlib.util.module_from_spec(spec)
    module._loaded_mtime = mtime  # type: ignore[attr-defined]
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


router = APIRouter()


def _profile_home(requested: str | None = None) -> Path:
    try:
        from hermes_constants import (
            PROFILE_ID_RE,
            get_default_hermes_root,
            get_hermes_home,
            get_hermes_home_override,
            named_profile_is_live,
            profile_name_for_home,
        )
        if requested is None or not requested.strip():
            bound = get_hermes_home_override()
            if bound and profile_name_for_home(bound):
                return Path(bound)
            return Path(get_hermes_home())
        root = Path(get_default_hermes_root())
        clean = requested.strip()
        if clean == "default":
            return root
        if not PROFILE_ID_RE.match(clean):
            raise HTTPException(400, f"Invalid profile name '{clean}'.")
        candidate = root / "profiles" / clean
        if not named_profile_is_live(candidate):
            raise HTTPException(404, f"Profile '{clean}' does not exist.")
        return candidate
    except HTTPException:
        raise
    except Exception:
        return Path.home() / ".hermes"


def _all_live_profiles() -> list[tuple[str, Path]]:
    try:
        from hermes_constants import (
            PROFILE_ID_RE,
            get_default_hermes_root,
            named_profile_is_live,
        )
        root = Path(get_default_hermes_root())
        out: list[tuple[str, Path]] = [("default", root)]
        profiles_dir = root / "profiles"
        if profiles_dir.is_dir():
            for child in sorted(profiles_dir.iterdir()):
                if child.name != "default" and PROFILE_ID_RE.match(child.name) and named_profile_is_live(child):
                    out.append((child.name, child))
        return out
    except Exception:
        return [("default", _profile_home(None))]


@contextmanager
def _translate_errors():
    bridge = _load_bridge()
    try:
        yield bridge
    except bridge.DeviceUnauthorized as exc:
        raise HTTPException(403, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except bridge.BridgeError as exc:
        raise HTTPException(409, str(exc)) from None
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            raise HTTPException(503, "Bridge store busy; retry.") from None
        raise


class DeviceRegisterBody(BaseModel):
    device_name: str = Field(default="Android Phone", max_length=80)
    token: str = Field(..., min_length=32, max_length=256)
    grants: list[str] = Field(default_factory=list)
    app_version: str = Field(default="", max_length=32)
    all_profiles: bool = Field(default=True)


class ClaimPendingBody(BaseModel):
    limit: int = Field(default=4, ge=1, le=8)
    wait_ms: int = Field(default=0, ge=0, le=3000)


class SubmitResultBody(BaseModel):
    ok: bool = True
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    profile: str | None = None


@router.get("/setup")
async def get_setup(profile: str | None = Query(default=None)) -> dict[str, Any]:
    bridge = _load_bridge()
    live = await asyncio.to_thread(_all_live_profiles)
    target_home = await asyncio.to_thread(_profile_home, profile)
    devices = await asyncio.to_thread(lambda: bridge.open_store(target_home).list_devices())
    return {
        "ok": True,
        "plugin": bridge.PLUGIN_NAME,
        "version": bridge.PLUGIN_VERSION,
        "protocol": bridge.PROTOCOL_VERSION,
        "valid_grants": sorted(bridge.VALID_GRANTS),
        "profiles": [name for name, _ in live],
        "devices": devices,
    }


@router.put("/devices/{device_id}")
async def put_device(
    device_id: str,
    body: DeviceRegisterBody,
    profile: str | None = Query(default=None),
) -> dict[str, Any]:
    with _translate_errors() as bridge:
        if body.all_profiles and not profile:
            targets = await asyncio.to_thread(_all_live_profiles)
        else:
            home = await asyncio.to_thread(_profile_home, profile)
            targets = [(profile or "default", home)]

        registered_profiles: list[str] = []
        last_record: dict[str, Any] = {}
        for prof_name, prof_home in targets:
            last_record = await asyncio.to_thread(
                lambda h=prof_home: bridge.open_store(h).register_device(
                    device_id=device_id,
                    device_name=body.device_name,
                    token=body.token,
                    grants=body.grants,
                    app_version=body.app_version,
                )
            )
            registered_profiles.append(prof_name)
        return {
            "ok": True,
            **last_record,
            "registered_profiles": registered_profiles,
        }


@router.delete("/devices/{device_id}")
async def delete_device(
    device_id: str,
    profile: str | None = Query(default=None),
) -> dict[str, Any]:
    with _translate_errors() as bridge:
        targets = (
            [(profile, await asyncio.to_thread(_profile_home, profile))]
            if profile
            else await asyncio.to_thread(_all_live_profiles)
        )
        removed_from: list[str] = []
        for prof_name, prof_home in targets:
            removed = await asyncio.to_thread(
                lambda h=prof_home: bridge.open_store(h).unregister_device(device_id)
            )
            if removed:
                removed_from.append(prof_name)
        return {"ok": True, "device_id": device_id, "removed_profiles": removed_from}


@router.post("/devices/{device_id}/pending")
async def post_claim_pending(
    device_id: str,
    body: ClaimPendingBody,
    profile: str | None = Query(default=None),
    x_hermes_operator_device_token: str = Header(default=""),
) -> dict[str, Any]:
    deadline = time.monotonic() + (body.wait_ms / 1000.0)
    with _translate_errors() as bridge:
        targets = (
            [(profile, await asyncio.to_thread(_profile_home, profile))]
            if profile
            else await asyncio.to_thread(_all_live_profiles)
        )
        while True:
            all_claimed: list[dict[str, Any]] = []
            remaining = body.limit
            matched_any_device = False
            last_unauth: Exception | None = None
            for prof_name, prof_home in targets:
                if remaining <= 0:
                    break
                db_file = prof_home / "plugin-data" / "hermes-operator-bridge" / "bridge.db"
                if not db_file.is_file():
                    continue
                try:
                    items = await asyncio.to_thread(
                        lambda h=prof_home, rem=remaining: bridge.open_store(h).claim_pending(
                            device_id=device_id,
                            token=x_hermes_operator_device_token,
                            limit=rem,
                        )
                    )
                    matched_any_device = True
                    for item in items:
                        item["profile"] = prof_name
                        all_claimed.append(item)
                    remaining = body.limit - len(all_claimed)
                except bridge.DeviceUnauthorized as exc:
                    last_unauth = exc
                    continue

            if not matched_any_device and last_unauth is not None:
                raise last_unauth
            if all_claimed or time.monotonic() >= deadline:
                return {"ok": True, "requests": all_claimed}
            await asyncio.sleep(0.18)


@router.post("/devices/{device_id}/results/{request_id}")
async def post_submit_result(
    device_id: str,
    request_id: str,
    body: SubmitResultBody,
    profile: str | None = Query(default=None),
    x_hermes_operator_device_token: str = Header(default=""),
) -> dict[str, Any]:
    target_profile = body.profile or profile
    with _translate_errors() as bridge:
        all_homes = await asyncio.to_thread(_all_live_profiles)
        if target_profile:
            primary = (target_profile, await asyncio.to_thread(_profile_home, target_profile))
            homes = [primary] + [(n, h) for n, h in all_homes if h != primary[1]]
        else:
            homes = all_homes

        last_err: Exception | None = None
        for prof_name, prof_home in homes:
            try:
                res = await asyncio.to_thread(
                    lambda h=prof_home: bridge.open_store(h).submit_result(
                        device_id=device_id,
                        token=x_hermes_operator_device_token,
                        request_id=request_id,
                        ok=body.ok,
                        result=body.result,
                        error=body.error,
                    )
                )
                return {"ok": True, "profile": prof_name, **res}
            except bridge.DeviceUnauthorized:
                raise
            except bridge.BridgeError as exc:
                last_err = exc
                continue
        if last_err is not None:
            raise HTTPException(404, str(last_err)) from None
        raise HTTPException(404, f"Unknown request '{request_id}'.")
