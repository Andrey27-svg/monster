from __future__ import annotations

from monster.autopsy.protocol import (
    CAUSAL_PROTOCOL_VERSION,
    EXPERIENCE_TAXONOMY_VERSION,
    CausalProtocolConfig,
)
from monster.common.config import Settings
from monster.common.fingerprint import fingerprint
from monster.decision.configuration import decision_policy_from_settings
from monster.features.calculator import FeatureCalculator
from monster.intelligence.registry import default_source_registry
from monster.risk.configuration import risk_policy_from_settings
from monster.scanner.scoring import OpportunityScorer, ScannerThresholds
from monster.scanner.service import ScannerService


FORWARD_EVALUATION_VERSION = "forward-evaluation-v1"
INCLUSION_RULES_VERSION = "forward-inclusion-v1"
EXCLUSION_RULES_VERSION = "forward-exclusion-v1"
FORWARD_HYPOTHESIS_VERSION = "forward-hypotheses-v1"
FORWARD_DATASET_VERSION = "forward-evidence-dataset-v1"
INTELLIGENCE_PROCESSING_VERSION = "external-snapshot-v1"
FEATURE_VERSION = "features-v1"
SCANNER_VERSION = "scanner-v1"
EXECUTION_VERSION = "live-realistic-execution-v1"
MILESTONES = (10, 30, 50, 100)
MAX_WORKERS = 2


def frozen_component_fingerprints(settings: Settings) -> dict[str, str]:
    decision = decision_policy_from_settings(settings).config
    risk = risk_policy_from_settings(settings).config
    feature = FeatureCalculator(max_age_seconds=settings.features_max_age_seconds)
    scanner = ScannerService(OpportunityScorer(ScannerThresholds(
        quiet_max=settings.scanner_quiet_max_score,
        normal_max=settings.scanner_normal_max_score,
        interesting_max=settings.scanner_interesting_max_score,
    )))
    execution = {
        "version": EXECUTION_VERSION,
        "rub_per_usdt": settings.paper_rub_per_usdt,
        "fee_bps": settings.paper_fee_bps,
        "spread_bps": settings.paper_spread_bps,
        "slippage_bps": settings.paper_slippage_bps,
        "adverse_buffer_bps": settings.paper_adverse_buffer_bps,
        "order_book_depth": settings.paper_order_book_depth_limit,
        "fallback": settings.paper_execution_fallback_enabled,
    }
    regime = {key: value for key, value in settings.model_dump(mode="python").items() if key.startswith("regime_")}
    shock = {key: value for key, value in settings.model_dump(mode="python").items() if key.startswith("systemic_shock_")}
    causal = CausalProtocolConfig(
        max_workers=settings.autopsy_max_workers,
        max_trades_per_run=settings.autopsy_max_trades_per_run,
    )
    registry = default_source_registry()
    values = {
        "feature": feature.config_fingerprint,
        "scanner": scanner.config_fingerprint,
        "decision": fingerprint(decision.model_dump(mode="python")),
        "risk": fingerprint(risk.model_dump(mode="python")),
        "execution": fingerprint(execution),
        "regime": fingerprint(regime),
        "shock": fingerprint(shock),
        "causal_protocol": causal.fingerprint,
        "experience_taxonomy": fingerprint(EXPERIENCE_TAXONOMY_VERSION),
        "intelligence_processing": fingerprint(INTELLIGENCE_PROCESSING_VERSION),
        "source_registry": registry.fingerprint,
        "inclusion_rules": fingerprint(INCLUSION_RULES_VERSION),
        "exclusion_rules": fingerprint(EXCLUSION_RULES_VERSION),
        "evaluation_protocol": fingerprint(FORWARD_EVALUATION_VERSION),
        "hypotheses": fingerprint(FORWARD_HYPOTHESIS_VERSION),
    }
    values["baseline"] = fingerprint({
        "version": settings.decision_version,
        "decision": values["decision"],
        "risk": values["risk"],
        "execution": values["execution"],
    })
    values["diagnostic"] = fingerprint({
        "causal_protocol": CAUSAL_PROTOCOL_VERSION,
        "causal": values["causal_protocol"],
        "experience": values["experience_taxonomy"],
    })
    # Eligibility is frozen against the financial/decision path. Diagnostic
    # revisions remain append-only evidence and must not silently move a trade
    # to another financial cohort.
    values["all"] = fingerprint({
        key: values[key]
        for key in (
            "feature", "scanner", "decision", "risk", "execution", "regime",
            "shock", "source_registry", "inclusion_rules", "exclusion_rules",
            "evaluation_protocol", "hypotheses", "baseline",
        )
    })
    return values


def sample_warning(completed: int) -> str:
    if completed < 30:
        return "VERY_SMALL_SAMPLE"
    if completed < 50:
        return "EARLY_SAMPLE"
    if completed < 100:
        return "INTERMEDIATE_SAMPLE"
    return "FIRST_MEANINGFUL_FORWARD_COHORT"
