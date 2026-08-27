from __future__ import annotations

from monster.runtime.compatibility import (
    APPROVED_MIGRATIONS, AffectedDomain, SchemaCompatibilityClass,
)


def test_phase95_migration_is_explicitly_registered():
    value = next(item for item in APPROVED_MIGRATIONS
                 if item.to_revision == "20260820_0024")
    assert value.from_revision == "20260818_0023"
    assert value.compatibility_class is SchemaCompatibilityClass.NON_FINANCIAL_ADDITIVE
    assert value.affected_domains == (
        AffectedDomain.ONCHAIN_EVENT_INTELLIGENCE_RESEARCH_ONLY,
    )
    assert value.financial_runtime_compatible and value.fingerprint_is_valid()


def test_phase95_migration_adds_research_relations_only():
    value = next(item for item in APPROVED_MIGRATIONS
                 if item.to_revision == "20260820_0024")
    assert value.added_relations
    assert all(name.startswith("research_") for name in value.added_relations)
    assert not value.modified_relations and not value.removed_relations


def test_phase95_migration_is_append_only_at_database_boundary():
    from pathlib import Path
    text = Path(
        "migrations/versions/20260820_0024_onchain_event_intelligence.py"
    ).read_text(encoding="utf-8")
    assert "BEFORE UPDATE OR DELETE" in text
    assert "reject_external_intelligence_mutation" in text
    assert "ohlcv_candles" not in text and "paper_" not in text and "risk_" not in text


def test_unknown_future_schema_remains_unregistered_fail_closed():
    assert not any(item.to_revision == "future_unknown" for item in APPROVED_MIGRATIONS)
