"""Collect NFL moneyline odds and flag sharp moves.

    python why_it_moved.py collect   # save one snapshot (costs 1 API credit)
    python why_it_moved.py moves     # list the sharp moves seen so far
"""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from itertools import groupby, pairwise
from statistics import median
from typing import NamedTuple

import psycopg

ODDS_URL = (
    "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds"
    "?regions=us&markets=h2h&oddsFormat=decimal"
)
DEFAULT_DATABASE_URL = "postgresql://postgres:postgres@localhost:5433/why_it_moved"

# Tuning knobs. These are starting guesses: revisit once there is real data.
MIN_MOVE = 0.05  # change in win probability, so 0.05 is 5 percentage points
MIN_BOOKS = 3  # one or two bookmakers moving is noise
MAX_QUOTE_AGE = timedelta(minutes=15)  # older quotes are suspended or stuck

SCHEMA = """
create table if not exists quotes (
    game_id       text        not null,
    captured_at   timestamptz not null,
    bookmaker     text        not null,
    updated_at    timestamptz not null,
    commence_time timestamptz not null,
    home_team     text        not null,
    away_team     text        not null,
    home_price    float8      not null check (home_price > 1),
    away_price    float8      not null check (away_price > 1),
    primary key (game_id, captured_at, bookmaker)
)
"""


class Quote(NamedTuple):
    """One bookmaker's decimal odds for one game. Field order matches the table."""

    game_id: str
    captured_at: datetime
    bookmaker: str
    updated_at: datetime
    commence_time: datetime
    home_team: str
    away_team: str
    home_price: float
    away_price: float


class Move(NamedTuple):
    game_id: str
    home_team: str
    away_team: str
    start: datetime
    end: datetime
    before: float
    after: float
    books: int


def fetch_odds(api_key):
    # The key goes in a header so it cannot leak through a logged URL.
    request = urllib.request.Request(ODDS_URL, headers={"x-api-key": api_key})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response), response.headers.get("x-requests-remaining")


def parse_quotes(games, captured_at):
    """Turn an API response into quotes, dropping live games and unusable odds."""
    quotes = []
    for game in games:
        home, away = game["home_team"], game["away_team"]
        commence_time = datetime.fromisoformat(game["commence_time"])
        if commence_time <= captured_at:
            continue  # once a game starts, the score explains the move
        for book in game["bookmakers"]:
            for market in book["markets"]:
                if market["key"] != "h2h":
                    continue
                prices = {o["name"]: o["price"] for o in market["outcomes"]}
                if prices.keys() != {home, away} or min(prices.values()) <= 1:
                    print(f"skipped bad odds: {book['key']}, {away} at {home}", file=sys.stderr)
                    continue
                quotes.append(Quote(
                    game["id"], captured_at, book["key"],
                    datetime.fromisoformat(market["last_update"]),
                    commence_time, home, away, prices[home], prices[away],
                ))
    return quotes


def home_probability(quote):
    """Win probability with the bookmaker's margin removed."""
    home, away = 1 / quote.home_price, 1 / quote.away_price
    return home / (home + away)


def find_moves(quotes):
    """Flag sharp changes between consecutive snapshots of the same game."""
    # ponytail: consecutive snapshots only, so a slow drift is missed. Compare
    # against a rolling window if real data shows drifts worth explaining.
    moves = []
    fresh = sorted(q for q in quotes if q.captured_at - q.updated_at <= MAX_QUOTE_AGE)
    for _, game in groupby(fresh, key=lambda q: q.game_id):
        snapshots = [
            {q.bookmaker: q for q in snapshot}
            for _, snapshot in groupby(game, key=lambda q: q.captured_at)
        ]
        for old, new in pairwise(snapshots):
            # Same bookmakers on both sides, so one joining or leaving is not a move.
            shared = old.keys() & new.keys()
            if len(shared) < MIN_BOOKS:
                continue
            before = median(home_probability(old[b]) for b in shared)
            after = median(home_probability(new[b]) for b in shared)
            if round(abs(after - before), 6) >= MIN_MOVE:
                first, last = next(iter(old.values())), next(iter(new.values()))
                moves.append(Move(
                    last.game_id, last.home_team, last.away_team,
                    first.captured_at, last.captured_at, before, after, len(shared),
                ))
    return moves


def save_quotes(conn, quotes):
    conn.execute(SCHEMA)
    with conn.cursor() as cursor:
        cursor.executemany(
            "insert into quotes values (%s, %s, %s, %s, %s, %s, %s, %s, %s)", quotes
        )


def load_quotes(conn):
    # ponytail: reads every row. Filter by date once this gets slow.
    conn.execute(SCHEMA)
    return [Quote(*row) for row in conn.execute("select * from quotes")]


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else None
    if command not in ("collect", "moves"):
        sys.exit(__doc__)
    if command == "collect" and not os.environ.get("ODDS_API_KEY"):
        sys.exit("Set ODDS_API_KEY first. Free keys: https://the-odds-api.com")

    # Connect before fetching, so a database problem does not waste a credit.
    with psycopg.connect(os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)) as conn:
        if command == "collect":
            try:
                games, credits_left = fetch_odds(os.environ["ODDS_API_KEY"])
            except urllib.error.HTTPError as error:
                sys.exit(f"The Odds API returned {error.code}: {error.read().decode()}")
            except OSError as error:
                sys.exit(f"Could not reach The Odds API: {error}")
            quotes = parse_quotes(games, datetime.now(timezone.utc))
            save_quotes(conn, quotes)
            print(f"saved {len(quotes)} quotes, {credits_left} credits left")
        else:
            moves = find_moves(load_quotes(conn))
            for m in moves:
                print(
                    f"{m.away_team} at {m.home_team}: home win {m.before:.0%} -> {m.after:.0%} "
                    f"({m.books} books, {m.start:%b %d %H:%M} to {m.end:%b %d %H:%M %Z})"
                )
            print(f"{len(moves)} sharp moves")


if __name__ == "__main__":
    main()
