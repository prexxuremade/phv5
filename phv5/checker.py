"""PHV5 is an independent checker; it never modifies or blends primary projections."""
def disagreement_report(phv5_projection, primary_projection):
    if phv5_projection.get("status")!="RATED":
        return {"status":"UNAVAILABLE","reason":phv5_projection.get("reason","PHV5 projection unavailable")}
    required=("home_score","away_score","home_margin","total")
    if not isinstance(primary_projection,dict) or any(not isinstance(primary_projection.get(k),(int,float)) for k in required):
        return {"status":"PRIMARY_INPUT_MISSING","reason":"Provide primary-model home_score, away_score, home_margin and total."}
    p=primary_projection; c=phv5_projection
    return {"status":"DISAGREEMENT_REPORT_ONLY","primary_model":p.get("model_name","Primary model"),
            "phv5_role":"INDEPENDENT CHECKER — NO BLENDING",
            "home_score_delta":round(c["home_score"]-p["home_score"],3),
            "away_score_delta":round(c["away_score"]-p["away_score"],3),
            "margin_delta":round(c["home_margin"]-p["home_margin"],3),
            "total_delta":round(c["total"]-p["total"],3),
            "margin_disagreement":abs(c["home_margin"]-p["home_margin"]),
            "total_disagreement":abs(c["total"]-p["total"]),
            "primary_projection_unchanged":True}
