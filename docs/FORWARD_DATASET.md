# Forward evidence dataset

`forward-evidence-dataset-v1` is a bounded, machine-readable export of one
preregistered experiment. It is evidence, not a training set and not a strategy
configuration.

Each item contains exactly one immutable enrollment, its optional closed result,
and the latest autopsy-attempt link. The enrollment embeds the entry-known
snapshot: Decision input, Feature/Scanner state, Risk authorization, Regime/Shock,
cross-exchange observation, `MONSTER_KNOWN_AT_TIME` event/claim IDs, configured
source health and component fingerprints. Existing candles, source documents,
Paper fills and complete autopsies remain referenced by identity/fingerprint and
are not copied into a giant feature table.

The export includes eligible and excluded candidates. Consumers must not filter
by PnL, label, news availability or autopsy success. Closed-trade financial
denominators use all eligible completed trades; diagnostic denominators explicitly
state whether they use completed or completed-and-autopsied trades. Open,
autopsy-pending and failed rows remain visible.

Identity is content-addressed. Repeating an export at a different wall-clock time
preserves the evidence fingerprint; `generated_at` is metadata outside that
fingerprint. Any future diagnostic revision creates a new downstream evidence
link and never rewrites the financial enrollment/result.

PowerShell export:

```powershell
.venv\Scripts\python.exe scripts\forward_validation.py export `
  --experiment-id <id> --output artifacts\forward-evidence.json
```

Limitations: the configured public-source set is not comprehensive; missing
coverage cannot mean that no event existed. The dataset contains no causal
probabilities, buy/sell recommendation, private API data, real execution or
automatic learning.

