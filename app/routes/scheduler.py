# Orbix — a read-only API layer over SQL databases
# Copyright © 2026 Vineal Shiloh
# SPDX-License-Identifier: AGPL-3.0-or-later
"""
OrbixAPI — Scheduler Routes

REST endpoints for managing per-API cache-refresh schedules.
All routes are session-authenticated and scoped to the current user.
"""

from fastapi import APIRouter, Request, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import Optional

from app.middleware.session import require_auth
from app.services import scheduler_service


router = APIRouter(
    prefix="/api/scheduler",
    tags=["scheduler"],
)


# ── Schemas ───────────────────────────────────────────────────────────────────

class CreateJobRequest(BaseModel):
    api_id: int
    name: str
    refresh_interval_seconds: int

    @field_validator("refresh_interval_seconds")
    @classmethod
    def validate_interval(cls, v: int) -> int:
        from app.services.scheduler_service import _validate_interval
        _validate_interval(v)
        return v


class UpdateJobRequest(BaseModel):
    name: Optional[str] = None
    refresh_interval_seconds: Optional[int] = None

    @field_validator("refresh_interval_seconds")
    @classmethod
    def validate_interval(cls, v: Optional[int]) -> Optional[int]:
        if v is not None:
            from app.services.scheduler_service import _validate_interval
            _validate_interval(v)
        return v


# ── Routes ────────────────────────────────────────────────────────────────────

@router.get("/intervals")
async def list_intervals(user=Depends(require_auth)):
    """Return the available refresh interval options for the UI picker."""
    return JSONResponse({"intervals": scheduler_service.INTERVAL_OPTIONS})


@router.get("/jobs")
async def list_jobs(request: Request, user=Depends(require_auth)):
    jobs = scheduler_service.get_jobs_for_user(user["id"])
    return JSONResponse({"jobs": jobs})


@router.post("/jobs")
async def create_job(body: CreateJobRequest, request: Request, user=Depends(require_auth)):
    try:
        job = scheduler_service.create_job(
            user_id=user["id"],
            api_id=body.api_id,
            name=body.name,
            refresh_interval_seconds=body.refresh_interval_seconds,
        )
        return JSONResponse({"job": job}, status_code=201)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/jobs/api/{api_id}")
async def get_job_for_api(api_id: int, request: Request, user=Depends(require_auth)):
    """Return the schedule for a specific API (used by the clock-icon modal)."""
    job = scheduler_service.get_job_for_api(api_id, user["id"])

    # Also attach snapshot metadata if Redis is available
    meta = None
    if job:
        from app.core.redis_client import get_snapshot_meta
        meta = get_snapshot_meta(api_id)

    return JSONResponse({"job": job, "snapshot_meta": meta})


@router.get("/jobs/{job_id}")
async def get_job(job_id: int, request: Request, user=Depends(require_auth)):
    job = scheduler_service.get_job(job_id, user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse({"job": job})


@router.patch("/jobs/{job_id}")
async def update_job(job_id: int, body: UpdateJobRequest, request: Request, user=Depends(require_auth)):
    try:
        job = scheduler_service.update_job(
            job_id, user["id"],
            name=body.name,
            refresh_interval_seconds=body.refresh_interval_seconds,
        )
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        return JSONResponse({"job": job})
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/jobs/{job_id}/toggle")
async def toggle_job(job_id: int, request: Request, user=Depends(require_auth)):
    job = scheduler_service.toggle_job(job_id, user["id"])
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse({"job": job})


@router.delete("/jobs/{job_id}")
async def delete_job(job_id: int, request: Request, user=Depends(require_auth)):
    deleted = scheduler_service.delete_job(job_id, user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Job not found")
    return JSONResponse({"deleted": True})


@router.get("/jobs/{job_id}/runs")
async def get_run_history(
    job_id: int,
    request: Request,
    user=Depends(require_auth),
    limit: int = 20,
):
    limit = min(max(limit, 1), 100)
    runs = scheduler_service.get_run_history(job_id, user["id"], limit=limit)
    return JSONResponse({"runs": runs})
