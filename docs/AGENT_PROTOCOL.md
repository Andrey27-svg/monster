# Phase 9.0A agent protocol

Версия: `agent-sandbox-v1`. Prompt contracts: `bull-agent-v1`, `bear-agent-v1`,
`news-agent-v1`, `source-agent-v1`, `skeptic-agent-v1`, `coordinator-v1`.

Фиксированный граф имеет максимум шесть вызовов:

```text
PreparedEvidenceBundle
  -> Bull | Bear | News | Source (independent)
  -> Skeptic (bundle + four structured opinions)
  -> Coordinator (bundle + panel + Skeptic)
  -> ResearchConclusion
```

Bull ищет конструктивные evidence, условия и invalidation. Bear проверяет
extension, false-breakout, hostile regime/shock, costs и counterevidence. News
разделяет publication/observation/backfill и говорит «временно согласуется», а не
«вызвало». Source считает независимые origins, а не число копий. Skeptic ищет
unsupported claims, leakage, copy inflation, ignored contradiction, outcome и
causal bias. Coordinator сохраняет disagreement; majority vote не используется.

`AgentOpinion` содержит только краткие claims, evidence/counterevidence,
uncertainty, missing data и categorical strength. Hidden chain-of-thought
(внутреннее пошаговое рассуждение модели) не запрашивается и не хранится.
`ABSTAIN` (отказ от вывода при недостатке данных) является успешным результатом.

Conclusion states: `INTERESTING`, `MIXED`, `WEAK`, `CONFLICTED`,
`INSUFFICIENT_EVIDENCE`, `AVOID_RESEARCH_THESIS`. Это исследовательские состояния,
не торговые команды.

