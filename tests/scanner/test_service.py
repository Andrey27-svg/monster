from monster.market.models import Symbol
from monster.scanner.models import ScanState
from monster.scanner.scoring import OpportunityScorer
from monster.scanner.service import ScannerService
from tests.scanner.helpers import make_snapshot, update_feature_group


def test_ranking_is_deterministic_with_symbol_tiebreaker() -> None:
    service = ScannerService(OpportunityScorer())
    snapshots = [
        make_snapshot(Symbol.SOL_USDT),
        make_snapshot(Symbol.BTC_USDT),
        make_snapshot(Symbol.ETH_USDT),
    ]

    first = service.scan(snapshots)
    second = service.scan(list(reversed(snapshots)))

    assert [result.symbol for result in first] == [
        Symbol.BTC_USDT,
        Symbol.ETH_USDT,
        Symbol.SOL_USDT,
    ]
    assert [result.model_dump() for result in first] == [
        result.model_dump() for result in second
    ]
    assert [result.rank for result in first] == [1, 2, 3]


def test_unavailable_snapshot_is_returned_but_not_ranked() -> None:
    service = ScannerService(OpportunityScorer())
    unavailable = make_snapshot(Symbol.SOL_USDT).model_copy(
        update={
            "data_quality": make_snapshot(Symbol.SOL_USDT).data_quality.model_copy(
                update={"is_fresh": False}
            )
        }
    )
    interesting = update_feature_group(
        make_snapshot(Symbol.BTC_USDT),
        "volume",
        volume_ratio=3.0,
        volume_zscore=3.0,
    )

    results = service.scan([unavailable, interesting])

    assert results[0].symbol is Symbol.BTC_USDT
    assert results[0].rank == 1
    assert results[1].state is ScanState.UNAVAILABLE
    assert results[1].rank is None
