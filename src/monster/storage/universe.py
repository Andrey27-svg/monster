from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from monster.storage.models import (
    UniverseAssetRow, UniverseLifecycleEventRow, UniverseSymbolHistoryRow,
    UniverseVenueInstrumentRow,
)
from monster.universe.models import Asset, AssetSymbolHistory, InstrumentLifecycleEvent, VenueInstrument


class SQLAlchemyUniverseRepository:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    @staticmethod
    def _insert(dialect: str, row_type, values):
        if dialect == "postgresql":
            return postgresql_insert(row_type).values(**values)
        if dialect == "sqlite":
            return sqlite_insert(row_type).values(**values)
        raise RuntimeError("universe storage requires PostgreSQL or SQLite")

    async def _save(self, row_type, key: str, values: dict, value, model) -> bool:
        payload = value.model_dump(mode="json")
        values["payload"] = payload
        async with self._sessions() as session, session.begin():
            dialect = session.bind.dialect.name if session.bind is not None else ""
            result = await session.execute(self._insert(dialect, row_type, values).on_conflict_do_nothing())
            if not result.rowcount:
                row = await session.get(row_type, key)
                if row is None or model.model_validate(row.payload) != value:
                    raise ValueError("immutable universe record conflict")
            return bool(result.rowcount)

    async def save_asset(self, value: Asset) -> bool:
        return await self._save(UniverseAssetRow, value.asset_id, {
            "asset_id": value.asset_id, "identity_key": value.identity_key,
            "canonical_symbol": value.canonical_symbol, "first_known_at": value.first_known_at,
        }, value, Asset)

    async def save_instrument(self, value: VenueInstrument) -> bool:
        return await self._save(UniverseVenueInstrumentRow, value.instrument_id, {
            "instrument_id": value.instrument_id, "asset_id": value.asset_id,
            "venue": value.venue.value, "market_type": value.market_type.value,
            "venue_symbol": value.venue_symbol, "quote_asset": value.quote_asset,
            "source_instrument_id": value.source_instrument_id,
            "first_known_at": value.first_known_at,
        }, value, VenueInstrument)

    async def append_lifecycle(self, value: InstrumentLifecycleEvent) -> bool:
        return await self._save(UniverseLifecycleEventRow, value.event_id, {
            "event_id": value.event_id, "instrument_id": value.instrument_id,
            "status": value.status.value, "effective_at": value.effective_at,
            "observed_at": value.observed_at, "recorded_at": value.recorded_at,
            "fingerprint": value.fingerprint,
        }, value, InstrumentLifecycleEvent)

    async def append_symbol(self, value: AssetSymbolHistory) -> bool:
        return await self._save(UniverseSymbolHistoryRow, value.symbol_event_id, {
            "symbol_event_id": value.symbol_event_id, "asset_id": value.asset_id,
            "symbol": value.symbol, "effective_from": value.effective_from,
            "observed_at": value.observed_at, "recorded_at": value.recorded_at,
            "fingerprint": value.fingerprint,
        }, value, AssetSymbolHistory)

    async def _list(self, row_type, model, order_by, condition=None):
        query = select(row_type)
        if condition is not None:
            query = query.where(condition)
        query = query.order_by(*order_by)
        async with self._sessions() as session:
            rows = list((await session.scalars(query)).all())
        return tuple(model.model_validate(row.payload) for row in rows)

    async def list_assets(self):
        return await self._list(UniverseAssetRow, Asset, (UniverseAssetRow.asset_id,))

    async def list_instruments(self):
        return await self._list(UniverseVenueInstrumentRow, VenueInstrument, (UniverseVenueInstrumentRow.instrument_id,))

    async def list_lifecycle(self, instrument_ids):
        if not instrument_ids:
            return ()
        return await self._list(UniverseLifecycleEventRow, InstrumentLifecycleEvent,
                                (UniverseLifecycleEventRow.effective_at, UniverseLifecycleEventRow.event_id),
                                UniverseLifecycleEventRow.instrument_id.in_(instrument_ids))

    async def list_symbols(self, asset_ids):
        if not asset_ids:
            return ()
        return await self._list(UniverseSymbolHistoryRow, AssetSymbolHistory,
                                (UniverseSymbolHistoryRow.effective_from, UniverseSymbolHistoryRow.symbol_event_id),
                                UniverseSymbolHistoryRow.asset_id.in_(asset_ids))
