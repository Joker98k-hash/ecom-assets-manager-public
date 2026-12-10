"""维护 API：一致性备份（异步任务）与非破坏性检查。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.app.api.deps import get_auth, get_db
from backend.app.api.envelope import success
from backend.app.auth import AuthContext
from backend.app.domain.jobs.service import create_job, job_to_dict
from backend.app.domain.maintenance.service import check_consistency

router = APIRouter(prefix="/maintenance", tags=["maintenance"])


class BackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = None


@router.post("/backup")
async def backup(
    body: BackupRequest | None = None,
    request: Request = None,  # type: ignore[assignment]
    ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    payload = {"label": (body.label if body else None) or ""}
    job = create_job(
        session,
        kind="backup",
        payload=payload,
        request_id=getattr(request.state, "request_id", None) if request else None,
    )
    return success(job_to_dict(job))


@router.get("/check")
async def check(
    request: Request,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    from backend.app.db.models import Job  # noqa: F401 - 保持导入一致性

    data = check_consistency(request.app.state.db, request.app.state.settings)
    return success(data)


def _scan_orphans(settings, session) -> dict:
    """扫描磁盘上没有数据库记录引用的原图/缩略图（历史版本只删记录留下的残留）。"""
    from sqlalchemy import select

    from backend.app.db.models import Asset
    from backend.app.infra.storage import StorageService

    storage = StorageService(settings)
    rows = session.execute(select(Asset.content_hash, Asset.storage_key)).all()
    hashes = {row[0] for row in rows}
    keys = {row[1] for row in rows}

    originals = []
    for path in storage.originals_dir.rglob("*"):
        if not path.is_file():
            continue
        stem = path.name.split(".")[0]
        rel = path.relative_to(settings.root).as_posix()
        if stem not in hashes and rel not in keys:
            originals.append(path)

    thumbnails = []
    for path in storage.thumbnails_dir.rglob("*"):
        if not path.is_file():
            continue
        stem = path.name.split("-thumb")[0]
        if stem not in hashes:
            thumbnails.append(path)
    return {"originals": originals, "thumbnails": thumbnails}


@router.get("/orphans")
async def orphans(
    request: Request,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    found = _scan_orphans(request.app.state.settings, session)
    return success(
        {
            "originals": {
                "count": len(found["originals"]),
                "bytes": sum(p.stat().st_size for p in found["originals"]),
            },
            "thumbnails": {
                "count": len(found["thumbnails"]),
                "bytes": sum(p.stat().st_size for p in found["thumbnails"]),
            },
        }
    )


@router.post("/orphans/clean")
async def clean_orphans(
    request: Request,
    _ctx: AuthContext = Depends(get_auth),
    session: Session = Depends(get_db),
):
    found = _scan_orphans(request.app.state.settings, session)
    deleted = 0
    freed = 0
    for path in [*found["originals"], *found["thumbnails"]]:
        try:
            size = path.stat().st_size
            path.unlink()
            deleted += 1
            freed += size
        except OSError:
            continue
    return success({"deleted": deleted, "bytes": freed})
