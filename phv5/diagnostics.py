def summarize(rows):
    if not rows: return {"settled_games":0}
    n=len(rows)
    return {"settled_games":n,"margin_mae":round(sum(r["margin_error"] for r in rows)/n,3),"total_mae":round(sum(r["total_error"] for r in rows)/n,3)}
