"""作业状态查询。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import paginated, success
from backend.app.auth import AuthContext
from backend.app.domain.jobs.service import get_job_or_404, job_to_dict, list_jobs

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
async def list_all(
    kind: str | None = Query(default=None),
    status: str | None = Query(default=None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    rows, total = list_jobs(session, kind=kind, status=status, offset=offset, limit=limit)
    return success(paginated([job_to_dict(r) for r in rows], total, offset, limit))


@router.get("/{job_id}")
async def get_one(
    job_id: str,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    return success(job_to_dict(get_job_or_404(session, job_id)))
