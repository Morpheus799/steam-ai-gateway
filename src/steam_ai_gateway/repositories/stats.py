from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import ColumnElement, case, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.models.provider import UsageLog
from steam_ai_gateway.schemas.admin import (
    StatsBreakdownItem,
    StatsOverviewResponse,
    StatsTimeBucket,
)

GroupByField = Literal["app_id", "steam_id", "plugin_name", "slot_name", "model_alias"]
SortByField = Literal["cost", "requests", "tokens"]
Granularity = Literal["hour", "day"]

GROUP_BY_COLUMNS: dict[GroupByField, Any] = {
    "app_id": UsageLog.app_id,
    "steam_id": UsageLog.steam_id,
    "plugin_name": UsageLog.plugin_name,
    "slot_name": UsageLog.slot_name,
    "model_alias": UsageLog.model_alias,
}


def to_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_decimal(value: Any) -> Decimal:
    if value is None:
        return Decimal("0")
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


@dataclass(frozen=True, slots=True)
class StatsFilter:
    start_at: datetime | None = None
    end_at: datetime | None = None
    app_id: int | None = None
    steam_id: str | None = None
    plugin_name: str | None = None
    slot_name: str | None = None
    model_alias: str | None = None


class StatsRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _dialect_name(self) -> str:
        bind = self._session.bind
        if bind is None:
            return "sqlite"
        return bind.dialect.name

    @staticmethod
    def _build_conditions(filters: StatsFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if filters.start_at is not None:
            conditions.append(UsageLog.created_at >= to_utc(filters.start_at))
        if filters.end_at is not None:
            conditions.append(UsageLog.created_at <= to_utc(filters.end_at))
        if filters.app_id is not None:
            conditions.append(UsageLog.app_id == filters.app_id)
        if filters.steam_id is not None:
            conditions.append(UsageLog.steam_id == filters.steam_id)
        if filters.plugin_name is not None:
            conditions.append(UsageLog.plugin_name == filters.plugin_name)
        if filters.slot_name is not None:
            conditions.append(UsageLog.slot_name == filters.slot_name)
        if filters.model_alias is not None:
            conditions.append(UsageLog.model_alias == filters.model_alias)
        return conditions

    def _bucket_expr(self, granularity: Granularity) -> ColumnElement[str]:
        dialect = self._dialect_name()
        if dialect == "postgresql":
            if granularity == "hour":
                return func.to_char(
                    func.date_trunc("hour", func.timezone("UTC", UsageLog.created_at)),
                    'YYYY-MM-DD"T"HH24:00:00"Z"',
                )
            return func.to_char(
                func.date_trunc("day", func.timezone("UTC", UsageLog.created_at)),
                "YYYY-MM-DD",
            )
        if granularity == "hour":
            return func.strftime("%Y-%m-%dT%H:00:00Z", UsageLog.created_at)
        return func.strftime("%Y-%m-%d", UsageLog.created_at)

    @staticmethod
    def _base_agg_columns() -> tuple[Any, ...]:
        return (
            func.count(UsageLog.id).label("total_requests"),
            func.coalesce(func.sum(case((UsageLog.status == "success", 1), else_=0)), 0).label(
                "success_requests"
            ),
            func.coalesce(func.sum(UsageLog.prompt_tokens), 0).label("total_prompt_tokens"),
            func.coalesce(func.sum(UsageLog.completion_tokens), 0).label("total_completion_tokens"),
            func.coalesce(func.sum(UsageLog.cost_usd), 0).label("total_cost_usd"),
            func.coalesce(func.avg(UsageLog.latency_ms), 0.0).label("avg_latency_ms"),
        )

    @staticmethod
    def _unpack_base_metrics(row: Any) -> dict[str, Any]:
        total_requests = int(row.total_requests or 0)
        success_requests = int(row.success_requests or 0)
        prompt_tokens = int(row.total_prompt_tokens or 0)
        completion_tokens = int(row.total_completion_tokens or 0)
        return {
            "total_requests": total_requests,
            "success_requests": success_requests,
            "failed_requests": total_requests - success_requests,
            "total_prompt_tokens": prompt_tokens,
            "total_completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "total_cost_usd": _to_decimal(row.total_cost_usd),
            "avg_latency_ms": round(float(row.avg_latency_ms or 0.0), 2),
        }

    async def get_overview(self, filters: StatsFilter) -> StatsOverviewResponse:
        conditions = self._build_conditions(filters)
        stmt = select(
            *self._base_agg_columns(),
            func.avg(UsageLog.ttft_ms).label("avg_ttft_ms"),
        ).where(*conditions)

        row = (await self._session.execute(stmt)).one()

        distinct_players_subq = (
            select(UsageLog.app_id, UsageLog.steam_id).where(*conditions).distinct().subquery()
        )
        active_players = int(
            (
                await self._session.execute(select(func.count()).select_from(distinct_players_subq))
            ).scalar_one()
        )

        metrics = self._unpack_base_metrics(row)
        total_requests = metrics["total_requests"]
        return StatsOverviewResponse(
            **metrics,
            success_rate=(
                round(metrics["success_requests"] / total_requests, 6)
                if total_requests > 0
                else 0.0
            ),
            avg_ttft_ms=round(float(row.avg_ttft_ms), 2) if row.avg_ttft_ms is not None else None,
            active_players=active_players,
        )

    async def get_timeseries(
        self,
        filters: StatsFilter,
        *,
        granularity: Granularity,
    ) -> list[StatsTimeBucket]:
        conditions = self._build_conditions(filters)
        bucket_col = self._bucket_expr(granularity).label("bucket")
        stmt = (
            select(bucket_col, *self._base_agg_columns())
            .where(*conditions)
            .group_by(bucket_col)
            .order_by(bucket_col.asc())
        )
        rows = (await self._session.execute(stmt)).all()
        return [
            StatsTimeBucket(bucket=str(row.bucket), **self._unpack_base_metrics(row))
            for row in rows
        ]

    async def get_breakdown(
        self,
        filters: StatsFilter,
        *,
        group_by: GroupByField,
        sort_by: SortByField,
        limit: int,
    ) -> list[StatsBreakdownItem]:
        conditions = self._build_conditions(filters)
        group_col = GROUP_BY_COLUMNS[group_by].label("group_key")
        base_cols = self._base_agg_columns()
        total_req_expr = base_cols[0]
        cost_expr = base_cols[4]
        total_tokens_expr = (
            func.coalesce(func.sum(UsageLog.prompt_tokens), 0)
            + func.coalesce(func.sum(UsageLog.completion_tokens), 0)
        ).label("total_tokens")

        order_map = {
            "cost": (desc(cost_expr), desc(total_req_expr)),
            "requests": (desc(total_req_expr), desc(cost_expr)),
            "tokens": (desc(total_tokens_expr), desc(cost_expr)),
        }

        stmt = (
            select(
                group_col,
                *base_cols,
                total_tokens_expr,
                func.avg(UsageLog.ttft_ms).label("avg_ttft_ms"),
            )
            .where(*conditions)
            .group_by(group_col)
            .order_by(*order_map[sort_by])
            .limit(limit)
        )
        rows = (await self._session.execute(stmt)).all()
        items: list[StatsBreakdownItem] = []
        for row in rows:
            metrics = self._unpack_base_metrics(row)
            total_requests = metrics["total_requests"]
            items.append(
                StatsBreakdownItem(
                    key=str(row.group_key),
                    **metrics,
                    success_rate=(
                        round(metrics["success_requests"] / total_requests, 6)
                        if total_requests > 0
                        else 0.0
                    ),
                    avg_ttft_ms=(
                        round(float(row.avg_ttft_ms), 2) if row.avg_ttft_ms is not None else None
                    ),
                )
            )
        return items
