import math

def evaluate_gate(sport, projection, v):
    """Market-specific fail-closed gate. Totals are shadowed, not used to veto side plays."""
    data_mode = str(projection.get("data_mode", v.get("data_mode", "REAL_OR_MANUAL"))).upper()
    if data_mode == "TEST_SCRAMBLED":
        return {"decision":"BLOCKED — TEST DATA", "spread":"REFUSED", "moneyline":"REFUSED", "total":"REFUSED",
                "margin_gap":None,"reasons":["TEST_SCRAMBLED data is quarantined: no eligible flag or production number may ship."],
                "play_reasons":["TEST_SCRAMBLED cannot pass the gate."],"total_reasons":[],"data_mode":data_mode}
    availability = projection.get("availability") or {}
    if (projection.get("status") == "UNPRICED" or availability.get("unpriced")
            or any(x.get("stamp") == "UNPRICED" for x in availability.get("stamps", []))):
        teams = ", ".join(availability.get("unpriced_teams", [])) or "one or both teams"
        return {"decision":"UNPRICED — NO NUMBER", "spread":"REFUSED", "moneyline":"REFUSED", "total":"REFUSED",
                "margin_gap":None,"reasons":[f"UNPRICED star-absence rule triggered for {teams}; margin and total are both refused."],
                "play_reasons":["UNPRICED stamp cannot ship."],"total_reasons":[]}
    if projection.get("status")!="RATED":
        return {"decision":"UNRATED","spread":"BLOCKED","moneyline":"BLOCKED","total":"SHADOW ONLY",
                "margin_gap":None,"reasons":[projection.get("reason","Projection unavailable")],"play_reasons":[]}
    reasons=[]
    total_reasons=[]
    if "TOTALS-UNTRUSTED" in projection.get("stamps", []):
        total_reasons.append("TOTALS-UNTRUSTED: at least one team has played fewer than 5 games; total is refused.")
    availability=projection.get("availability") or {}
    if availability.get("source")!="structured_player_inputs" or not isinstance(availability.get("charges"),list):
        reasons.append("Structured player availability calculation is missing.")
    if availability.get("home_charge",0)>8.0+1e-9 or availability.get("away_charge",0)>8.0+1e-9:
        reasons.append("Availability charge exceeds the 8.0 team cap.")
    if not v.get("availability_verified") or not str(v.get("availability_stamp","")).strip():
        reasons.append("Dated availability source verification is missing.")
    if not v.get("clean_designations"):
        reasons.append("Current designation sheet is not attested clean.")
    if v.get("designation_flip"):
        reasons.append("Designation changed after line capture; refresh and re-verify.")
    if abs(float(v.get("spread_move",0)))>=1:
        reasons.append("Late spread movement reached the 1-point demotion threshold.")
    if abs(float(v.get("total_move",0)))>=2:
        total_reasons.append("Late total movement reached the 2-point demotion threshold; total remains shadow-only.")
    if v.get("late_board"):
        reasons.append("Board was produced after the night-before cutoff.")
    if sport in ("NBA","NFL"):
        if int(v.get("sra_count",0))<7: reasons.append("SRA is below 7/10 at the actual line.")
        if not v.get("sra_two_sided"): reasons.append("Two-sided SRA attestation is missing.")
    elif sport=="NHL" and not projection.get("goalie_confirmed"):
        reasons.append("NHL starting goalies are not confirmed.")
    if sport=="NFL" and not projection.get("epa_agrees",False):
        reasons.append("NFL EPA/play cross-check does not agree with projected margin.")
    if not v.get("perfect_crosscheck"):
        reasons.append("Independent cross-check agreement is missing.")
    market_spread=v.get("market_spread")
    margin_gap=None
    if isinstance(market_spread,(int,float)) and math.isfinite(float(market_spread)):
        margin_gap=abs(float(projection["home_margin"])+float(market_spread))
        if margin_gap < 4.0:
            reasons.append(f"Margin gap {margin_gap:.2f} is below the required 4.0 points.")
    else:
        reasons.append("Market spread is missing; margin gap cannot be evaluated.")
    side_ok=not reasons
    play_reasons=list(reasons)
    return {"decision":"ELIGIBLE FOR HUMAN REVIEW" if side_ok else "HOLD / NO SIDE FLAG",
            "spread":"ELIGIBLE FOR HUMAN REVIEW" if side_ok else "BLOCKED",
            "moneyline":"ELIGIBLE FOR HUMAN REVIEW" if side_ok else "BLOCKED",
            "total":"REFUSED — TOTALS-UNTRUSTED" if "TOTALS-UNTRUSTED" in projection.get("stamps", []) else "SHADOW ONLY — NOT A PLAY",
            "margin_gap":margin_gap,"margin_gap_bar":4.0,"reasons":reasons,"play_reasons":play_reasons,
            "total_reasons":total_reasons,
            "totals_note":"Totals are shadow-only; TOTALS-UNTRUSTED refuses the total when either team has fewer than five games and does not by itself veto a qualifying spread or moneyline play."}
