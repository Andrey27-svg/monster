from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Select, case, func, select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.market.models import Candle, Symbol, Timeframe
from monster.storage.models import OHLCVCandle


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _to_domain(row: OHLCVCandle) -> Candle:
    return Candle(
        symbol=Symbol(row.symbol),
        timeframe=Timeframe(row.timeframe),
        open_time=_utc(row.open_time),
        close_time=_utc(row.close_time),
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
        quote_volume=row.quote_volume,
        number_of_trades=row.number_of_trades,
        is_closed=row.is_closed,
        source=row.source,
        event_time=_utc(row.updated_at),
        received_at=_utc(row.updated_at),
        created_at=_utc(row.created_at),
        updated_at=_utc(row.updated_at),
    )


class SQLAlchemyCandleRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    def _identity_query(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        open_time: datetime,
        source: str,
    ) -> Select[tuple[OHLCVCandle]]:
        return select(OHLCVCandle).where(
            OHLCVCandle.symbol == symbol.value,
            OHLCVCandle.timeframe == timeframe.value,
            OHLCVCandle.open_time == open_time,
            OHLCVCandle.source == source,
        )

    async def upsert(self, candle: Candle) -> Candle:
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect in {"postgresql", "sqlite"}:
                return await self._atomic_upsert(session, candle, dialect=dialect)
            row = await session.scalar(
                self._identity_query(
                    candle.symbol,
                    candle.timeframe,
                    candle.open_time,
                    candle.source,
                ).with_for_update()
            )
            if row is not None and row.is_closed and not candle.is_closed:
                return _to_domain(row)
            if row is None:
                row = OHLCVCandle(
                    symbol=candle.symbol.value,
                    timeframe=candle.timeframe.value,
                    open_time=candle.open_time,
                    close_time=candle.close_time,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                    quote_volume=candle.quote_volume,
                    number_of_trades=candle.number_of_trades,
                    is_closed=candle.is_closed,
                    source=candle.source,
                )
                session.add(row)
            else:
                row.close_time = candle.close_time
                row.open = candle.open
                row.high = candle.high
                row.low = candle.low
                row.close = candle.close
                row.volume = candle.volume
                row.quote_volume = candle.quote_volume
                row.number_of_trades = candle.number_of_trades
                row.is_closed = row.is_closed or candle.is_closed
            await session.flush()
            await session.refresh(row)
            result = _to_domain(row)
        return result

    async def upsert_many(self, candles: Sequence[Candle]) -> int:
        if not candles:
            return 0
        values = [self._values(candle) for candle in candles]
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            if dialect not in {"postgresql", "sqlite"}:
                raise RuntimeError("bounded batch upsert requires PostgreSQL or SQLite")
            statement = (
                postgresql_insert(OHLCVCandle)
                if dialect == "postgresql"
                else sqlite_insert(OHLCVCandle)
            ).values(values)
            statement = self._on_conflict(statement).returning(OHLCVCandle.id)
            written = len((await session.scalars(statement)).all())
        return written

    async def _atomic_upsert(
        self, session: AsyncSession, candle: Candle, *, dialect: str
    ) -> Candle:
        values = self._values(candle)
        statement = (
            postgresql_insert(OHLCVCandle)
            if dialect == "postgresql"
            else sqlite_insert(OHLCVCandle)
        ).values(**values)
        statement = self._on_conflict(statement).returning(OHLCVCandle)
        row = (await session.execute(statement)).scalar_one()
        return _to_domain(row)

    @staticmethod
    def _values(candle: Candle) -> dict[str, object]:
        return {
            "symbol": candle.symbol.value,
            "timeframe": candle.timeframe.value,
            "open_time": candle.open_time,
            "close_time": candle.close_time,
            "open": candle.open,
            "high": candle.high,
            "low": candle.low,
            "close": candle.close,
            "volume": candle.volume,
            "quote_volume": candle.quote_volume,
            "number_of_trades": candle.number_of_trades,
            "is_closed": candle.is_closed,
            "source": candle.source,
        }
    @staticmethod
    def _on_conflict(statement):
        excluded = statement.excluded
        keep_closed = OHLCVCandle.is_closed.is_(True) & excluded.is_closed.is_(False)
        mutable = {
            name: case(
                (keep_closed, getattr(OHLCVCandle, name)),
                else_=getattr(excluded, name),
            )
            for name in (
                "close_time",
                "open",
                "high",
                "low",
                "close",
                "volume",
                "quote_volume",
                "number_of_trades",
            )
        }
        mutable["is_closed"] = case(
            (OHLCVCandle.is_closed.is_(True), True), else_=excluded.is_closed
        )
        mutable["updated_at"] = func.now()
        return statement.on_conflict_do_update(
            index_elements=["symbol", "timeframe", "open_time", "source"],
            set_=mutable,
        )

    async def get_latest(
        self, symbol: Symbol, timeframe: Timeframe, *, limit: int, source: str | None = None
    ) -> list[Candle]:
        conditions = [
            OHLCVCandle.symbol == symbol.value,
            OHLCVCandle.timeframe == timeframe.value,
        ]
        if source is not None:
            conditions.append(OHLCVCandle.source == source)
        query = (
            select(OHLCVCandle)
            .where(*conditions)
            .order_by(OHLCVCandle.open_time.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_to_domain(row) for row in reversed(rows)]

    async def get_latest_closed_at(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        as_of: datetime,
        limit: int,
        source: str | None = None,
    ) -> list[Candle]:
        point = _utc(as_of)
        conditions = [
            OHLCVCandle.symbol == symbol.value,
            OHLCVCandle.timeframe == timeframe.value,
            OHLCVCandle.is_closed.is_(True),
            OHLCVCandle.close_time <= point,
            OHLCVCandle.updated_at <= point,
        ]
        if source is not None:
            conditions.append(OHLCVCandle.source == source)
        query = (
            select(OHLCVCandle)
            .where(*conditions)
            .order_by(OHLCVCandle.open_time.desc())
            .limit(limit)
        )
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return [_to_domain(row) for row in reversed(rows)]

    async def get_range(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]:
        conditions = [
            OHLCVCandle.symbol == symbol.value,
            OHLCVCandle.timeframe == timeframe.value,
            OHLCVCandle.open_time >= start_time,
            OHLCVCandle.open_time < end_time,
        ]
        if source is not None:
            conditions.append(OHLCVCandle.source == source)
        query = select(OHLCVCandle).where(*conditions).order_by(OHLCVCandle.open_time)
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [_to_domain(row) for row in rows]

    async def get_multi_range(
        self,
        symbols: Sequence[Symbol],
        timeframe: Timeframe,
        *,
        start_time: datetime,
        end_time: datetime,
        source: str | None = None,
    ) -> list[Candle]:
        symbol_values = [symbol.value for symbol in symbols]
        conditions = [
            OHLCVCandle.symbol.in_(symbol_values),
            OHLCVCandle.timeframe == timeframe.value,
            OHLCVCandle.open_time >= start_time,
            OHLCVCandle.open_time < end_time,
        ]
        if source is not None:
            conditions.append(OHLCVCandle.source == source)
        # CASE preserves the immutable ReplayConfig symbol order independently
        # from database collation or physical row order.
        symbol_order = case(
            {value: index for index, value in enumerate(symbol_values)},
            value=OHLCVCandle.symbol,
            else_=len(symbol_values),
        )
        query = (
            select(OHLCVCandle)
            .where(*conditions)
            .order_by(OHLCVCandle.open_time, symbol_order, OHLCVCandle.source)
        )
        async with self._sessions() as session:
            rows = (await session.scalars(query)).all()
        return [_to_domain(row) for row in rows]

    async def get_last_closed(
        self, symbol: Symbol, timeframe: Timeframe, *, source: str | None = None
    ) -> Candle | None:
        conditions = [
            OHLCVCandle.symbol == symbol.value,
            OHLCVCandle.timeframe == timeframe.value,
            OHLCVCandle.is_closed.is_(True),
        ]
        if source is not None:
            conditions.append(OHLCVCandle.source == source)
        query = (
            select(OHLCVCandle)
            .where(*conditions)
            .order_by(OHLCVCandle.open_time.desc())
            .limit(1)
        )
        async with self._sessions() as session:
            row = await session.scalar(query)
        return _to_domain(row) if row is not None else None

    async def get_by_identity(
        self,
        symbol: Symbol,
        timeframe: Timeframe,
        open_time: datetime,
        source: str,
    ) -> Candle | None:
        async with self._sessions() as session:
            row = await session.scalar(
                self._identity_query(symbol, timeframe, open_time, source)
            )
        return _to_domain(row) if row is not None else None
