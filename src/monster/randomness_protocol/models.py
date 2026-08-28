from __future__ import annotations

from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from monster.common.fingerprint import fingerprint


class PrimaryNull(StrEnum):
    MATCHED_ATTEMPT_BLIND_RANDOM = "MATCHED_ATTEMPT_BLIND_RANDOM"


class PrimaryMetric(StrEnum):
    NET_PNL_AFTER_COSTS_RUB = "NET_PNL_AFTER_COSTS_RUB"


class SecondaryControl(StrEnum):
    SCANNER_CONDITIONED_RANDOM = "SCANNER_CONDITIONED_RANDOM"
    TIMING_ONLY_RANDOM = "TIMING_ONLY_RANDOM"
    SYMBOL_ONLY_RANDOM = "SYMBOL_ONLY_RANDOM"


class AttemptContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    definition: str = "selector candidate submitted to the common downstream Risk/Execution path"
    matching_unit: str = "ENTRY_ATTEMPTS"
    explicitly_not_matched: tuple[str, ...] = (
        "RISK_APPROVALS", "EXECUTED_ENTRIES", "COMPLETED_TRADES", "WINNERS",
    )
    block: str = "UTC_CALENDAR_DAY"
    block_rule: str = (
        "for each UTC day D, random attempt count equals baseline attempt count on D; "
        "baseline timestamps are not retained"
    )
    baseline_budget_event_source: str = (
        "COUNT_BASELINE_SELECTOR_CANDIDATES_SUBMITTED_TO_COMMON_DOWNSTREAM_"
        "RISK_EXECUTION_PATH_PER_UTC_DAY"
    )
    portfolio_state_semantics: str = (
        "SELECTED_CANDIDATE_ALWAYS_COUNTS_AS_ATTEMPT; COMMON_DOWNSTREAM_POSITION_"
        "AND_RISK_PATH_DECIDES_CAUSALLY"
    )
    replacement_after_downstream_rejection_forbidden: bool = True


class PrimarySamplingContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    replacement_policy: str = "WITHOUT_REPLACEMENT_WITHIN_UTC_DAY_BLOCK"
    candidate_identity: tuple[str, ...] = ("as_of", "symbol", "sequence")
    insufficient_candidates_policy: str = "INVALIDATE_PRIMARY_TRIAL_FAIL_CLOSED"
    insufficient_candidates_condition: str = "BLIND_ELIGIBLE_CANDIDATE_COUNT_LT_BASELINE_ATTEMPT_BUDGET_K"
    silent_budget_reduction_forbidden: bool = True
    fallback_to_replacement_forbidden: bool = True
    cross_block_borrowing_forbidden: bool = True
    eligibility_expansion_forbidden: bool = True
    selection_procedure: tuple[str, ...] = (
        "FORM_CANONICALLY_ORDERED_BLIND_ELIGIBLE_SET_FOR_UTC_DAY",
        "READ_BASELINE_ENTRY_ATTEMPT_BUDGET_K_FOR_UTC_DAY",
        "FAIL_CLOSED_IF_CANDIDATE_CAPACITY_LT_K",
        "INITIALIZE_DETERMINISTIC_PRNG_FROM_SIMULATION_SEED_AND_BLOCK_ID",
        "SELECT_K_UNIQUE_ROWS_WITHOUT_REPLACEMENT",
        "SORT_SELECTED_ROWS_BY_AS_OF_SYMBOL_SEQUENCE",
        "REPLAY_SELECTED_ATTEMPTS_THROUGH_COMMON_DOWNSTREAM_FINANCIAL_PATH",
    )
    selection_forbidden_dependencies: tuple[str, ...] = (
        "FUTURE_PNL", "FUTURE_RISK_RESULT", "FUTURE_EXECUTION_RESULT",
        "PREVIOUS_CANDIDATE_OUTCOME",
    )
    replay_state_dependency: str = "CAUSAL_PORTFOLIO_AND_RISK_STATE_AT_CANDIDATE_AS_OF_ONLY"
    competing_attempt_order: tuple[str, ...] = ("as_of", "symbol", "sequence")


class EmpiricalInferenceContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    alternative: str = "BASELINE_NET_PNL_GREATER_THAN_RANDOM"
    p_value_formula: str = (
        "(1 + count(random_net_pnl >= baseline_net_pnl)) / (simulation_count + 1)"
    )
    tie_handling: str = ">="
    correction: str = "PLUS_ONE"
    alpha: Decimal = Field(default=Decimal("0.05"), gt=0, lt=1)
    percentile_formula: str = (
        "100 * (count(random_net_pnl < baseline_net_pnl) + "
        "0.5 * count(random_net_pnl == baseline_net_pnl)) / simulation_count"
    )
    percentile_tie_handling: str = "MIDRANK_HALF_WEIGHT"


class SimulationContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    development_simulation_count: int = Field(default=100, gt=0)
    development_evidence_class: str = "NON_SCIENTIFIC_ENGINEERING_ONLY"
    scientific_simulation_count: int = Field(default=10_000, gt=0)
    scientific_count_is_sealed: bool = True
    deterministic_batches_required: bool = True
    bounded_memory_required: bool = True
    checkpoint_resume_semantics: str = "resume preserves simulation index, seed, and result semantics"
    aggregate_strategy: str = "stream aggregates; raw per-simulation results may be stored on disk"


class SeedContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    master_seed_binding: str = "BOUND_IN_SEALED_TRIAL_LEDGER_BEFORE_RUN"
    simulation_index_origin: int = 0
    derivation: str = (
        "uint64(first_16_hex(SHA256(canonical_json({protocol_version,trial_id,"
        "master_seed,simulation_index}))))"
    )
    process_hash_forbidden: bool = True
    wall_clock_forbidden: bool = True
    outcome_based_seed_selection_forbidden: bool = True
    candidate_order: tuple[str, ...] = ("as_of", "symbol", "sequence")


class DatasetContract(BaseModel):
    model_config = ConfigDict(frozen=True)

    selection_inputs: tuple[str, ...] = (
        "DATA_COMPLETENESS", "VENUE_AVAILABILITY", "SYMBOL_COVERAGE",
        "REGIME_DIVERSITY", "TEMPORAL_INTEGRITY", "INFRASTRUCTURE_QUALITY",
    )
    forbidden_selection_inputs: tuple[str, ...] = (
        "BASELINE_PNL", "BASELINE_RETURN", "BASELINE_WIN_RATE",
        "RANDOM_COMPARISON_RESULT", "FORWARD_N", "FORWARD_RESULTS",
    )
    known_period_use: str = "DEVELOPMENT_ENGINEERING_PARITY_ONLY"
    scientific_binding_required: tuple[str, ...] = (
        "tape_fingerprint", "dataset_fingerprint", "period", "universe", "timeframe",
        "row_count", "blind_eligibility_count", "scanner_eligibility_count",
        "baseline_eligibility_count",
    )


class RandomnessChallengeProtocol(BaseModel):
    model_config = ConfigDict(frozen=True)

    protocol_version: str = "randomness-challenge-protocol-v1"
    schema_version: str = "randomness-challenge-protocol-schema-v1"
    research_question: str = (
        "Does baseline-v1 select entries with measurable advantage over an appropriately "
        "matched random-entry null, when market data, universe, capital, Risk Engine, "
        "position sizing, exits, execution assumptions and costs are held constant?"
    )
    primary_null: PrimaryNull = PrimaryNull.MATCHED_ATTEMPT_BLIND_RANDOM
    attempt: AttemptContract = AttemptContract()
    primary_sampling: PrimarySamplingContract = PrimarySamplingContract()
    primary_eligibility: str = "CHALLENGE_TAPE_BLIND_MARKET_ELIGIBLE"
    held_constant: tuple[str, ...] = (
        "CHALLENGE_TAPE", "PERIOD", "UNIVERSE", "INITIAL_CAPITAL", "RISK_ENGINE",
        "POSITION_SIZING", "POSITION_MANAGEMENT", "EXITS", "EXECUTION_MODEL",
        "FEES", "SPREAD", "SLIPPAGE", "EVALUATION_END_HANDLING",
    )
    only_randomized_component: str = "ENTRY_SELECTION"
    secondary_controls: tuple[SecondaryControl, ...] = tuple(SecondaryControl)
    secondary_controls_are_diagnostic_only: bool = True
    non_random_benchmarks: tuple[str, ...] = (
        "NO_TRADE", "EQUAL_WEIGHT_BUY_AND_HOLD", "EXISTING_SIMPLE_TECHNICAL_BASELINE_IF_AVAILABLE",
    )
    benchmarks_excluded_from_random_distribution: bool = True
    primary_metric: PrimaryMetric = PrimaryMetric.NET_PNL_AFTER_COSTS_RUB
    secondary_metrics: tuple[str, ...] = (
        "GROSS_PNL_RUB", "NET_PNL_AFTER_COSTS_RUB", "FEES_RUB",
        "NET_EXPECTANCY_PER_COMPLETED_TRADE_RUB", "GROSS_EXPECTANCY_PER_COMPLETED_TRADE_RUB",
        "PROFIT_FACTOR", "MAX_DRAWDOWN_RUB", "TURNOVER_RUB", "EXPOSURE_TIME",
        "ENTRY_ATTEMPTS", "RISK_APPROVALS", "RISK_REDUCTIONS", "RISK_REJECTIONS",
        "EXECUTED_ENTRIES", "COMPLETED_TRADES", "WIN_COUNT", "LOSS_COUNT",
    )
    undefined_metric_semantics: str = "NULL_NOT_ZERO_OR_INFINITY"
    inference: EmpiricalInferenceContract = EmpiricalInferenceContract()
    statistical_edge_rule: str = "PRIMARY_EMPIRICAL_P_VALUE_LE_ALPHA"
    statistical_failure_wording: str = (
        "no statistically significant evidence of selection edge against primary null"
    )
    economic_viability_checks: tuple[str, ...] = (
        "NET_PNL_AFTER_COSTS_RUB_GT_ZERO", "NET_EXPECTANCY_GT_ZERO",
        "REPORT_COSTS_RELATIVE_TO_GROSS_PNL", "REPORT_MAX_DRAWDOWN",
        "COMPARE_NO_TRADE", "COMPARE_BUY_AND_HOLD",
    )
    statistical_and_economic_claims_are_independent: bool = True
    simulation: SimulationContract = SimulationContract()
    seed: SeedContract = SeedContract()
    dataset: DatasetContract = DatasetContract()
    cost_semantics_reference: str = "CURRENT_SHARED_HISTORICAL_EXECUTION_AND_PAPER_ACCOUNTING"
    evaluation_end_semantics_reference: str = "CURRENT_BASELINE_EVALUATION_PERIOD_END_FULL_EXIT"
    no_lookahead_rules: tuple[str, ...] = (
        "SELECTOR_SEES_ONLY_ROWS_AVAILABLE_AT_CURRENT_AS_OF",
        "FUTURE_ROWS_FORBIDDEN", "FUTURE_RETURNS_FORBIDDEN",
        "NEGATIVE_TIME_SHIFTS_NON_CAUSAL_DEBUG_ONLY_NOT_SCIENTIFIC_EVIDENCE",
    )
    baseline_parity_prerequisite: str = "PASS_AND_BOUND_IN_SEALED_TRIAL"
    future_trial_binding_fields: tuple[str, ...] = (
        "randomness_protocol_fingerprint", "tape_fingerprint", "dataset_fingerprint",
        "baseline_parity_fingerprint", "code_commit", "config_fingerprints", "universe",
        "period", "master_seed", "scientific_simulation_count", "primary_metric",
        "primary_null", "alpha", "success_failure_semantics",
    )
    invalidation_conditions: tuple[str, ...] = (
        "LOOKAHEAD", "TAPE_FINGERPRINT_MISMATCH", "BASELINE_PARITY_MISMATCH",
        "CODE_CONFIG_MISMATCH", "RISK_SEMANTICS_CHANGED", "EXECUTION_COST_SEMANTICS_CHANGED",
        "SEED_MISMATCH", "SIMULATION_COUNT_MISMATCH", "NONDETERMINISTIC_CANDIDATE_ORDER",
        "CORRUPTED_ARTIFACT", "PROTOCOL_MISMATCH",
    )
    same_trial_id_rerun_after_invalidation_forbidden: bool = True
    non_scientific_metadata: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def scientific_contract(self) -> "RandomnessChallengeProtocol":
        if self.primary_metric is not PrimaryMetric.NET_PNL_AFTER_COSTS_RUB:
            raise ValueError("primary metric must use supported net PnL after costs")
        if self.primary_null is not PrimaryNull.MATCHED_ATTEMPT_BLIND_RANDOM:
            raise ValueError("unknown primary null")
        if self.attempt.matching_unit != "ENTRY_ATTEMPTS":
            raise ValueError("protocol must match entry attempts, not executed trades")
        expected_budget_source = (
            "COUNT_BASELINE_SELECTOR_CANDIDATES_SUBMITTED_TO_COMMON_DOWNSTREAM_"
            "RISK_EXECUTION_PATH_PER_UTC_DAY"
        )
        if self.attempt.baseline_budget_event_source != expected_budget_source:
            raise ValueError("baseline attempt budget must come from selector-submitted attempts")
        expected_portfolio_semantics = (
            "SELECTED_CANDIDATE_ALWAYS_COUNTS_AS_ATTEMPT; COMMON_DOWNSTREAM_POSITION_"
            "AND_RISK_PATH_DECIDES_CAUSALLY"
        )
        if self.attempt.portfolio_state_semantics != expected_portfolio_semantics:
            raise ValueError("portfolio state must be handled causally by the common downstream path")
        if not self.attempt.replacement_after_downstream_rejection_forbidden:
            raise ValueError("downstream rejection must not trigger a replacement attempt")
        sampling = self.primary_sampling
        if sampling.replacement_policy != "WITHOUT_REPLACEMENT_WITHIN_UTC_DAY_BLOCK":
            raise ValueError("primary sampling must be without replacement within each block")
        if sampling.insufficient_candidates_policy != "INVALIDATE_PRIMARY_TRIAL_FAIL_CLOSED":
            raise ValueError("insufficient candidate capacity must invalidate primary trial")
        if sampling.insufficient_candidates_condition != (
            "BLIND_ELIGIBLE_CANDIDATE_COUNT_LT_BASELINE_ATTEMPT_BUDGET_K"
        ):
            raise ValueError("candidate capacity condition must compare blind eligibility with K")
        if not all((
            sampling.silent_budget_reduction_forbidden,
            sampling.fallback_to_replacement_forbidden,
            sampling.cross_block_borrowing_forbidden,
            sampling.eligibility_expansion_forbidden,
        )):
            raise ValueError("all insufficient-candidate fallbacks must remain forbidden")
        canonical_order = ("as_of", "symbol", "sequence")
        if sampling.candidate_identity != canonical_order or sampling.competing_attempt_order != canonical_order:
            raise ValueError("candidate identity and collision order must be canonical")
        expected_procedure = (
            "FORM_CANONICALLY_ORDERED_BLIND_ELIGIBLE_SET_FOR_UTC_DAY",
            "READ_BASELINE_ENTRY_ATTEMPT_BUDGET_K_FOR_UTC_DAY",
            "FAIL_CLOSED_IF_CANDIDATE_CAPACITY_LT_K",
            "INITIALIZE_DETERMINISTIC_PRNG_FROM_SIMULATION_SEED_AND_BLOCK_ID",
            "SELECT_K_UNIQUE_ROWS_WITHOUT_REPLACEMENT",
            "SORT_SELECTED_ROWS_BY_AS_OF_SYMBOL_SEQUENCE",
            "REPLAY_SELECTED_ATTEMPTS_THROUGH_COMMON_DOWNSTREAM_FINANCIAL_PATH",
        )
        if sampling.selection_procedure != expected_procedure:
            raise ValueError("primary selection procedure must match the v1 causal algorithm")
        if sampling.selection_forbidden_dependencies != (
            "FUTURE_PNL", "FUTURE_RISK_RESULT", "FUTURE_EXECUTION_RESULT",
            "PREVIOUS_CANDIDATE_OUTCOME",
        ):
            raise ValueError("primary selection dependencies must remain outcome-independent")
        if sampling.replay_state_dependency != "CAUSAL_PORTFOLIO_AND_RISK_STATE_AT_CANDIDATE_AS_OF_ONLY":
            raise ValueError("replay may depend only on causal portfolio and Risk state")
        if len(set(self.secondary_controls)) != len(self.secondary_controls):
            raise ValueError("secondary controls must be unique")
        if self.inference.p_value_formula != (
            "(1 + count(random_net_pnl >= baseline_net_pnl)) / (simulation_count + 1)"
        ):
            raise ValueError("unsupported empirical p-value formula")
        if not self.seed.derivation.strip():
            raise ValueError("seed derivation contract is required")
        if self.simulation.scientific_simulation_count <= 0:
            raise ValueError("scientific mode requires exact positive simulation count")
        if any("NEGATIVE_TIME_SHIFTS" in rule and "NOT_SCIENTIFIC" not in rule
               for rule in self.no_lookahead_rules):
            raise ValueError("future-data controls cannot be scientific nulls")
        return self

    def scientific_payload(self) -> dict:
        return self.model_dump(mode="python", exclude={"non_scientific_metadata"})

    @property
    def scientific_fingerprint(self) -> str:
        return fingerprint(self.scientific_payload())


class RandomnessProtocolArtifact(BaseModel):
    model_config = ConfigDict(frozen=True)

    protocol: RandomnessChallengeProtocol
    protocol_fingerprint: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def fingerprint_matches(self) -> "RandomnessProtocolArtifact":
        if self.protocol_fingerprint != self.protocol.scientific_fingerprint:
            raise ValueError("randomness protocol fingerprint mismatch")
        return self


def default_protocol() -> RandomnessChallengeProtocol:
    return RandomnessChallengeProtocol()
