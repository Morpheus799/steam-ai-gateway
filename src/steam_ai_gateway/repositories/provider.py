from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from steam_ai_gateway.models.provider import ProviderChannel


class ProviderChannelRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def list_active(self) -> list[ProviderChannel]:
        stmt = (
            select(ProviderChannel)
            .where(ProviderChannel.is_active.is_(True))
            .order_by(ProviderChannel.priority.asc(), ProviderChannel.id.asc())
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())
