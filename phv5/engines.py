import math
from phv5.availability import calculate_availability

def _valid(d, keys):
    return isinstance(d,dict) and all(k in d and isinstance(d[k],(int,float)) and not isinstance(d[k],bool) and math.isfinite(float(d[k])) for k in keys)

def _unrated(reason): return {"status":"UNRATED","reason":reason}

def _from_margin_total(margin, total):
    # Both scores are always derived from the same pair; never mutate one score sequentially.
    return (total + margin) / 2.0, (total - margin) / 2.0

def calculate(sport, m):
    try:
        sport=sport.upper()
        if sport=="NBA":
            keys=["ortg","drtg","pace","ftr","three_rate"]
            if not _valid(m.get("home"),keys) or not _valid(m.get("away"),keys) or not _valid(m,["league_ortg"]):
                return _unrated("Both teams require ORtg, DRtg, pace, FTr and 3PAr plus league ORtg.")
            h,a=m["home"],m["away"]; pace=(h["pace"]+a["pace"])/2
            he=pace*h["ortg"]*a["drtg"]/m["league_ortg"]/100
            ae=pace*a["ortg"]*h["drtg"]/m["league_ortg"]/100
            margin=he-ae+2+.43*(m.get("home_rest",1)-m.get("away_rest",1))-1.74*bool(m.get("home_b2b"))+2.20*bool(m.get("away_b2b"))
            total=he+ae+.0096*(h["ftr"]*ae+a["ftr"]*he)
            gamma=.97 if (h["three_rate"]+a["three_rate"])/2>=.36 else 1.0
            sigma=total*.055*gamma; band=1.339*sigma
            note="Starter approximation; fitted production coefficients and historical validation remain outstanding."
        elif sport=="CBB":
            keys=["adjo","adjd","adjt","def_rank"]
            if not _valid(m.get("home"),keys) or not _valid(m.get("away"),keys) or not _valid(m,["league_eff"]):
                return _unrated("Both teams require AdjO, AdjD, AdjT, defensive rank and league efficiency center.")
            h,a=m["home"],m["away"]; poss=(h["adjt"]+a["adjt"])/2
            he=poss*(h["adjo"]+a["adjd"]-m["league_eff"])/100
            ae=poss*(a["adjo"]+h["adjd"]-m["league_eff"])/100
            margin=he-ae+m.get("venue_hca",3); total=he+ae
            note="Starter matchup approximation; CBB spread authorization still requires an SRA history feed."
        elif sport=="NFL":
            keys=["off_ppp","def_ppp","plays","epa"]
            if not _valid(m.get("home"),keys) or not _valid(m.get("away"),keys) or not _valid(m,["league_ppp","hfa"]):
                return _unrated("Both teams require offense/defense PPP, expected plays, EPA cross-check, league PPP and fitted HFA.")
            h,a=m["home"],m["away"]; plays=(h["plays"]+a["plays"])/2
            he=plays*h["off_ppp"]*a["def_ppp"]/m["league_ppp"]
            ae=plays*a["off_ppp"]*h["def_ppp"]/m["league_ppp"]
            margin=he-ae+m["hfa"]; total=he+ae
            epa_agrees=(h["epa"]-a["epa"])*(margin)>=0
            note="EPA agreement is a gate cross-check, not a center adjustment."
        elif sport=="CFB":
            keys=["pf","pa"]
            if not _valid(m.get("home"),keys) or not _valid(m.get("away"),keys) or not _valid(m,["league_center"]):
                return _unrated("Both teams require points for/against per game and league scoring center.")
            h,a=m["home"],m["away"]; rawh=(h["pf"]+a["pa"])/2; rawa=(a["pf"]+h["pa"])/2
            he=.65*rawh+.35*m["league_center"]; ae=.65*rawa+.35*m["league_center"]
            margin=he-ae+(0 if m.get("neutral",False) else 2); total=he+ae
            note="CFB starter shrinkage approximation; coefficients require validation."
        elif sport=="NHL":
            keys=["gf","ga"]
            if not _valid(m.get("home"),keys) or not _valid(m.get("away"),keys) or not _valid(m,["league_goals"]):
                return _unrated("Both teams require GF/G, GA/G and league goals per game.")
            h,a=m["home"],m["away"]; hg=h["gf"]*a["ga"]/m["league_goals"]; ag=a["gf"]*h["ga"]/m["league_goals"]
            margin=hg-ag+.20; total=hg+ag
            note="NHL starter GF/GA approximation; goalie-value adjustment is not fitted."
        else:
            return _unrated("Unsupported sport.")
        availability=calculate_availability(m.get("availability_players",[]), m.get("availability_team_cap",8.0))
        if availability.get("unpriced"):
            return {"status":"UNPRICED", "availability":availability,
                    "reason":"UNPRICED star-absence rule: margin and total are both refused; no projection number ships."}
        # Availability changes margin and total together, then both scores are re-split from that pair.
        margin -= availability["home_charge"]
        margin += availability["away_charge"]
        total -= availability["home_charge"] + availability["away_charge"]
        home_score,away_score=_from_margin_total(margin,total)
        if home_score < 0 or away_score < 0:
            return _unrated("Availability adjustment produces a negative team score; review player values and inputs.")
        out={"status":"RATED","home_score":home_score,"away_score":away_score,"home_margin":margin,"total":total,
             "availability":availability,"note":note}
        if sport=="NBA":
            out.update({"total_low":total-band,"total_high":total+band})
            stamps=list(m.get("totals_stamps", []))
            if "TOTALS-UNTRUSTED" in stamps:
                out["stamps"] = sorted(set(stamps))
                out["total_status"] = "TOTALS-UNTRUSTED"
        if sport=="NFL": out["epa_agrees"]=epa_agrees
        if sport=="NHL": out.update({"home_win_probability":_poisson_win(home_score,away_score),"goalie_confirmed":bool(m.get("goalie_confirmed"))})
        return out
    except (TypeError,ValueError,ZeroDivisionError) as e:
        return _unrated(f"Input error: {e}")

def _poisson_win(lh,la):
    def probs(l):
        p=[math.exp(-l)]
        for k in range(1,25): p.append(p[-1]*l/k)
        return p
    ph,pa=probs(lh),probs(la)
    win=sum(ph[i]*pa[j] for i in range(25) for j in range(25) if i>j)
    tie=sum(ph[i]*pa[i] for i in range(25))
    return win+tie/2
