# PHV5 — SportsDataIO independent checker

PHV5 is a five-sport (NBA, CBB, NFL, CFB, NHL) independent checker. It prices a slate separately from the primary model and produces a disagreement report. It never blends or averages PHV5 and primary-model outputs.

## 1. Install and run

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## 2. Configure SportsDataIO

Set the API key outside source control:

```toml
# .streamlit/secrets.toml (do not commit this file)
SPORTSDATAIO_API_KEY = "YOUR_ROTATED_KEY"
```

Or set the `SPORTSDATAIO_API_KEY` environment variable. The connector sends the key in the `Ocp-Apim-Subscription-Key` header on every GET request. API base: `https://api.sportsdata.io/v3`.

The Live data engine has a connection-test path and a date-feed path per sport. Default endpoint paths are editable because feed names, data entitlements, and endpoint coverage vary by subscription. Confirm each selected feed against the SportsDataIO portal. HTTP success confirms access and parsing only; it does not make the trial data real. Retrieved payloads and canonical normalized records are persisted together in feed snapshots for inspection and subsequent mapping; automatic provider-field-to-model-metric mapping is not yet enabled, so projection metrics remain explicitly entered rather than silently inferred from an unverified schema.

## 3. FREE SCRAMBLED trial warning

SportsDataIO states that free-trial data is structurally representative but selected values (including scores, stats and odds) are scrambled. PHV5 therefore tags every connector response `TEST_SCRAMBLED`, persists that label with each snapshot, and displays a prominent test-data warning. Do not use trial values for real analysis, published results, model fitting, or betting decisions. A production key / licensed real data is required for that phase.

## 4. Audit and model requirements

- Structured availability rows include team, player, status and player value.
- Status multipliers: OUT 1.00, DOUBTFUL .90, QUESTIONABLE .50, PROBABLE .10, AVAILABLE/ACTIVE/IN 0.00.
- Availability cost is capped at 8.0 points per team.
- Adjusted margin and total are calculated together; both team scores are re-derived from that pair.
- The gate includes the margin-gap threshold of at least 4.0 points.
- Totals are marked shadow-only; that status does not veto qualifying spread/moneyline plays.
- Audit persistence retains opener, freeze, price taken, closing line, verification inputs, model inputs, projection and gate.
- Primary projections are stored only as comparison inputs. PHV5 never changes, blends or averages them.

## 5. Validation

Run:

```bash
python -m unittest discover -s tests -v
```

Tests cover header authentication, trial-mode tagging, availability status/cap behavior, score split invariants, market-specific gate behavior, checker separation and persistent audit fields. The local build environment cannot make authenticated outbound calls and Streamlit is not installed in this build runner, so a live key acceptance test must be run in your Streamlit deployment using the Live data engine. The ZIP intentionally does not contain the key.

## 6. Model limitation

This is a rebuilt working scaffold based on the supplied starter and explicit audit requirements. The five sport calculations remain transparent starter approximations. Original fitted coefficients, historical training data, opponent iterations, complete player-value calibration, and independent SRA data must be supplied and validated before production-grade pricing is claimed.

## Five-sport SportsDataIO adapters (Step 2)

PHV5 now includes a shared adapter registry for NBA, CBB, NFL, CFB and NHL in
`phv5/adapters.py`. Each adapter can fetch a logical feed (`schedule`, `teams`,
`players`, `player_stats`, `team_stats`, or `injuries`) and normalizes common
provider fields into a canonical envelope while preserving the complete original
provider record under `raw`. NHL records also normalize `goalie_status` and `goalie_confirmed` when those fields are supplied by the selected endpoint.

The Live data engine page lets you select the sport and feed, enter a documented
endpoint path, fetch it, store both the raw response and canonical normalized records, and inspect the saved canonical snapshot.
The documented date-schedule endpoints are prefilled. Other endpoint paths remain
configurable because feed names, parameters, and access rights differ by sport and
subscription. Do not treat an HTTP 200 response as proof that all feeds are enabled.

All free-trial responses are tagged `TEST_SCRAMBLED`. The adapters perform
structural normalization only; they do not claim scrambled player/team statistics
are valid inputs for real projections. Provider-specific statistical mapping into
PHV5 engine features is a later validation step.

API key configuration remains external: `SPORTSDATAIO_API_KEY` in Streamlit
Secrets or the environment. Never commit the key to source control or ZIP files.

## Step 3 — NBA field-mapping workbench

The NBA mapping workbench reads preserved raw objects from a saved NBA feed snapshot.
The operator must enter the exact JSON paths for team identity, ORtg, DRtg, pace,
FTr and 3PAr. PHV5 applies direct numeric mappings only; it does not guess provider
field names, infer missing metrics, or silently convert percentages/units. League
ORtg is entered separately because it is a model-level center, not a team record.

A mapping is rejected unless exactly one complete record matches each requested team
and every required metric is numeric. The workbench displays field-level provenance
and passes a structurally complete input to the NBA engine for a plumbing check.
The source snapshot's data mode is retained and shown. `TEST_SCRAMBLED` remains test
plumbing only and must not be used as real ratings, performance validation, or picks.
This step does not claim that SportsDataIO currently provides all five fields in the
user's subscription; that must be established from the actual returned payload.


## Step 3 audit corrections (NBA workbench)

- The NBA mapping workbench can now carry its mapped projection through the PHV5 gate, persist an audit run, and produce a separate primary-model disagreement report. It never blends the primary projection.
- Injury snapshots can be selected and normalized player/team/status rows passed to `availability_players`. Player value and star status are explicit operator inputs, not inferred from injury status. Every nonzero value or star designation requires a source/date note for availability verification. Team assignment must be reviewed in the editable table.
- `TEST_SCRAMBLED` is refused inside `evaluate_gate`; settlement rejects it and `load_results()` excludes it from calibration. Manual/import entry includes an explicit data-mode selector so copied scrambled values can be quarantined. Operators must correctly label copied data.
- The two-star UNPRICED condition counts a second star marked DOUBTFUL/QUESTIONABLE when `in_averages` is either `NO` or `UNKNOWN`.
- **Ratings-construction status:** the earlier JSON/manual-entry estimate page has been removed. NBA construction now requires paired, per-game team logs and schedule rows. It refuses missing opponents, unpaired games, inconsistent reciprocal box-score totals, missing prior seasons, and missing current-season 3PA data.

## Step 4 — NBA component ratings construction (spec correction)

`phv5/nba_ratings.py` builds team ratings from one row per team per completed game. Each game must have exactly two reciprocal team rows. Required fields are `season`, `game_id`, `team`, `opponent`, `points`, `fga`, `fta`, `turnovers`, `rebounds`, `opponent_points`, `opponent_fga`, `opponent_fta`, `opponent_turnovers`, and `opponent_rebounds`. The existing NBA engine also requires 3PAr, so `three_pa` is required to be present on every current-season row; it is not inferred from the five core box-score components.

Construction rules:

1. **Possessions:** team possessions = FGA + 0.44 × FTA + turnovers − 0.30 × total rebounds. The same formula is applied to opponent box-score totals. No offensive-rebound field is requested or used.
2. **Opponent adjustment:** initialize each team's ORtg/DRtg from aggregate game-log points and possessions, then perform exactly 25 simultaneous passes over the actual paired schedule. On each pass, each team's game scoring is normalized by the opponent's prior-pass rating: ORtg uses league ORtg ÷ opponent DRtg; DRtg uses league ORtg ÷ opponent ORtg. Every opponent must exist in the same season's game-log schedule. The per-pass team ratings and pass count are retained in the audit.
3. **Season blend:** current-season weight is computed, never operator-selected: `w = GP ÷ (GP + 15)`. The prior for ORtg, DRtg and pace is computed as the arithmetic mean of the team's final opponent-adjusted ratings over the five prior seasons in the supplied historical logs. Exactly five prior seasons are required, and every target team must have logs in all five.
4. **Totals trust:** if either team has played fewer than five current-season games, `TOTALS-UNTRUSTED` is stamped on the engine input and projection. The gate refuses the total while leaving spread/moneyline evaluation to the existing independent gate rules.
5. **Engine integration:** the constructed ORtg/DRtg/pace/FTr/3PAr are passed directly to `calculate("NBA", ...)`, then through `evaluate_gate`, `disagreement_report`, and `save_run`. The saved record contains the construction audit, source filenames/provenance, engine inputs, gate result, and checker comparison. The primary model is comparison-only and is never blended.

The app accepts two JSON files: current-season per-game logs and historical per-game logs covering the previous five seasons. Each file may be a bare list or an object containing a `rows`, `games`, or `logs` list. Every row must be sourced and real; `TEST_SCRAMBLED` data is not eligible. No real historical or current-season game-log dataset was included in the supplied ZIP, so the implementation can be tested with synthetic fixtures but no production team rating can be calculated until the required sourced logs and league ORtg center are imported. The iterative normalization above is explicit in code and audit output; confirm it against the authoritative brief before deployment if that brief defines a different per-pass normalization equation.

The construction returns a full component/formula audit JSON and engine-ready ORtg, DRtg, pace, FTr and 3PAr. It does not alter the independent-checker rule or blend PHV5 with primary-model outputs.

Run the expanded test suite with `python -m unittest discover -s tests -v`.
