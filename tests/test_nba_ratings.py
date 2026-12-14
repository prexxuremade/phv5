"""Tests for the PHV5 NBA ratings layer (ported primary construction).

Run:  python3 -m unittest discover -s tests -v     (from PHV5/)
or:   python3 -m pytest tests -q
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from phv5 import nba_ratings as nr

PHV5_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def row(gid, team, opp, pts, fga=80, fta=25, tov=9, reb=0, fg3a=32):
    """One team game-log row. Defaults give exactly 100.0 estimated
    possessions: 80 + 0.44*25 + 9 - 0.30*0 = 100."""
    return {"game_id_espn": gid, "team": team, "opp": opp, "team_points": pts,
            "fga": fga, "fta": fta, "turnovers": tov, "rebounds": reb, "fg3a": fg3a}


def game(gid, home, away, home_pts, away_pts, **kw):
    return [row(gid, home, away, home_pts, **kw), row(gid, away, home, away_pts, **kw)]


def mirror_season(n_games, pts, start_gid=1):
    """X and Y post identical lines every game: every rating equals the
    league, the opponent adjustment is exactly zero, and ORtg = pts."""
    recs = []
    for i in range(n_games):
        recs += game(start_gid + i, "X", "Y", pts, pts)
    return recs


class TestPossessions(unittest.TestCase):
    def test_spec_formula_hand_verified(self):
        # 80 + 0.44*25 + 10 - 0.30*40 = 80 + 11 + 10 - 12 = 89
        self.assertAlmostEqual(nr.possessions(80, 25, 10, 40), 89.0)
        self.assertAlmostEqual(nr.row_possessions(
            {"fga": 80, "fta": 25, "turnovers": 10, "rebounds": 40}), 89.0)

    def test_default_fixture_is_100_possessions(self):
        self.assertAlmostEqual(nr.row_possessions(row(1, "X", "Y", 100)), 100.0)


class TestRatingsAndBlend(unittest.TestCase):
    def setUp(self):
        # Current season: 15 mirror games at 110 pts -> cur ORtg/DRtg 110,
        # pace 100. Priors: one season at 100, one at 104 -> prior mean 102.
        self.result = nr.build_ratings(
            mirror_season(15, 110),
            [mirror_season(82, 100, start_gid=1000), mirror_season(82, 104, start_gid=2000)],
        )

    def test_status_and_prior_count(self):
        self.assertEqual(self.result["status"], "RATED")
        self.assertEqual(self.result["prior_seasons_used"], 2)

    def test_blend_weight_at_15_games_is_one_half(self):
        # w = GP/(GP+15) = 15/30 = 0.5, computed from games played.
        self.assertAlmostEqual(self.result["teams"]["X"]["blend_weight"], 0.5)

    def test_blended_rating_hand_verified(self):
        # 0.5*110 + 0.5*102 = 106 for both ORtg and DRtg; pace 100 throughout.
        x = self.result["teams"]["X"]
        self.assertAlmostEqual(x["ortg"], 106.0)
        self.assertAlmostEqual(x["drtg"], 106.0)
        self.assertAlmostEqual(x["pace"], 100.0)
        self.assertEqual(x["games"], 15)

    def test_factors_from_logs(self):
        # FTr = 25/80, 3PAr = 32/80, per-game means of identical games.
        x = self.result["teams"]["X"]
        self.assertAlmostEqual(x["ftr"], 25 / 80)
        self.assertAlmostEqual(x["three_rate"], 32 / 80)

    def test_league_centers(self):
        # Engine center = mean of prior seasons' league ORtgs = (100+104)/2.
        self.assertAlmostEqual(self.result["league_ortg"], 102.0)
        self.assertAlmostEqual(self.result["current_league_ortg"], 110.0)


class TestIterativeAdjustment(unittest.TestCase):
    # Asymmetric 3-team fixture (all games 100 possessions per team):
    #   A 120 - B 90 ; A 120 - C 90 ; B 130 - C 90
    # Raw: lg 106.667; ORtg A 120, B 110, C 90; DRtg A 90, B 125, C 105.
    # One pass gives A ORtg 111.667; the second pass already moves it to
    # 115.0, so a genuinely iterative 25-pass run cannot equal one pass.
    FIXTURE = (game(1, "A", "B", 120, 90) + game(2, "A", "C", 120, 90)
               + game(3, "B", "C", 130, 90))

    def test_one_pass_hand_verified(self):
        one = nr.adjusted_ratings(self.FIXTURE, passes=1)
        self.assertAlmostEqual(one["teams"]["A"]["ortg"], 120 - ((125 + 105) / 2 - 640 / 6), places=6)

    def test_25_passes_differ_from_one_pass(self):
        one = nr.adjusted_ratings(self.FIXTURE, passes=1)
        full = nr.adjusted_ratings(self.FIXTURE)  # default must be the spec's 25
        self.assertNotAlmostEqual(full["teams"]["A"]["ortg"], one["teams"]["A"]["ortg"], places=3)
        self.assertEqual(full, nr.adjusted_ratings(self.FIXTURE, passes=25))


class TestFailClosed(unittest.TestCase):
    def test_missing_prior_logs(self):
        for absent in (None, [], {}, [[]]):
            r = nr.build_ratings(mirror_season(10, 110), absent)
            self.assertEqual(r["status"], "UNRATED")
            self.assertIn("MISSING_PRIOR", r["reason"])
            self.assertEqual(r["teams"], {})

    def test_team_without_prior_is_refused_not_unblended(self):
        current = mirror_season(10, 110) + game(99, "Z", "X", 100, 100)
        r = nr.build_ratings(current, [mirror_season(82, 100, start_gid=1000)])
        self.assertIn("Z", r["unrated_teams"])
        self.assertIn("MISSING_PRIOR", r["unrated_teams"]["Z"])
        self.assertNotIn("Z", r["teams"])
        m = nr.build_matchup_input(r, "Z", "X")
        self.assertEqual(m["status"], "UNRATED")
        self.assertIsNone(m["engine_input"])


class TestMatchupBuilder(unittest.TestCase):
    def test_totals_untrusted_under_5_games(self):
        r = nr.build_ratings(mirror_season(3, 110), [mirror_season(82, 100, start_gid=1000)])
        self.assertTrue(nr.totals_untrusted(r, "X", "Y"))
        m = nr.build_matchup_input(r, "X", "Y")
        self.assertTrue(m["totals_untrusted"])

    def test_totals_trusted_at_5_plus_games(self):
        r = nr.build_ratings(mirror_season(15, 110), [mirror_season(82, 100, start_gid=1000)])
        self.assertFalse(nr.totals_untrusted(r, "X", "Y"))

    def test_engine_input_shape(self):
        r = nr.build_ratings(mirror_season(15, 110),
                             [mirror_season(82, 100, start_gid=1000),
                              mirror_season(82, 104, start_gid=2000)])
        m = nr.build_matchup_input(r, "X", "Y", home_rest=2, away_rest=1, away_b2b=True)
        self.assertEqual(m["status"], "MAPPED")
        ei = m["engine_input"]
        for side in ("home", "away"):
            self.assertEqual(set(ei[side]), {"ortg", "drtg", "pace", "ftr", "three_rate"})
        self.assertAlmostEqual(ei["league_ortg"], 102.0)
        self.assertEqual(ei["home_rest"], 2.0)
        self.assertTrue(ei["away_b2b"])

    def test_engine_accepts_built_input(self):
        from phv5 import engines
        r = nr.build_ratings(mirror_season(15, 110),
                             [mirror_season(82, 100, start_gid=1000),
                              mirror_season(82, 104, start_gid=2000)])
        m = nr.build_matchup_input(r, "X", "Y")
        out = engines.calculate("NBA", m["engine_input"])
        self.assertEqual(out["status"], "RATED")
        # Mirror teams: margin is exactly the +2.0 home-court constant.
        self.assertAlmostEqual(out["home_margin"], 2.0)


if __name__ == "__main__":
    unittest.main()
