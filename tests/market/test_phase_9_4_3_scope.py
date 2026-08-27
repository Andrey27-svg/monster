from __future__ import annotations

import inspect

from monster.api.app import _financial_background_allowed, _public_market_tasks_allowed
from monster.common.config import Settings
from monster.forward.protocol import frozen_component_fingerprints
from monster.market import binance, bybit, live, websocket_runtime
from monster.runtime.models import RuntimeState


BASELINE_FINGERPRINT = "656b663e53a9dfa4041606648434aab1133168b0d83604cda0040cd229091445"
FINANCIAL_FINGERPRINT = "a414e48889bcedb869566a997ce6e7843756852959fdcc706345757c55b4d59d"


def test_frozen_baseline_fingerprint_is_unchanged() -> None:
    assert frozen_component_fingerprints(Settings())["baseline"] == BASELINE_FINGERPRINT


def test_phase_8_6_financial_fingerprint_is_unchanged() -> None:
    assert frozen_component_fingerprints(Settings())["all"] == FINANCIAL_FINGERPRINT


def test_market_hotfix_has_no_financial_or_scanner_dependencies() -> None:
    source = "\n".join(
        inspect.getsource(module)
        for module in (binance, bybit, live, websocket_runtime)
    )
    forbidden = (
        "monster.decision",
        "monster.risk",
        "monster.scanner",
        "monster.paper",
        "monster.forward",
    )
    assert all(item not in source for item in forbidden)


def test_public_ws_endpoints_are_unsigned_spot_endpoints() -> None:
    settings = Settings()
    assert settings.market_data_ws_url == "wss://data-stream.binance.vision/stream"
    assert settings.bybit_market_data_ws_url == "wss://stream.bybit.com/v5/public/spot"
    assert "api_key" not in settings.market_data_ws_url.lower()
    assert "api_key" not in settings.bybit_market_data_ws_url.lower()


def test_market_hotfix_imports_neither_llm_nor_gpu_runtime() -> None:
    source = "\n".join(
        inspect.getsource(module).lower()
        for module in (binance, bybit, live, websocket_runtime)
    )
    assert "openai" not in source
    assert "torch" not in source
    assert "cuda" not in source


def test_research_and_financial_workers_remain_gated_while_ws_is_allowed() -> None:
    state = RuntimeState.RECOVERY_REQUIRED
    assert _public_market_tasks_allowed(enabled=True, runtime_state=state)
    assert not _financial_background_allowed(state)
