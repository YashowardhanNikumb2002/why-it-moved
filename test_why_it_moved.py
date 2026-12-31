"""All odds here are made up. Needs the database: docker compose up -d --wait"""
import os
import unittest
from datetime import datetime, timedelta, timezone

import psycopg

from why_it_moved import (
    DEFAULT_DATABASE_URL, Quote, find_moves, home_probability,
    load_quotes, parse_quotes, save_quotes,
)

T0 = datetime(2027, 1, 3, 12, tzinfo=timezone.utc)
T1 = T0 + timedelta(hours=2)
KICKOFF = T0 + timedelta(hours=9)


def snapshot(at, home_probs, game_id="test-game", age=timedelta(0)):
    """Fair odds (no margin) from bookmakers named a, b, c..."""
    return [
        Quote(game_id, at, book, at - age, KICKOFF, "Home", "Away", 1 / p, 1 / (1 - p))
        for book, p in zip("abcdef", home_probs)
    ]


def api_game(prices, commence="2027-01-03T21:00:00Z"):
    return {
        "id": "g1", "commence_time": commence, "home_team": "Home", "away_team": "Away",
        "bookmakers": [{"key": "a", "markets": [{
            "key": "h2h", "last_update": "2027-01-03T11:59:00Z",
            "outcomes": [{"name": n, "price": p} for n, p in prices.items()],
        }]}],
    }


class ParseTest(unittest.TestCase):
    def test_reads_prices_by_team_name(self):
        [quote] = parse_quotes([api_game({"Away": 3.0, "Home": 1.5})], T0)
        self.assertEqual((quote.home_price, quote.away_price), (1.5, 3.0))
        self.assertEqual(quote.updated_at, T0 - timedelta(minutes=1))

    def test_drops_live_games_and_bad_odds(self):
        games = [
            api_game({"Home": 1.5, "Away": 3.0}, commence="2027-01-03T12:00:00Z"),
            api_game({"Home": 1.5}),
            api_game({"Home": 1.0, "Away": 3.0}),
        ]
        self.assertEqual(parse_quotes(games, T0), [])


class MoveTest(unittest.TestCase):
    def test_margin_is_removed(self):
        even = snapshot(T0, [0.5])[0]._replace(home_price=1.91, away_price=1.91)
        self.assertAlmostEqual(home_probability(even), 0.5)

    def test_flags_sharp_move(self):
        [move] = find_moves(snapshot(T1, [0.48] * 3) + snapshot(T0, [0.62] * 3))
        self.assertAlmostEqual(move.before, 0.62)
        self.assertAlmostEqual(move.after, 0.48)
        self.assertEqual((move.start, move.end, move.books), (T0, T1, 3))

    def test_threshold(self):
        self.assertEqual(len(find_moves(snapshot(T0, [0.5] * 3) + snapshot(T1, [0.55] * 3))), 1)
        self.assertEqual(find_moves(snapshot(T0, [0.5] * 3) + snapshot(T1, [0.54] * 3)), [])

    def test_ignores_too_few_books(self):
        self.assertEqual(find_moves(snapshot(T0, [0.6] * 2) + snapshot(T1, [0.4] * 2)), [])

    def test_ignores_one_book_moving_alone(self):
        self.assertEqual(find_moves(snapshot(T0, [0.6] * 3) + snapshot(T1, [0.6, 0.6, 0.2])), [])

    def test_ignores_stale_quotes(self):
        stale = snapshot(T1, [0.4] * 3, age=timedelta(minutes=16))
        self.assertEqual(find_moves(snapshot(T0, [0.6] * 3) + stale), [])

    def test_ignores_books_joining(self):
        before = snapshot(T0, [0.6] * 3)
        after = snapshot(T1, [0.6, 0.6, 0.6, 0.3, 0.3, 0.3])
        self.assertEqual(find_moves(before + after), [])

    def test_does_not_compare_different_games(self):
        other = snapshot(T1, [0.3] * 3, game_id="other-game")
        self.assertEqual(find_moves(snapshot(T0, [0.6] * 3) + other), [])


class DatabaseTest(unittest.TestCase):
    def test_round_trip(self):
        quotes = snapshot(T0, [0.62] * 3) + snapshot(T1, [0.48] * 3)
        with psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)) as conn:
            with conn.transaction(force_rollback=True):  # never touches real data
                save_quotes(conn, quotes)
                loaded = [q for q in load_quotes(conn) if q.game_id == "test-game"]
        self.assertEqual(sorted(loaded), sorted(quotes))


if __name__ == "__main__":
    unittest.main()
