"""Projects registry routes (R5-25 / round-5 #51 router split).

The /api/projects group: list / add / remove / sync registry projects + a health
probe. Thin wrappers over the already-extracted `projects` registry module. The
create body model (ProjectCreate, with its name validator) and the path-visibility
sanitisers (fable-audit #22: absolute roots only leak to admin-scoped callers)
are projects-local and move here. Imports auth + projects + pathres — no server
import, no cycle.
"""
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, field_validator

import config
import projects as project_registry
from auth import require_scopes
from health import path_access_error
from pathres import _basename_safe

router = APIRouter()


class ProjectCreate(BaseModel):
    name: str
    path: str
    tags: Optional[List[str]] = None

    # audit M21: empty / control-char / separator-bearing names were accepted —
    # a name containing '/' can be created but never DELETEd (the path param
    # can't match it), and unbounded names bloat the registry.
    @field_validator("name")
    @classmethod
    def _clean_project_name(cls, v: str) -> str:
        cleaned = " ".join(
            "".join(c for c in (v or "") if c == " " or (ord(c) >= 0x20 and c != "\x7f")).split()
        )
        if not cleaned:
            raise ValueError("project name must not be empty")
        if len(cleaned) > 100:
            raise ValueError("project name too long (max 100)")
        if "/" in cleaned or "\\" in cleaned:
            raise ValueError("project name must not contain path separators")
        return cleaned


def _project_paths_visible(tok: dict) -> bool:
    """fable-audit 2026-07-12 (#22): absolute project roots leave the backend only
    for admin-scoped callers. Loopback-trust already grants all scopes (incl.
    'admin'), so the LOCAL operator's registry / mount UI is unaffected (case a);
    a remote admin token also sees full paths (case c); a remote projects_read-only
    token gets basenames — so a browse-only LAN/Tailscale client can't map the
    operator's home layout, drive structure, or other clients' folder names."""
    return "admin" in (tok.get("scopes") or ())


def _sanitize_project_paths(projects: list, tok: dict) -> list:
    if _project_paths_visible(tok):
        return projects
    for p in projects:
        if p.get("path"):
            p["path"] = _basename_safe(p["path"])
    return projects


def _mark_current(projects: list) -> list:
    """Flag the registry entry that IS the library this install currently has open.

    The frontend cannot work this out for itself. `/api/stats` reports the library
    by folder name (`.arkiv`) while the registry stores a chosen project name
    (`九月分鏡課promo`) against an absolute path; those two never match, so a UI
    that tried would either guess wrong or give up. The backend already holds
    `config.PROJECT_ROOT`, so the answer belongs here — the same reasoning as #343,
    where an entitlement verdict was wrong precisely because the code could not see
    the library it was itself serving.

    🔴 Must run BEFORE `_sanitize_project_paths`: that replaces `path` with a
    basename for non-admin callers, and a basename cannot be compared to a root.
    """
    try:
        here = project_registry._normalize_key(config.PROJECT_ROOT)
    except Exception:  # noqa: BLE001 — an unresolvable root is "no entry is current"
        here = None
    for p in projects:
        marked = False
        raw = p.get("path")
        if here and raw:
            try:
                marked = project_registry._normalize_key(Path(raw)) == here
            except Exception:  # noqa: BLE001 — one bad row must not blank the rest
                marked = False
        p["is_current"] = marked
    return projects


@router.get("/api/projects")
def list_projects(
    _tok: dict = Depends(require_scopes("projects_read")),
):
    # A corrupt ~/.arkiv-projects.json must not 500 with a raw stack trace on
    # every read — return a clean error the UI can show.
    try:
        projects = [project.to_dict() for project in project_registry.list_registry_projects()]
    except project_registry.RegistryError as exc:
        raise HTTPException(status_code=500, detail="project registry unreadable: {0}".format(exc))
    _mark_current(projects)
    _sanitize_project_paths(projects, _tok)
    return {"projects": projects, "total": len(projects)}


@router.post("/api/projects")
def add_project(
    body: ProjectCreate,
    _tok: dict = Depends(require_scopes("projects_write")),
):
    # audit M21: registry add_project silently REPLACES an existing entry of the
    # same name — surface the collision as 409 instead of overwriting.
    try:
        existing = {p.name for p in project_registry.list_registry_projects()}
    except project_registry.RegistryError as exc:
        raise HTTPException(status_code=500, detail="project registry unreadable: {0}".format(exc))
    if body.name in existing:
        raise HTTPException(status_code=409, detail="project name already exists: {0}".format(body.name))
    try:
        project = project_registry.add_project(body.name, body.path, body.tags or [])
    except project_registry.ProjectEntitlementError as exc:
        # Before the generic RegistryError arm — it is a subclass, so order decides.
        raise HTTPException(
            status_code=403, detail={"code": exc.code, "message": str(exc)}
        )
    except project_registry.PathAccessError as exc:
        # #634: same text as str(exc), plus the key/params the English UI needs.
        raise path_access_error(400, exc.os_error, exc.action)
    except project_registry.RegistryError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except OSError as exc:
        # Backstop for any other look at the user's path (resolve, entitlement
        # probe) — an unreachable share is the user's to fix, not a server fault.
        raise path_access_error(400, exc, "加入")
    return project.to_dict()


@router.delete("/api/projects/{name}")
def remove_project(
    name: str,
    _tok: dict = Depends(require_scopes("projects_write")),
):
    try:
        project = project_registry.remove_project(name)
    except project_registry.RegistryError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return project.to_dict()


@router.post("/api/projects/sync")
def sync_projects(
    _tok: dict = Depends(require_scopes("projects_write")),
):
    try:
        projects = [project.to_dict() for project in project_registry.sync_projects()]
    except project_registry.RegistryError as exc:
        raise HTTPException(status_code=500, detail="project registry unreadable: {0}".format(exc))
    return {"projects": projects, "total": len(projects)}


@router.get("/api/projects/health")
def projects_health(
    _tok: dict = Depends(require_scopes("projects_read")),
):
    projects = project_registry.health_projects()
    _sanitize_project_paths(projects, _tok)  # fable-audit #22 — see list_projects
    ok_count = sum(1 for item in projects if item["status"] == "ok")
    return {"projects": projects, "total": len(projects), "ok": ok_count}


def _busy_jobs() -> list:
    """Names of the long-running jobs this server has in flight right now.

    The desktop app asks before it switches library (#561): switching restarts
    this process, and a restart mid-ingest or mid-offload is exactly the silent
    interruption the issue forbids. Every one of these is something the job itself
    holds or updates for its whole run, so there is no separate bookkeeping to
    drift from them.
    """
    import state
    from routers import bins as bins_router, offload as offload_router

    jobs = []
    if state._ingest_active:
        jobs.append("ingest")
    with offload_router._offload_lock:
        if offload_router._offload_active:
            jobs.append("offload")
    for slot in (state.embed_rebuild, state.retranscribe, state.proxy_build,
                 state.editor_proxy_build, state.sample_seed, state.model_pull):
        if slot._active:
            jobs.append(slot.name)
    # One clip's picture analysis takes minutes and no slot; so does copying a bin
    # into a project, until its index stage takes the ingest slot.
    if state.vision_jobs.any_running():
        jobs.append("vision")
    if bins_router.copy_running():
        jobs.append("bin_copy")
    return jobs


@router.get("/api/library/busy")
def library_busy(
    _tok: dict = Depends(require_scopes("projects_read")),
):
    jobs = _busy_jobs()
    return {"busy": bool(jobs), "jobs": jobs}
