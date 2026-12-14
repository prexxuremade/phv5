import os, sys, json, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from phv5.sportsdataio import SportsDataIOClient, SportsDataIOError
from phv5.availability import calculate_availability
from phv5.engines import calculate
from phv5.gates import evaluate_gate
from phv5.checker import disagreement_report
from phv5.adapters import build_adapter_registry, normalize_record, records_from_payload, FEED_CATALOG
from phv5.nba_mapping import map_nba_team_record, build_nba_engine_input

class FakeResponse:
    status_code=200; headers={}; text=''
    def json(self): return [{"HomeTeam":"AAA","AwayTeam":"BBB","Score":123}]
class FakeSession:
    def __init__(self): self.calls=[]
    def get(self,*a,**kw): self.calls.append((a,kw)); return FakeResponse()

class PHV5Tests(unittest.TestCase):
    def test_api_header_and_trial_tag(self):
        s=FakeSession(); c=SportsDataIOClient("test-key",session=s)
        r=c.get("NFL","scores/json/CurrentSeason")
        self.assertEqual(s.calls[0][1]["headers"]["Ocp-Apim-Subscription-Key"],"test-key")
        self.assertEqual(r.data_mode,"TEST_SCRAMBLED")
        self.assertNotIn("test-key",r.endpoint)
    def test_availability_structured_and_cap(self):
        r=calculate_availability([{"team":"home","player":"P1","status":"OUT","value":6.0,"in_averages":"NO"},{"team":"home","player":"P2","status":"OUT","value":5.0,"in_averages":"NO"}])
        self.assertEqual(r["home_charge"],8.0)
        self.assertTrue(r["charges"][1]["capped"])
        with self.assertRaises(ValueError): calculate_availability([{"team":"home","player":"X","status":"UNKNOWN","value":1}])
    def test_availability_spec_weights(self):
        from phv5.availability import STATUS_MULTIPLIER
        self.assertEqual(STATUS_MULTIPLIER["DOUBTFUL"], 0.90)
        self.assertEqual(STATUS_MULTIPLIER["QUESTIONABLE"], 0.50)
        r=calculate_availability([
            {"team":"home","player":"Doubtful","status":"DOUBTFUL","value":2.0,"in_averages":"NO"},
            {"team":"home","player":"Questionable","status":"QUESTIONABLE","value":2.0,"in_averages":"NO"},
        ])
        self.assertEqual(r["home_charge"],2.8)

    def test_in_averages_adjustment_and_unknown_factor(self):
        r=calculate_availability([
            {"team":"home","player":"Already Out","status":"OUT","value":4,"in_averages":"YES"},
            {"team":"home","player":"New Absence","status":"OUT","value":4,"in_averages":"NO"},
            {"team":"home","player":"Unknown","status":"OUT","value":4,"in_averages":"UNKNOWN"},
        ])
        self.assertEqual(r["home_charge"],6.0)
        self.assertEqual([x["in_averages_factor"] for x in r["charges"]],[0.0,1.0,0.5])

    def test_questionable_star_gets_named_unpriced_doubt_stamp(self):
        r=calculate_availability([{"team":"away","player":"Star Q","status":"QUESTIONABLE","value":4,"star":True,"in_averages":"NO"}])
        self.assertEqual(r["away_charge"],2.0)
        self.assertEqual(r["charges"][0]["stamp"],"UNPRICED-DOUBT")
        self.assertEqual(r["stamps"][0]["player"],"Star Q")
        self.assertFalse(r["unpriced"])

    def test_unpriced_two_star_patterns_refuse_margin_and_total(self):
        cases=[
            [{"team":"home","player":"Star A","status":"OUT","value":4,"star":True},
             {"team":"home","player":"Star B","status":"OUT","value":3,"star":True}],
            [{"team":"away","player":"Star A","status":"OUT","value":4,"star":True},
             {"team":"away","player":"Star B","status":"QUESTIONABLE","value":3,"star":True,"in_averages":"NO"}],
        ]
        for players in cases:
            av=calculate_availability(players)
            self.assertTrue(av["unpriced"])
            p={"status":"UNPRICED","availability":av}
            g=evaluate_gate("NBA",p,{})
            self.assertEqual(g["spread"],"REFUSED")
            self.assertEqual(g["total"],"REFUSED")
            self.assertEqual(g["decision"],"UNPRICED — NO NUMBER")

    def test_questionable_star_already_in_averages_does_not_trigger_pair_rule(self):
        r=calculate_availability([
            {"team":"home","player":"Out Star","status":"OUT","value":4,"star":True,"in_averages":"NO"},
            {"team":"home","player":"Q Star","status":"QUESTIONABLE","value":3,"star":True,"in_averages":"YES"},
        ])
        self.assertFalse(r["unpriced"])


    def test_unknown_in_averages_triggers_second_star_unpriced_rule(self):
        av=calculate_availability([
            {"team":"home","player":"Out Star","status":"OUT","value":4,"star":True,"in_averages":"NO"},
            {"team":"home","player":"Questionable Star","status":"QUESTIONABLE","value":3,"star":True,"in_averages":"UNKNOWN"},
        ])
        self.assertTrue(av["unpriced"])
        self.assertEqual(av["unpriced_teams"],["home"])

    def test_test_scrambled_is_blocked_inside_gate(self):
        p={"status":"RATED","data_mode":"TEST_SCRAMBLED","home_score":110,"away_score":108,"home_margin":2,"total":218}
        g=evaluate_gate("NBA",p,{"data_mode":"TEST_SCRAMBLED"})
        self.assertEqual(g["decision"],"BLOCKED — TEST DATA")
        self.assertEqual(g["spread"],"REFUSED")
        self.assertEqual(g["total"],"REFUSED")

    def test_test_scrambled_cannot_be_settled_or_calibrated(self):
        import phv5.storage as st
        with tempfile.TemporaryDirectory() as td:
            old=st.DB; st.DB=Path(td)/"db.sqlite"
            try:
                st.init_db()
                rec={"created_at":"now","sport":"NBA","home":"H","away":"A","game_date":"2026-12-14","market_spread":-3,
                     "projection":{"status":"RATED","data_mode":"TEST_SCRAMBLED","home_score":100,"away_score":99},
                     "gate":{"decision":"BLOCKED — TEST DATA"},"data_mode":"TEST_SCRAMBLED","source_mode":"SPORTSDATAIO"}
                st.save_run(rec)
                with self.assertRaises(ValueError): st.save_result(rec["id"],100,99)
                self.assertEqual(st.load_results(),[])
            finally: st.DB=old

    def test_nhl_goalie_status_is_canonical_and_raw_preserved(self):
        raw={"PlayerID":42,"Name":"Goalie A","GoalieStatus":"Confirmed Starter","ProviderExtra":"preserve"}
        out=normalize_record("NHL","players",raw)
        self.assertEqual(out["canonical"]["goalie_status"],"Confirmed Starter")
        self.assertEqual(out["raw"]["ProviderExtra"],"preserve")

    def test_canonical_feed_records_persist(self):
        import phv5.storage as st
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as td:
            old=st.DB; st.DB=Path(td)/"db.sqlite"
            try:
                st.init_db()
                result=SimpleNamespace(records=[{"HomeTeam":"AAA"}],fetched_at="now",sport="NBA",endpoint="/test",data_mode="TEST_SCRAMBLED",status_code=200,elapsed_ms=5)
                adapted={"feed":"schedule","records":[{"sport":"NBA","canonical":{"home_team":"AAA"},"raw":{"HomeTeam":"AAA"}}]}
                sid=st.save_feed_snapshot(result,adapted=adapted)
                saved=st.load_feed_snapshot(sid)
                self.assertEqual(saved["record_count"],1)
                self.assertEqual(saved["canonical_json"][0]["canonical"]["home_team"],"AAA")
                self.assertEqual(saved["data_mode"],"TEST_SCRAMBLED")
            finally: st.DB=old

    def test_same_margin_total_score_split_and_availability(self):
        m={"home":{"pf":30,"pa":20},"away":{"pf":20,"pa":30},"league_center":25,
           "availability_players":[{"team":"home","player":"H","status":"OUT","value":2,"in_averages":"NO"}],"availability_team_cap":8}
        p=calculate("CFB",m)
        self.assertEqual(round(p["home_score"]+p["away_score"],8),round(p["total"],8))
        self.assertEqual(round(p["home_score"]-p["away_score"],8),round(p["home_margin"],8))
        self.assertEqual(p["availability"]["home_charge"],2)
    def test_total_shadow_does_not_veto_side_and_margin_bar(self):
        p={"status":"RATED","home_margin":7,"total":45,"home_score":26,"away_score":19,"availability":{"source":"structured_player_inputs","charges":[],"home_charge":0,"away_charge":0}}
        v={"availability_verified":True,"availability_stamp":"2026-01-01 source","clean_designations":True,"sra_count":8,"sra_two_sided":True,"perfect_crosscheck":True,"market_spread":-3}
        g=evaluate_gate("NBA",p,v)
        self.assertEqual(g["decision"],"ELIGIBLE FOR HUMAN REVIEW")
        self.assertEqual(g["total"],"SHADOW ONLY — NOT A PLAY")
        v["total_move"]=2.5
        g_totalmove=evaluate_gate("NBA",p,v)
        self.assertEqual(g_totalmove["decision"],"ELIGIBLE FOR HUMAN REVIEW")
        self.assertTrue(g_totalmove["total_reasons"])
        v["market_spread"]=-5
        self.assertIn("below the required 4.0", " ".join(evaluate_gate("NBA",p,v)["reasons"]))
    def test_checker_reports_without_blending(self):
        phv={"status":"RATED","home_score":25,"away_score":20,"home_margin":5,"total":45}
        primary={"model_name":"Primary","home_score":24,"away_score":22,"home_margin":2,"total":46}
        r=disagreement_report(phv,primary)
        self.assertEqual(r["margin_delta"],3)
        self.assertTrue(r["primary_projection_unchanged"])
        self.assertIn("NO BLENDING",r["phv5_role"])
    def test_audit_fields_persist(self):
        import phv5.storage as st
        with tempfile.TemporaryDirectory() as td:
            old=st.DB; st.DB=Path(td)/"db.sqlite"
            try:
                st.init_db()
                rec={"created_at":"now","sport":"NBA","home":"H","away":"A","game_date":"2026-12-14","market_spread":-3,"market_total":220,
                     "projection":{"status":"RATED"},"gate":{"decision":"HOLD"},"audit":{"opener":{"spread":-2},"freeze":{"spread":-3},"price_taken":{"spread":"-110"},"closing_line":{"spread":-3.5},"verification_inputs":{"clean":True}}}
                st.save_run(rec); d=st.load_run_detail(rec["id"])
                self.assertEqual(d["audit_json"]["opener"]["spread"],-2)
                self.assertIn("verification_inputs",d["audit_json"])
            finally: st.DB=old

    def test_five_sport_adapter_registry(self):
        s=FakeSession(); c=SportsDataIOClient("test-key",session=s)
        registry=build_adapter_registry(c)
        self.assertEqual(set(registry),{"NBA","CBB","NFL","CFB","NHL"})
        self.assertEqual(registry["NBA"].feed_paths["schedule"],"scores/json/GamesByDate/{date}")
        self.assertEqual(registry["NFL"].feed_paths["schedule"],"scores/json/ScoresByDate/{date}")

    def test_normalizer_preserves_raw_and_maps_game_fields(self):
        raw={"GameID":123,"Day":"2026-12-14","HomeTeam":"AAA","AwayTeam":"BBB","HomeTeamScore":70,"AwayTeamScore":65,"ProviderExtra":"keep-me"}
        out=normalize_record("CBB","schedule",raw,data_mode="TEST_SCRAMBLED")
        self.assertEqual(out["canonical"]["game_id"],123)
        self.assertEqual(out["canonical"]["home_team"],"AAA")
        self.assertEqual(out["canonical"]["home_score"],70)
        self.assertEqual(out["raw"]["ProviderExtra"],"keep-me")
        self.assertEqual(out["data_mode"],"TEST_SCRAMBLED")

    def test_adapter_fetch_normalizes_payload(self):
        s=FakeSession(); c=SportsDataIOClient("test-key",session=s)
        result=build_adapter_registry(c)["NBA"].fetch("schedule",date="2026-12-14")
        self.assertEqual(result["record_count"],1)
        self.assertEqual(result["records"][0]["canonical"]["home_team"],"AAA")
        self.assertEqual(result["data_mode"],"TEST_SCRAMBLED")
        self.assertEqual(result["feed_result"].status_code,200)


    def test_nba_mapping_requires_explicit_paths_and_preserves_provenance(self):
        rows=[
            {"data_mode":"TEST_SCRAMBLED","raw":{"Team":"AAA","ORtg":115.2,"DRtg":110.1,"Pace":99.3,"FTr":0.24,"ThreeRate":0.39}},
            {"data_mode":"TEST_SCRAMBLED","raw":{"Team":"BBB","ORtg":112.4,"DRtg":113.2,"Pace":97.8,"FTr":0.22,"ThreeRate":0.36}},
        ]
        paths={"ortg":"ORtg","drtg":"DRtg","pace":"Pace","ftr":"FTr","three_rate":"ThreeRate"}
        result=build_nba_engine_input(rows,home_team="AAA",away_team="BBB",team_path="Team",field_paths=paths,league_ortg=114.0)
        self.assertEqual(result["status"],"MAPPED")
        self.assertEqual(result["engine_input"]["home"]["ortg"],115.2)
        self.assertEqual(result["provenance"]["away"]["three_rate"]["path"],"ThreeRate")
        self.assertEqual(result["data_mode"],"TEST_SCRAMBLED")

    def test_nba_mapping_fails_closed_for_missing_or_ambiguous_fields(self):
        rows=[{"raw":{"Team":"AAA","ORtg":115.0}}, {"raw":{"Team":"AAA","ORtg":116.0}}]
        result=build_nba_engine_input(rows,home_team="AAA",away_team="BBB",team_path="Team",
            field_paths={"ortg":"ORtg","drtg":"DRtg","pace":"Pace","ftr":"FTr","three_rate":"ThreeRate"},league_ortg=114)
        self.assertEqual(result["status"],"UNMAPPED")
        self.assertIsNone(result["engine_input"])
        self.assertTrue(any("matched 2" in issue for issue in result["issues"]))
        self.assertTrue(any("League ORtg" not in issue and "missing or nonnumeric" in issue for issue in result["mapped_records"][0]["issues"]))

    def test_unconfigured_feed_requires_explicit_endpoint(self):
        s=FakeSession(); c=SportsDataIOClient("test-key",session=s)
        with self.assertRaises(ValueError):
            build_adapter_registry(c)["NHL"].fetch("injuries",date="2026-12-14")

if __name__=="__main__": unittest.main()

class TestNBARatingsConstruction(unittest.TestCase):
    """Final-tree ratings construction is the verified port of the primary
    model's model_v2 construction (phv5/nba_ratings.py): spec possessions,
    25-pass iterative opponent adjustment, GP/(GP+15) blend toward a prior
    computed from supplied prior-season logs, computed league center.
    The previous build's module (multiplicative normalization, hand-typed
    league center, opponent_* row schema) was replaced; its construction
    tests were replaced with these port-API tests."""
    def setUp(self):
        from phv5 import nba_ratings
        self.nr=nba_ratings

    def _mirror(self, n_games, pts, start_gid=1):
        # Identical lines for both teams: 100.0 estimated possessions per
        # team-game (80 + 0.44*25 + 9 - 0.30*0), so ORtg == DRtg == pts.
        recs=[]
        for i in range(n_games):
            gid=start_gid+i
            for team in ("AAA","BBB"):
                recs.append({"game_id_espn":gid,"team":team,"team_points":pts,
                             "fga":80,"fta":25,"turnovers":9,"rebounds":0,"fg3a":32})
        return recs

    def _ratings(self, current_games=15, current_pts=110):
        return self.nr.build_ratings(
            self._mirror(current_games,current_pts),
            [self._mirror(82,100,start_gid=1000), self._mirror(82,104,start_gid=2000)])

    def test_exact_possession_formula_uses_total_rebounds(self):
        self.assertAlmostEqual(self.nr.possessions(80,20,12,40),80+0.44*20+12-0.30*40)

    def test_computed_blend_weight_and_computed_league_center(self):
        ratings=self._ratings()
        self.assertEqual(ratings["status"],"RATED")
        # GP=15 -> w = 15/(15+15) = 0.5, computed from games played (no slider).
        self.assertAlmostEqual(ratings["teams"]["AAA"]["blend_weight"],0.5)
        # .5*110 + .5*mean(100,104) = 106.
        self.assertAlmostEqual(ratings["teams"]["AAA"]["ortg"],106.0)
        # League center is computed: mean of the prior seasons' league ORtgs.
        self.assertAlmostEqual(ratings["league_ortg"],102.0)
        built=self.nr.build_matchup_input(ratings,"AAA","BBB")
        self.assertEqual(built["status"],"MAPPED")
        self.assertAlmostEqual(built["engine_input"]["league_ortg"],102.0)
        self.assertFalse(built["totals_untrusted"])

    def test_totals_untrusted_under_five_games_flows_to_gate(self):
        ratings=self._ratings(current_games=3)
        built=self.nr.build_matchup_input(ratings,"AAA","BBB")
        self.assertTrue(built["totals_untrusted"])
        # app.py adapter line: carry the port's flag into the engine input stamps.
        engine_input=dict(built["engine_input"]); engine_input["totals_stamps"]=["TOTALS-UNTRUSTED"]
        projection=calculate("NBA",engine_input)
        self.assertIn("TOTALS-UNTRUSTED",projection["stamps"])
        gate=evaluate_gate("NBA",projection,{"data_mode":"MANUAL_OR_IMPORTED"})
        self.assertEqual(gate["total"],"REFUSED — TOTALS-UNTRUSTED")
        self.assertTrue(any("TOTALS-UNTRUSTED" in x for x in gate["total_reasons"]))

    def test_missing_prior_season_logs_fail_closed(self):
        result=self.nr.build_ratings(self._mirror(10,110),[])
        self.assertEqual(result["status"],"UNRATED")
        self.assertIn("MISSING_PRIOR",result["reason"])
        self.assertEqual(result["teams"],{})

    def test_incomplete_game_rows_are_skipped(self):
        current=self._mirror(6,110); current.pop()  # one game loses its second row
        ratings=self.nr.build_ratings(current,[self._mirror(82,100,start_gid=1000)])
        self.assertEqual(ratings["teams"]["AAA"]["games"],5)

    def test_availability_players_reach_engine_on_constructed_path(self):
        ratings=self._ratings()
        players=[{"team":"home","player":"Star One","status":"OUT","value":6.0,"star":True,"in_averages":"NO"},
                 {"team":"home","player":"Star Two","status":"OUT","value":6.0,"star":True,"in_averages":"NO"}]
        built=self.nr.build_matchup_input(ratings,"AAA","BBB",availability_players=players)
        projection=calculate("NBA",built["engine_input"])
        self.assertEqual(projection["status"],"UNPRICED")

if __name__=="__main__": unittest.main()
