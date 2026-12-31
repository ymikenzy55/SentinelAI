from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sentinelai.api.dependencies import get_session, require_administrator
from sentinelai.api.schemas import AgentRunResponse, AuditLogResponse
from sentinelai.models import AgentRun, AuditLog, User

router = APIRouter()


@router.get("/admin/agent-runs", response_model=list[AgentRunResponse])
async def list_agent_runs(
    _: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AgentRun]:
    result = await session.scalars(
        select(AgentRun).order_by(AgentRun.started_at.desc()).limit(limit)
    )
    return list(result)


@router.get("/admin/audit-logs", response_model=list[AuditLogResponse])
async def list_audit_logs(
    _: Annotated[User, Depends(require_administrator)],
    session: Annotated[AsyncSession, Depends(get_session)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[AuditLog]:
    result = await session.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit)
    )
    return list(result)
