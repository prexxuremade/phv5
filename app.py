import json, os
from datetime import datetime, timezone, date
import pandas as pd
import streamlit as st
from phv5.engines import calculate
from phv5.gates import evaluate_gate
from phv5.checker import disagreement_report
from phv5.sportsdataio import SportsDataIOClient, SPORTS, DEFAULT_PATHS, SportsDataIOError
from phv5.adapters import build_adapter_registry, FEED_CATALOG
from phv5.storage import init_db, save_run, load_runs, load_run_detail, save_result, load_results, save_feed_snapshot, load_feed_snapshots, load_feed_snapshot
from phv5.diagnostics import summarize
from phv5.availability import calculate_availability

st.set_page_config(page_title="PHV5 | Independent Checker", page_icon="🏟️", layout="wide")
init_db()
secrets_key=""
try: secrets_key=st.secrets.get("SPORTSDATAIO_API_KEY", "")
except Exception: pass
api_key=secrets_key or os.getenv("SPORTSDATAIO_API_KEY", "")
try: password=st.secrets.get("PHV5_PASSWORD", "")
except Exception: password=os.getenv("PHV5_PASSWORD", "")
if password and not st.session_state.get("authenticated"):
    st.title("PHV5")
    entered=st.text_input("Access password",type="password")
    if st.button("Unlock"):
        if entered==password: st.session_state.authenticated=True; st.rerun()
        st.error("Incorrect password")
    st.stop()

st.title("PHV5 — Independent Checker")
st.caption("Five-sport pricing checker • SportsDataIO v3 • independent disagreement reporting")
st.warning("SportsDataIO FREE SCRAMBLED trial data is TEST DATA ONLY. It may be used to test connectivity, parsing and workflow, never to represent real games, real player status, live market truth or production picks.")
with st.sidebar:
    st.header("Workspace")
    page=st.radio("Navigate",["Live data engine","NBA ratings construction","NBA mapping workbench","Projection & checker","Audit ledger","Results & calibration","Model rules"])
    st.divider()
    st.caption("Provider: SportsDataIO · api.sportsdata.io")
    st.caption("Mode: TEST_SCRAMBLED when using the free trial")

if page=="Live data engine":
    st.subheader("SportsDataIO connection & five-sport adapters")
    st.write("Authentication uses the `Ocp-Apim-Subscription-Key` HTTP header. API keys are never displayed or written into feed snapshots.")
    if api_key: st.success("API key configured in app secrets/environment. Key value is never displayed.")
    else: st.error("No API key configured. Add SPORTSDATAIO_API_KEY to Streamlit Secrets or environment variables.")
    sport=st.selectbox("Sport",SPORTS,key="feed_sport")
    feed=st.selectbox("Feed type",["schedule","teams","players","player_stats","team_stats","injuries"],
                      format_func=lambda x: {"schedule":"Schedule / games","teams":"Team profiles","players":"Player profiles / roster","player_stats":"Player statistics","team_stats":"Team statistics","injuries":"Injuries / availability"}[x])
    feed_date=st.date_input("Feed date",value=date.today())
    catalog_path=FEED_CATALOG[sport].get(feed,"")
    endpoint=st.text_input("Endpoint path (relative to /v3/{sport}/)",value=catalog_path,
        help="Schedule defaults are from SportsDataIO documentation. Other feed paths are left configurable so PHV5 does not guess endpoints outside your subscription.")
    c1,c2=st.columns(2)
    with c1: season=st.text_input("Season (only if endpoint needs {season})",value="")
    with c2: week=st.number_input("Week (only if endpoint needs {week})",min_value=0,max_value=30,value=1)
    test_path=st.text_input("Connection-test path (relative to /v3/{sport}/)",value="scores/json/CurrentSeason")
    client=SportsDataIOClient(api_key)
    adapters=build_adapter_registry(client)
    a,b=st.columns(2)
    if a.button("Test API authentication",type="primary",disabled=not bool(api_key)):
        try:
            result=client.test_connection(sport,test_path)
            sid=save_feed_snapshot(result)
            st.session_state.last_feed={"id":sid,"sport":sport,"feed":"connection test","endpoint":result.endpoint,"mode":result.data_mode,"records":result.records,"status":result.status_code,"elapsed":result.elapsed_ms}
            st.success(f"HTTP {result.status_code} · {result.elapsed_ms} ms · {result.data_mode} · snapshot #{sid}")
        except SportsDataIOError as e: st.error(str(e))
    if b.button("Fetch and normalize selected feed",disabled=not bool(api_key)):
        try:
            adapted=adapters[sport].fetch(feed,date=feed_date.isoformat(),season=season or None,week=int(week),path_override=endpoint or None)
            sid=save_feed_snapshot(adapted["feed_result"], adapted=adapted)
            st.session_state.last_feed={"id":sid,"sport":sport,"feed":feed,"endpoint":adapted["endpoint"],"mode":adapted["data_mode"],"records":adapted["records"],"raw":adapted["raw_payload"],"status":adapted["status_code"],"elapsed":adapted["elapsed_ms"]}
            st.success(f"Normalized {adapted['record_count']} {feed} record(s) · {adapted['data_mode']} · snapshot #{sid}")
        except (SportsDataIOError,ValueError) as e: st.error(str(e))
    if "last_feed" in st.session_state:
        f=st.session_state.last_feed
        st.markdown(f"**Last response:** {f['sport']} · {f.get('feed','')} · HTTP {f['status']} · {f['mode']} · snapshot #{f['id']}")
        st.code(f["endpoint"])
        if "raw" in f:
            st.caption("Canonical fields are additive. The complete provider record is retained under `raw`; unknown fields are not discarded.")
            st.json(f["records"][:50])
            with st.expander("View raw provider payload"):
                st.json(f["raw"])
        else:
            st.json(f["records"] if isinstance(f["records"],(dict,list)) else {"response":f["records"]})
    st.markdown("#### Adapter coverage")
    st.dataframe(pd.DataFrame([{"sport":s,"feed":k,"default_endpoint":"configured" if v else "enter documented path"} for s,feeds in FEED_CATALOG.items() for k,v in feeds.items()]),use_container_width=True,hide_index=True)
    st.markdown("#### Saved feed snapshots")
    snaps=load_feed_snapshots()
    if snaps:
        st.dataframe(pd.DataFrame(snaps),use_container_width=True,hide_index=True)
        snapshot_id=st.number_input("Inspect saved snapshot ID",min_value=1,step=1,value=int(snaps[0]["id"]))
        if st.button("Load stored canonical records"):
            saved=load_feed_snapshot(int(snapshot_id))
            if saved:
                st.caption(f"Stored {saved.get('record_count') or 0} canonical record(s) · {saved.get('data_mode')}")
                st.json(saved.get("canonical_json", []))
            else: st.error("Snapshot ID not found.")
    else: st.info("No API responses stored yet.")
    st.caption("All free-trial feed responses are tagged TEST_SCRAMBLED. Normalization is structural only; it does not convert scrambled trial statistics into valid PHV5 ratings.")

elif page=="NBA ratings construction":
    from phv5 import nba_ratings as ratings_layer
    st.subheader("NBA · ratings constructed from per-game logs (primary-model construction)")
    st.markdown("Possessions use **FGA + 0.44 × FTA + turnovers − 0.30 × total rebounds**. Opponent adjustment runs **25 iterative passes** over the paired game logs. Current-season weight is computed as GP ÷ (GP + 15); the prior is the average of each team's final adjusted ratings across the supplied prior seasons, computed by running the same construction on those seasons' logs. **The league ORtg center is computed by the construction** (mean of the prior seasons' league ORtgs — the primary model's projection center); there is no hand-typed center and no hand-entered prior. Missing prior-season logs fail closed: no rating ships.")
    st.warning("Ratings are constructed only from sourced, completed per-game logs for the current season and the previous five seasons. TEST_SCRAMBLED logs are quarantined and refused here, exactly as everywhere else in PHV5.")
    current_file=st.file_uploader("Current-season per-game logs (JSON)",type=["json"],key="nba_current_logs")
    history_file=st.file_uploader("Previous five seasons' per-game logs (JSON)",type=["json"],key="nba_history_logs")
    c2,c3=st.columns(2)
    with c2: home_name=st.text_input("Home team exact name",key="nba_ratings_home")
    with c3: away_name=st.text_input("Away team exact name",key="nba_ratings_away")
    c5,c6=st.columns(2)
    with c5: home_rest=st.number_input("Home rest days",min_value=0.0,value=1.0,step=1.0,key="nba_iter_home_rest")
    with c6: away_rest=st.number_input("Away rest days",min_value=0.0,value=1.0,step=1.0,key="nba_iter_away_rest")
    home_b2b=st.checkbox("Home back-to-back",key="nba_iter_home_b2b")
    away_b2b=st.checkbox("Away back-to-back",key="nba_iter_away_b2b")
    source_note=st.text_input("Source / retrieval timestamp for both log files",key="nba_logs_source")
    def _read_log_upload(upload):
        if upload is None: return None
        obj=json.loads(upload.getvalue().decode("utf-8"))
        if isinstance(obj,dict) and not any(k in obj for k in ("team","rows","games","logs","seasons")):
            return obj
        if isinstance(obj,dict): obj=obj.get("rows",obj.get("games",obj.get("logs")))
        if isinstance(obj,dict): return obj  # {season_label: rows} mapping for prior seasons
        if not isinstance(obj,list): raise ValueError("Each JSON file must contain a list of per-team game rows, an object with rows/games/logs, or a {season: rows} object")
        return obj
    def _reject_scrambled(rows, label):
        def _walk(items):
            for item in items:
                if isinstance(item,dict):
                    mode=str(item.get("data_mode", item.get("source_mode",""))).upper()
                    if mode=="TEST_SCRAMBLED":
                        raise ValueError(f"{label}: TEST_SCRAMBLED game logs are quarantined and cannot be used for ratings")
                    for value in item.values():
                        if isinstance(value,list): _walk(value)
                elif isinstance(item,list): _walk(item)
        if isinstance(rows,dict):
            for value in rows.values():
                if isinstance(value,list): _walk(value)
        elif isinstance(rows,list): _walk(rows)
    if st.button("Construct ratings and prepare PHV5 run",type="primary",key="build_and_run_nba_ratings",disabled=not (current_file and history_file and home_name and away_name and source_note)):
        try:
            current_rows=_read_log_upload(current_file); historical_rows=_read_log_upload(history_file)
            _reject_scrambled(current_rows,"Current-season file"); _reject_scrambled(historical_rows,"Historical file")
            ratings=ratings_layer.build_ratings(current_rows,historical_rows)
            if ratings.get("status")!="RATED":
                raise ValueError(ratings.get("reason") or "Ratings construction is UNRATED.")
            built=ratings_layer.build_matchup_input(ratings,home_name,away_name,home_rest=home_rest,away_rest=away_rest,
                home_b2b=home_b2b,away_b2b=away_b2b)
            if built.get("status")!="MAPPED":
                raise ValueError(built.get("reason") or "Matchup could not be built from the constructed ratings.")
            st.session_state.nba_ratings_run={"ratings":ratings,"built":built,"home":home_name,"away":away_name,
                "home_rest":float(home_rest),"away_rest":float(away_rest),"home_b2b":bool(home_b2b),"away_b2b":bool(away_b2b),
                "source_note":source_note}
        except (ValueError,TypeError,json.JSONDecodeError,UnicodeDecodeError) as exc:
            st.error(f"Ratings construction refused: {exc}")
    if "nba_ratings_run" in st.session_state:
        run=st.session_state.nba_ratings_run
        ratings=run["ratings"]; built=run["built"]
        run_home=run["home"]; run_away=run["away"]
        st.markdown("#### Construction audit")
        st.json({"ratings_status":ratings["status"],"league_ortg":ratings["league_ortg"],
                 "league_ortg_source":"mean of prior seasons' league ORtgs (primary model_v2 projection center)",
                 "current_league_ortg":ratings.get("current_league_ortg"),"prior_seasons_used":ratings.get("prior_seasons_used"),
                 "unrated_teams":ratings.get("unrated_teams"),"matchup":built["audit"],"totals_untrusted":built["totals_untrusted"]})
        st.markdown("#### Injury feed → availability engine")
        injury_snaps=[x for x in load_feed_snapshots() if x.get("sport")=="NBA" and x.get("feed")=="injuries" and x.get("record_count",0)>0]
        injury_rows=[]; injury_snapshot=None; injury_label="None"
        if injury_snaps:
            injury_opts={f"#{x['id']} · {x['data_mode']} · {x['record_count']} records":x['id'] for x in injury_snaps}
            injury_label=st.selectbox("NBA injury snapshot",["None"]+list(injury_opts),key="nba_rc_injury_snapshot")
            if injury_label!="None":
                injury_snapshot=load_feed_snapshot(injury_opts[injury_label])
                for item in injury_snapshot.get("canonical_json",[]):
                    c=item.get("canonical",{})
                    team=str(c.get("team") or c.get("team_id") or "")
                    status=str(c.get("injury_status") or c.get("status") or "").upper()
                    player=str(c.get("player") or c.get("player_id") or "")
                    if player and status in ("OUT","DOUBTFUL","QUESTIONABLE","PROBABLE","AVAILABLE","ACTIVE","IN"):
                        side="home" if team.casefold()==run_home.casefold() else "away" if team.casefold()==run_away.casefold() else "unassigned"
                        injury_rows.append({"team":side,"player":player,"status":status,"value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":injury_snapshot["id"]})
        else:
            st.caption("No NBA injury snapshot saved yet — fetch the injuries feed in Live data engine, or enter availability rows manually below.")
        st.caption("Player value and star designation are not inferred from injury status. Add a source/date for every nonzero player value or star designation; otherwise the availability gate remains unverified. UNKNOWN in-averages receives the 0.5 factor and counts toward the two-star UNPRICED rule.")
        base_rows=injury_rows or [{"team":"home","player":"","status":"AVAILABLE","value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":"manual"},{"team":"away","player":"","status":"AVAILABLE","value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":"manual"}]
        injury_df=pd.DataFrame(base_rows)
        availability_edited=st.data_editor(injury_df,num_rows="dynamic",use_container_width=True,key="nba_rc_availability",
            column_config={"team":st.column_config.SelectboxColumn(options=["home","away","unassigned"]),"status":st.column_config.SelectboxColumn(options=["OUT","DOUBTFUL","QUESTIONABLE","PROBABLE","AVAILABLE","ACTIVE","IN"]),"value":st.column_config.NumberColumn(min_value=0.0,max_value=20.0,step=.1),"star":st.column_config.CheckboxColumn(),"in_averages":st.column_config.SelectboxColumn(options=["YES","NO","UNKNOWN"]),"value_source":st.column_config.TextColumn(help="Source/date for player value and star designation")})
        players=[r for r in availability_edited.to_dict("records") if str(r.get("player","")).strip()]
        players=[{k:r[k] for k in ("team","player","status","value","star","in_averages")} for r in players if r.get("team") in ("home","away")]
        valuation_sources_ok=all((float(r.get("value",0) or 0)==0 and not bool(r.get("star"))) or bool(str(r.get("value_source","")).strip()) for r in availability_edited.to_dict("records") if str(r.get("player","")).strip())
        built_full=ratings_layer.build_matchup_input(ratings,run_home,run_away,home_rest=run["home_rest"],away_rest=run["away_rest"],
            home_b2b=run["home_b2b"],away_b2b=run["away_b2b"],availability_players=players)
        engine_input=dict(built_full["engine_input"])
        if built_full["totals_untrusted"]: engine_input["totals_stamps"]=["TOTALS-UNTRUSTED"]
        projection=calculate("NBA",engine_input)
        projection["data_mode"]="MANUAL_OR_IMPORTED"
        st.markdown("#### Constructed ratings → PHV5 engine (availability attached)")
        st.json({"engine_input":engine_input,"projection":projection})
        st.download_button("Download complete construction + engine audit",data=json.dumps({"built":built,"engine_input":engine_input,"projection":projection},indent=2,default=str),file_name="PHV5_NBA_Ratings_Construction_Audit.json",mime="application/json")
        st.markdown("#### Gate and checker comparison")
        v1,v2,v3=st.columns(3)
        with v1:
            avail_ok=st.checkbox("Dated availability source verified",key="nba_ratings_avail_ok")
            avail_source=st.text_input("Availability source / timestamp",key="nba_ratings_avail_source")
            clean=st.checkbox("Designations checked clean",key="nba_ratings_clean")
        with v2:
            sra=st.number_input("SRA hits / 10",min_value=0,max_value=10,value=0,key="nba_ratings_sra")
            sra_two=st.checkbox("Two-sided SRA",key="nba_ratings_sra_two")
            cross=st.checkbox("Independent cross-check agrees",key="nba_ratings_cross")
        with v3:
            market=st.number_input("Market home spread",value=0.0,step=.5,key="nba_ratings_market")
            move=st.number_input("Spread move",value=0.0,step=.5,key="nba_ratings_move")
            late=st.checkbox("Late board",key="nba_ratings_late")
        compare=st.checkbox("Compare against primary projection (comparison only)",key="nba_ratings_compare")
        primary=None
        if compare:
            q1,q2,q3=st.columns(3)
            with q1: pname=st.text_input("Primary model name",value="Primary",key="nba_ratings_pname")
            with q2: phm=st.number_input("Primary home margin",value=0.0,key="nba_ratings_phm"); ptot=st.number_input("Primary total",value=0.0,key="nba_ratings_ptot")
            with q3: phs=st.number_input("Primary home score",value=0.0,key="nba_ratings_phs"); pas=st.number_input("Primary away score",value=0.0,key="nba_ratings_pas")
            primary={"model_name":pname,"home_margin":phm,"total":ptot,"home_score":phs,"away_score":pas}
        verification={"data_mode":"MANUAL_OR_IMPORTED","availability_verified":bool(avail_ok and valuation_sources_ok),"availability_stamp":avail_source,
            "clean_designations":clean,"sra_count":sra,"sra_two_sided":sra_two,"perfect_crosscheck":cross,
            "market_spread":market,"spread_move":move,"late_board":late,"designation_flip":False,"total_move":0,
            "availability_source_snapshot":injury_snapshot.get("id") if injury_snapshot else None}
        gate=evaluate_gate("NBA",projection,verification)
        checker=disagreement_report(projection,primary)
        st.write("**Gate decision**"); st.json(gate)
        st.write("**Independent checker comparison — no blending**"); st.json(checker)
        if st.button("Save constructed ratings through gated checker path",type="primary",key="save_nba_ratings_integrated"):
            audit={"nba_ratings_construction":built["audit"],"ratings_summary":{"league_ortg":ratings["league_ortg"],"current_league_ortg":ratings.get("current_league_ortg"),"prior_seasons_used":ratings.get("prior_seasons_used"),"totals_untrusted":built_full["totals_untrusted"]},"model_inputs":engine_input,"verification_inputs":verification,
                   "source_mode":"IMPORTED_GAME_LOGS","source_note":run["source_note"]}
            rec={"created_at":datetime.now(timezone.utc).isoformat(),"sport":"NBA","home":run_home,"away":run_away,
                 "game_date":str(date.today()),"market_spread":market,"projection":projection,"gate":gate,"audit":audit,
                 "primary_projection":primary,"checker_report":checker,"source_mode":"IMPORTED_GAME_LOGS","data_mode":"MANUAL_OR_IMPORTED"}
            save_run(rec); st.success(f"Saved integrated PHV5 checker run #{rec['id']} · {gate['decision']}")
    st.caption("Required row schema (primary nba_team_game_logs shape): team, game_id_espn (or gid/game_id), team_points (or points/pts), fga, fta, fg3a, turnovers, rebounds — one row per team per game, both teams present per game. Prior-season rows additionally carry a season key (or supply the file as a list of per-season lists, or a {season: rows} object). fg3a is required because the PHV5 NBA engine consumes 3PAr.")


elif page=="NBA mapping workbench":
    from phv5.nba_mapping import build_nba_engine_input, NBA_ENGINE_FIELDS
    st.subheader("Step 3 · NBA provider-to-engine mapping")
    st.warning("SportsDataIO free-trial snapshots are TEST_SCRAMBLED. This workbench validates field mapping and software plumbing only; its projections are not real performance evidence or betting outputs.")
    nba_snaps=[x for x in load_feed_snapshots() if x.get("sport")=="NBA" and x.get("record_count",0)>0]
    if not nba_snaps:
        st.info("Fetch an NBA team-stats feed in Live data engine first, then return here to map its raw fields.")
    else:
        options={f"#{x['id']} · {x.get('feed') or 'feed'} · {x['data_mode']} · {x['record_count']} records":x['id'] for x in nba_snaps}
        selected_label=st.selectbox("NBA source snapshot",list(options))
        snapshot=load_feed_snapshot(options[selected_label])
        source_records=snapshot.get("canonical_json",[])
        st.caption(f"Snapshot #{snapshot['id']} · {snapshot.get('data_mode')} · {len(source_records)} normalized records. Mapping reads each record's preserved raw provider object.")
        with st.expander("Inspect raw field structure"):
            st.json(source_records[:3])
        st.markdown("#### Explicit field paths")
        st.caption("Enter exact dot-separated paths as they appear in the raw JSON. No automatic provider aliases, unit conversions, or statistical assumptions are applied.")
        team_path=st.text_input("Team identity path",value="")
        path_cols=st.columns(5)
        field_paths={}
        for col,field,label in zip(path_cols,NBA_ENGINE_FIELDS,["Offensive rating (ORtg)","Defensive rating (DRtg)","Pace","Free-throw rate (FTr)","3-point attempt rate (3PAr)"]):
            with col: field_paths[field]=st.text_input(label,key=f"nba_map_{field}",value="")
        c1,c2=st.columns(2)
        with c1: map_home=st.text_input("Home team name / key",value="")
        with c2: map_away=st.text_input("Away team name / key",value="")
        league_ortg=st.number_input("League ORtg center (must be independently sourced)",min_value=0.0,value=0.0,step=.1)
        with st.expander("Optional schedule context"):
            r1,r2=st.columns(2)
            with r1: home_rest=st.number_input("Home rest days",min_value=0.0,value=1.0,step=1.0); home_b2b=st.checkbox("Home back-to-back")
            with r2: away_rest=st.number_input("Away rest days",min_value=0.0,value=1.0,step=1.0); away_b2b=st.checkbox("Away back-to-back")
        if st.button("Validate NBA mapping",type="primary"):
            mapped=build_nba_engine_input(source_records,home_team=map_home,away_team=map_away,team_path=team_path,
                field_paths=field_paths,league_ortg=league_ortg,home_rest=home_rest,away_rest=away_rest,
                home_b2b=home_b2b,away_b2b=away_b2b)
            st.session_state.nba_mapping_result=mapped
        if "nba_mapping_result" in st.session_state:
            mapped=st.session_state.nba_mapping_result
            if mapped["status"]=="MAPPED":
                st.success("All required NBA fields mapped. Engine input is structurally complete.")
                st.json({"engine_input":mapped["engine_input"],"provenance":mapped["provenance"],"data_mode":mapped["data_mode"]})
                st.markdown("#### Injury feed → availability engine")
                injury_snaps=[x for x in load_feed_snapshots() if x.get("sport")=="NBA" and x.get("feed")=="injuries" and x.get("record_count",0)>0]
                injury_rows=[]
                if injury_snaps:
                    injury_opts={f"#{x['id']} · {x['data_mode']} · {x['record_count']} records":x['id'] for x in injury_snaps}
                    injury_label=st.selectbox("NBA injury snapshot",["None"]+list(injury_opts),key="nba_injury_snapshot")
                    if injury_label!="None":
                        injury_snapshot=load_feed_snapshot(injury_opts[injury_label])
                        for item in injury_snapshot.get("canonical_json",[]):
                            c=item.get("canonical",{})
                            team=str(c.get("team") or c.get("team_id") or "")
                            status=str(c.get("injury_status") or c.get("status") or "").upper()
                            player=str(c.get("player") or c.get("player_id") or "")
                            if player and status in ("OUT","DOUBTFUL","QUESTIONABLE","PROBABLE","AVAILABLE","ACTIVE","IN"):
                                side="home" if team.casefold()==map_home.casefold() else "away" if team.casefold()==map_away.casefold() else "unassigned"
                                injury_rows.append({"team":side,"player":player,"status":status,"value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":injury_snapshot["id"]})
                st.caption("Player value and star designation are not inferred from injury status. Add a source/date for every nonzero player value or star designation; otherwise the availability gate remains unverified. UNKNOWN in-averages receives the 0.5 factor and counts toward the two-star UNPRICED rule.")
                base_rows=injury_rows or [{"team":"home","player":"","status":"AVAILABLE","value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":"manual"},{"team":"away","player":"","status":"AVAILABLE","value":0.0,"star":False,"in_averages":"UNKNOWN","value_source":"","source_snapshot":"manual"}]
                injury_df=pd.DataFrame(base_rows)
                availability_edited=st.data_editor(injury_df,num_rows="dynamic",use_container_width=True,key="nba_mapped_availability",
                    column_config={"team":st.column_config.SelectboxColumn(options=["home","away","unassigned"]),"status":st.column_config.SelectboxColumn(options=["OUT","DOUBTFUL","QUESTIONABLE","PROBABLE","AVAILABLE","ACTIVE","IN"]),"value":st.column_config.NumberColumn(min_value=0.0,max_value=20.0,step=.1),"star":st.column_config.CheckboxColumn(),"in_averages":st.column_config.SelectboxColumn(options=["YES","NO","UNKNOWN"]),"value_source":st.column_config.TextColumn(help="Source/date for player value and star designation")})
                players=[r for r in availability_edited.to_dict("records") if str(r.get("player","")).strip()]
                players=[{k:r[k] for k in ("team","player","status","value","star","in_averages")} for r in players if r.get("team") in ("home","away")]
                valuation_sources_ok=all((float(r.get("value",0) or 0)==0 and not bool(r.get("star"))) or bool(str(r.get("value_source","")).strip()) for r in availability_edited.to_dict("records") if str(r.get("player","")).strip())
                engine_input=dict(mapped["engine_input"]); engine_input["availability_players"]=players
                projection=calculate("NBA",engine_input); projection["data_mode"]=mapped["data_mode"]
                st.markdown("#### Gated NBA projection and checker run")
                v1,v2,v3=st.columns(3)
                with v1:
                    avail_ok=st.checkbox("Dated injury/value source verified",key="nba_avail_ok")
                    avail_source=st.text_input("Injury and player-value source / timestamp",key="nba_avail_source")
                    clean=st.checkbox("Designations checked clean",key="nba_clean")
                with v2:
                    sra=st.number_input("SRA hits / 10",min_value=0,max_value=10,value=0,key="nba_sra")
                    sra_two=st.checkbox("Two-sided SRA",key="nba_sra_two")
                    cross=st.checkbox("Independent cross-check agrees",key="nba_cross")
                with v3:
                    market=st.number_input("Market home spread",value=0.0,step=.5,key="nba_market")
                    move=st.number_input("Spread move",value=0.0,step=.5,key="nba_move")
                    late=st.checkbox("Late board",key="nba_late")
                st.markdown("#### Primary model — comparison only")
                compare=st.checkbox("Compare against primary projection",key="nba_compare")
                primary=None
                if compare:
                    q1,q2,q3=st.columns(3)
                    with q1: pname=st.text_input("Primary model name",value="Primary",key="nba_pname")
                    with q2: phm=st.number_input("Primary home margin",value=0.0,key="nba_phm"); ptot=st.number_input("Primary total",value=0.0,key="nba_ptot")
                    with q3: phs=st.number_input("Primary home score",value=0.0,key="nba_phs"); pas=st.number_input("Primary away score",value=0.0,key="nba_pas")
                    primary={"model_name":pname,"home_margin":phm,"total":ptot,"home_score":phs,"away_score":pas}
                verification={"data_mode":mapped["data_mode"],"availability_verified":bool(avail_ok and valuation_sources_ok),"availability_stamp":avail_source,"clean_designations":clean,"sra_count":sra,"sra_two_sided":sra_two,"perfect_crosscheck":cross,"market_spread":market,"spread_move":move,"late_board":late,"designation_flip":False,"total_move":0,"availability_source_snapshot":injury_snapshot.get("id") if injury_snaps and injury_label!="None" else None}
                gate=evaluate_gate("NBA",projection,verification)
                checker=disagreement_report(projection,primary)
                st.write("**Projection**"); st.json(projection)
                st.write("**Gate**"); st.json(gate)
                st.write("**Independent primary-model comparison (no blending)**"); st.json(checker)
                if st.button("Save gated NBA checker run",type="primary",key="save_nba_mapped_run"):
                    audit={"model_inputs":engine_input,"verification_inputs":verification,"mapping_provenance":mapped.get("provenance"),"source_snapshot_id":snapshot.get("id"),"source_mode":"SPORTSDATAIO"}
                    rec={"created_at":datetime.now(timezone.utc).isoformat(),"sport":"NBA","home":map_home,"away":map_away,"game_date":str(date.today()),"market_spread":market,"projection":projection,"gate":gate,"audit":audit,"primary_projection":primary,"checker_report":checker,"source_mode":"SPORTSDATAIO","data_mode":mapped["data_mode"]}
                    save_run(rec); st.success(f"Saved PHV5 checker run #{rec['id']} · {gate['decision']}")
                st.caption("TEST_SCRAMBLED is now blocked inside the gate and results ledger, even if values are copied into manual inputs. This run is retained for plumbing audit only.")
            else:
                st.error("Mapping incomplete — no engine input generated.")
                st.write(mapped["issues"])
                st.dataframe(pd.DataFrame(mapped["mapped_records"]),use_container_width=True,hide_index=True)

elif page=="Projection & checker":
    st.subheader("Price a slate independently")
    st.info("PHV5 is the checker. Enter/import the primary model's own prices separately; PHV5 never blends or averages them.")
    c1,c2,c3=st.columns(3)
    with c1:
        sport=st.selectbox("Sport",SPORTS)
        home=st.text_input("Home team","Home")
        away=st.text_input("Away team","Away")
        game_date=st.date_input("Game date",key="projection_date")
    with c2:
        market_spread=st.number_input("Market home spread (e.g. -3.5)",value=0.0,step=.5)
        market_total=st.number_input("Market total",value=0.0,step=.5)
        opener_spread=st.number_input("Opening spread",value=0.0,step=.5)
        opener_total=st.number_input("Opening total",value=0.0,step=.5)
    with c3:
        freeze_spread=st.number_input("Freeze spread",value=0.0,step=.5)
        freeze_total=st.number_input("Freeze total",value=0.0,step=.5)
        price_spread=st.text_input("Price taken — spread (e.g. -110)","-110")
        price_total=st.text_input("Price taken — total (e.g. -110)","-110")
    d1,d2,d3=st.columns(3)
    with d1:
        closing_spread=st.number_input("Closing spread",value=0.0,step=.5)
        closing_total=st.number_input("Closing total",value=0.0,step=.5)
    with d2:
        spread_move=st.number_input("Spread move from opener",value=0.0,step=.5)
        total_move=st.number_input("Total move from opener",value=0.0,step=.5)
    with d3:
        late_board=st.checkbox("Board after night-before cutoff")
        designation_flip=st.checkbox("Designation changed after line capture")
    st.markdown("#### Team performance inputs")
    metrics={}
    if sport=="NBA":
        a,b=st.columns(2)
        with a: metrics["home"]={"ortg":st.number_input("Home ORtg",value=112.),"drtg":st.number_input("Home DRtg",value=112.),"pace":st.number_input("Home pace",value=99.),"ftr":st.number_input("Home FTr",.25),"three_rate":st.number_input("Home 3PAr",.38)}
        with b: metrics["away"]={"ortg":st.number_input("Away ORtg",value=112.),"drtg":st.number_input("Away DRtg",value=112.),"pace":st.number_input("Away pace",value=99.),"ftr":st.number_input("Away FTr",.25),"three_rate":st.number_input("Away 3PAr",.38)}
        metrics["league_ortg"]=st.number_input("League ORtg",value=114.)
        metrics["home_rest"]=st.number_input("Home rest days",value=1.); metrics["away_rest"]=st.number_input("Away rest days",value=1.)
        metrics["home_b2b"]=st.checkbox("Home B2B"); metrics["away_b2b"]=st.checkbox("Away B2B")
    elif sport=="CBB":
        a,b=st.columns(2)
        with a: metrics["home"]={"adjo":st.number_input("Home AdjO",value=110.),"adjd":st.number_input("Home AdjD",value=100.),"adjt":st.number_input("Home AdjT",value=68.),"def_rank":st.number_input("Home defensive rank",value=100)}
        with b: metrics["away"]={"adjo":st.number_input("Away AdjO",value=110.),"adjd":st.number_input("Away AdjD",value=100.),"adjt":st.number_input("Away AdjT",value=68.),"def_rank":st.number_input("Away defensive rank",value=100)}
        metrics["league_eff"]=st.number_input("League efficiency",value=100.); metrics["venue_hca"]=st.number_input("Home-court advantage",value=3.)
    elif sport=="NFL":
        a,b=st.columns(2)
        with a: metrics["home"]={"off_ppp":st.number_input("Home offense PPP",.35),"def_ppp":st.number_input("Home defense PPP allowed",.35),"plays":st.number_input("Home plays",value=64.),"epa":st.number_input("Home EPA/play",value=0.)}
        with b: metrics["away"]={"off_ppp":st.number_input("Away offense PPP",.35),"def_ppp":st.number_input("Away defense PPP allowed",.35),"plays":st.number_input("Away plays",value=64.),"epa":st.number_input("Away EPA/play",value=0.)}
        metrics["league_ppp"]=st.number_input("League PPP",.35); metrics["hfa"]=st.number_input("Fitted HFA",value=1.5)
    elif sport=="CFB":
        a,b=st.columns(2)
        with a: metrics["home"]={"pf":st.number_input("Home PF/game",value=28.),"pa":st.number_input("Home PA/game",value=28.)}
        with b: metrics["away"]={"pf":st.number_input("Away PF/game",value=28.),"pa":st.number_input("Away PA/game",value=28.)}
        metrics["league_center"]=st.number_input("League scoring center",value=28.); metrics["neutral"]=st.checkbox("Neutral site")
    else:
        a,b=st.columns(2)
        with a: metrics["home"]={"gf":st.number_input("Home GF/game",value=3.),"ga":st.number_input("Home GA/game",value=3.)}
        with b: metrics["away"]={"gf":st.number_input("Away GF/game",value=3.),"ga":st.number_input("Away GA/game",value=3.)}
        metrics["league_goals"]=st.number_input("League goals/game",value=3.); metrics["goalie_confirmed"]=st.checkbox("Both starting goalies confirmed")
    st.markdown("#### Structured player availability — team cap 8.0 points")
    st.caption("One row per player. Status multipliers: OUT 1.00, DOUBTFUL .90, QUESTIONABLE .50, PROBABLE .10, AVAILABLE/ACTIVE/IN 0.00.")
    availability_df=pd.DataFrame([{"team":"home","player":"","status":"AVAILABLE","value":0.0},{"team":"away","player":"","status":"AVAILABLE","value":0.0}])
    edited=st.data_editor(availability_df,num_rows="dynamic",use_container_width=True,
                          column_config={"team":st.column_config.SelectboxColumn(options=["home","away"]),"status":st.column_config.SelectboxColumn(options=["OUT","DOUBTFUL","QUESTIONABLE","PROBABLE","AVAILABLE","ACTIVE","IN"]),"value":st.column_config.NumberColumn(min_value=0.,max_value=20.,step=.1)})
    players=[r for r in edited.to_dict("records") if str(r.get("player","")).strip()]
    metrics["availability_players"]=players; metrics["availability_team_cap"]=8.0
    st.markdown("#### Verification inputs")
    v1,v2,v3=st.columns(3)
    with v1:
        availability_verified=st.checkbox("Dated availability source verified")
        availability_stamp=st.text_input("Availability source / timestamp")
        clean_designations=st.checkbox("Designation sheet clean and current")
    with v2:
        sra_count=st.number_input("SRA hits in last 10 at actual line",min_value=0,max_value=10,value=0)
        sra_two_sided=st.checkbox("Two-sided SRA attestation")
        perfect_crosscheck=st.checkbox("Independent cross-check agrees")
    with v3:
        freeze_stamp=st.text_input("Freeze timestamp / reference",datetime.now(timezone.utc).isoformat())
        designation_notes=st.text_area("Verification notes")
    st.markdown("#### Data provenance / quarantine")
    manual_data_mode=st.selectbox("Input data mode",["MANUAL_UNVERIFIED","REAL_VERIFIED","TEST_SCRAMBLED"],index=0,
        help="Choose TEST_SCRAMBLED for any values originating from the free trial, including values copied by hand. TEST_SCRAMBLED is blocked by the gate and settlement ledger.")
    st.markdown("#### Primary model — comparison only")
    compare_primary=st.checkbox("Primary model projection is available for comparison",value=False)
    primary={"model_name":"Primary"}
    if compare_primary:
        p1,p2,p3=st.columns(3)
        with p1: primary["model_name"]=st.text_input("Primary model name","Primary")
        with p2: primary["home_margin"]=st.number_input("Primary home margin",value=0.0,step=.5); primary["total"]=st.number_input("Primary total",value=0.0,step=.5)
        with p3: primary["home_score"]=st.number_input("Primary home score",value=0.0,step=.5); primary["away_score"]=st.number_input("Primary away score",value=0.0,step=.5)
    if st.button("Run PHV5 checker",type="primary"):
        projection=calculate(sport,metrics)
        projection["data_mode"]=manual_data_mode
        verification={"data_mode":manual_data_mode,"availability_verified":availability_verified,"availability_stamp":availability_stamp,"clean_designations":clean_designations,
                      "designation_flip":designation_flip,"spread_move":spread_move,"total_move":total_move,"late_board":late_board,
                      "sra_count":sra_count,"sra_two_sided":sra_two_sided,"perfect_crosscheck":perfect_crosscheck,"market_spread":market_spread,
                      "market_total":market_total,"freeze_stamp":freeze_stamp,"designation_notes":designation_notes}
        gate=evaluate_gate(sport,projection,verification)
        primary_projection=primary if compare_primary else None
        checker=disagreement_report(projection,primary_projection)
        audit={"opener":{"spread":opener_spread,"total":opener_total},"freeze":{"spread":freeze_spread,"total":freeze_total,"timestamp":freeze_stamp},
               "price_taken":{"spread":price_spread,"total":price_total},"closing_line":{"spread":closing_spread,"total":closing_total},
               "verification_inputs":verification,"model_inputs":metrics,"source_mode":"MANUAL_OR_IMPORTED"}
        record={"created_at":datetime.now(timezone.utc).isoformat(),"sport":sport,"home":home,"away":away,"game_date":str(game_date),
                "market_spread":market_spread,"market_total":market_total,"projection":projection,"gate":gate,"audit":audit,
                "primary_projection":primary_projection,"checker_report":checker,"source_mode":"MANUAL_OR_IMPORTED","data_mode":manual_data_mode}
        save_run(record); st.session_state.last_record=record
    if "last_record" in st.session_state:
        r=st.session_state.last_record; x=r["projection"]
        st.divider(); st.subheader(f"{r['away']} at {r['home']} · {r['sport']}")
        if x.get("status")=="RATED":
            a,b,c,d=st.columns(4); a.metric("PHV5 home",f"{x['home_score']:.1f}"); b.metric("PHV5 away",f"{x['away_score']:.1f}"); c.metric("PHV5 margin",f"{x['home_margin']:+.1f}"); d.metric("PHV5 total",f"{x['total']:.1f}")
            st.write("**Availability charges:**",x["availability"])
        else: st.error(x.get("reason","UNRATED"))
        st.write("**Gate:**",r["gate"])
        st.write("**Independent disagreement report:**",r["checker_report"])
        st.download_button("Download full audit JSON",json.dumps(r,indent=2),file_name=f"phv5_audit_{r.get('id','latest')}.json",mime="application/json")

elif page=="Audit ledger":
    st.subheader("Persistent audit ledger")
    runs=load_runs()
    if runs: st.dataframe(pd.DataFrame(runs),use_container_width=True,hide_index=True)
    else: st.info("No model runs saved yet.")
    if runs:
        selected=st.selectbox("Inspect run ID",[r["id"] for r in runs])
        detail=load_run_detail(int(selected))
        if detail:
            st.json({"opener":detail.get("audit_json",{}).get("opener"),"freeze":detail.get("audit_json",{}).get("freeze"),
                     "price_taken":detail.get("audit_json",{}).get("price_taken"),"closing_line":detail.get("audit_json",{}).get("closing_line"),
                     "verification_inputs":detail.get("audit_json",{}).get("verification_inputs"),"projection":detail.get("projection"),
                     "gate":detail.get("gate"),"checker_report":detail.get("checker_report")})
            st.download_button("Download selected audit",json.dumps(detail,indent=2),file_name=f"phv5_audit_{selected}.json",mime="application/json")

elif page=="Results & calibration":
    st.subheader("Results ledger")
    runs=load_runs()
    if runs: st.dataframe(pd.DataFrame(runs),use_container_width=True,hide_index=True)
    else: st.info("No projections logged yet.")
    st.markdown("#### Settle a result")
    run_id=st.number_input("Run ID",min_value=1,step=1); actual_home=st.number_input("Actual home score",min_value=0.,step=1.); actual_away=st.number_input("Actual away score",min_value=0.,step=1.)
    if st.button("Save final score"):
        try:
            save_result(int(run_id),actual_home,actual_away); st.success("Final score saved.")
        except ValueError as e: st.error(str(e))
    results=load_results()
    if results: st.dataframe(pd.DataFrame(results),use_container_width=True); st.json(summarize(results))
    else: st.info("Calibration metrics appear only after finals are entered.")

else:
    st.subheader("PHV5 rules and boundaries")
    st.markdown("""
- **Role:** PHV5 is an independent CHECKER model. It prices the same slate independently and reports disagreement; it never blends or averages with the primary model.
- **Provider:** SportsDataIO v3 REST API at `https://api.sportsdata.io/v3/{sport}/...`.
- **Authentication:** `Ocp-Apim-Subscription-Key` header on every API request.
- **Trial data:** all free-trial responses are stored as `TEST_SCRAMBLED`; never real data, never production or betting output.
- **Availability:** structured player rows, status multiplier × player value, capped at 8.0 points per team.
- **Score split:** both team scores are recomputed from the same adjusted margin and total pair.
- **Gate:** dated availability source, clean designations, late-move checks, sport-specific SRA/goalie/EPA rules, independent cross-check and margin gap ≥4.0.
- **Totals:** TOTAL remains shadow-only; this never vetoes a qualifying spread or moneyline.
- **Audit:** opener, freeze, price taken, closing line, verification inputs, model inputs, projection and gate are persisted.
- **No blending:** primary model values are stored only for disagreement reporting.
""")
    st.warning("The current score engines are transparent starter approximations, not verified reproductions of the original fitted model. Use scrambled API data only to test plumbing and schema; never infer real team strength from it.")
