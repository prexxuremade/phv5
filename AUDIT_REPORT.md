# PHV5 NBA ratings construction — corrected build audit

## Scope

This ZIP is based on the user-supplied `PHV5_Step3_AuditFix2_NBA_Gated_Checker.zip`. It does not connect to, create, or modify the primary model repository. No deployment or live provider request was performed.

## Corrections implemented

1. Possessions now use `FGA + 0.44*FTA + turnovers - 0.30*total rebounds` for team and opponent, from per-game logs. No offensive-rebound field is requested.
2. Opponent adjustment runs exactly 25 simultaneous passes from paired game logs and reciprocal schedule rows. Each pass uses the opponent's previous-pass adjusted rating; all 25 pass summaries are retained.
3. Current-season blend weight is computed as `GP/(GP+15)`. Prior ORtg/DRtg/pace is computed from the arithmetic mean of each team's final adjusted ratings across five prior seasons of supplied logs. No operator blend slider or hand-entered prior rating remains.
4. `TOTALS-UNTRUSTED` is attached when either team has fewer than five current-season games. The gate refuses the total; this stamp alone does not veto spread/moneyline evaluation.
5. Constructed ratings feed the NBA engine, then the normal PHV5 gate, primary-model disagreement checker, and persistent `save_run` path. The primary model remains comparison-only.

## Validation

- `python -m unittest discover -s tests -v` — **28 tests passed**.
- `python -m py_compile app.py phv5/*.py` — passed.
- ZIP integrity — passed.

## Data and provenance limitations

The supplied ZIP contains no real current-season NBA per-game logs, no five-season historical log archive, and no sourced league ORtg center. Therefore no production team ratings have been generated or certified. The test fixtures are synthetic and validate code behavior only. The application requires imported source files and source/retrieval metadata before construction.

The iterative adjustment implementation is documented precisely in `phv5/nba_ratings.py`: each pass normalizes a team's per-game points by the opponent's prior-pass adjusted defense (and vice versa for defense), then aggregates over possessions. If the authoritative brief specifies a different normalization within each of the 25 passes, that exact equation must supersede this implementation before deployment.

## Preserved behavior

Existing availability logic, TEST_SCRAMBLED quarantine, UNPRICED behavior, five-sport adapters, storage schema, checker separation, and prior tests remain in place. No external repository or deployment target was touched.
