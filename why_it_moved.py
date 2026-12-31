"""Collect NFL moneyline odds, injuries and news, and flag sharp moves.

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
# Unofficial and undocumented, so it can change or disappear without notice.
ESPN_URL = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"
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
);
-- Evidence keeps one row per version. captured_at is when we first saw it.
create table if not exists injuries (
    injury_id     text        not null,
    updated_at    timestamptz not null,
    status        text        not null,
    captured_at   timestamptz not null,
    team          text        not null,
    player        text        not null,
    position      text        not null,
    short_comment text        not null,
    long_comment  text        not null,
    url           text        not null,
    primary key (injury_id, updated_at, status)
);
create table if not exists news (
    article_id   text        not null,
    updated_at   timestamptz not null,
    captured_at  timestamptz not null,
    published_at timestamptz not null,
    headline     text        not null,
    description  text        not null,
    teams        text[]      not null,
    url          text        not null,
    primary key (article_id, updated_at)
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


class Injury(NamedTuple):
    """One version of a player's injury report. Field order matches the table."""

    injury_id: str
    updated_at: datetime
    status: str
    captured_at: datetime
    team: str
    player: str
    position: str
    short_comment: str
    long_comment: str
    url: str


class Article(NamedTuple):
    """One version of a news article. Field order matches the table."""

    article_id: str
    updated_at: datetime
    captured_at: datetime
    published_at: datetime
    headline: str
    description: str
    teams: list[str]
    url: str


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


def fetch_espn(path):
    with urllib.request.urlopen(f"{ESPN_URL}/{path}", timeout=30) as response:
        return json.load(response)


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


def parse_injuries(feed, captured_at):
    injuries = []
    for team in feed["injuries"]:
        for report in team["injuries"]:
            try:
                athlete = report["athlete"]
                injuries.append(Injury(
                    str(report["id"]), datetime.fromisoformat(report["date"]),
                    report["status"], captured_at, team["displayName"],
                    athlete["displayName"], athlete["position"]["abbreviation"],
                    report.get("shortComment") or "", report.get("longComment") or "",
                    athlete["links"][0]["href"],
                ))
            except (KeyError, IndexError, TypeError, ValueError) as error:
                print(f"skipped bad injury {report!r:.80}: {error!r}", file=sys.stderr)
    return injuries


def parse_news(feed, captured_at):
    articles = []
    for item in feed["articles"]:
        try:
            articles.append(Article(
                str(item["id"]), datetime.fromisoformat(item["lastModified"]), captured_at,
                datetime.fromisoformat(item["published"]),
                item["headline"], item.get("description") or "",
                [c["description"] for c in item["categories"] if c["type"] == "team"],
                item["links"]["web"]["href"],
            ))
        except (KeyError, TypeError, ValueError) as error:
            print(f"skipped bad article {item!r:.80}: {error!r}", file=sys.stderr)
    return articles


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


def save_evidence(conn, table, rows):
    """Save the versions not seen before and return how many there were."""
    conn.execute(SCHEMA)
    if not rows:
        return 0
    values = ", ".join(["%s"] * len(rows[0]))
    with conn.cursor() as cursor:
        cursor.executemany(f"insert into {table} values ({values}) on conflict do nothing", rows)
        return cursor.rowcount


def collect_evidence(conn):
    """Save ESPN injuries and news. A broken feed must not cost us the odds."""
    for table, path, parse in (
        ("injuries", "injuries", parse_injuries),
        ("news", "news?limit=50", parse_news),  # 50 is ESPN's maximum, about a day of news
    ):
        try:
            rows = parse(fetch_espn(path), datetime.now(timezone.utc))
            with conn.transaction():
                new = save_evidence(conn, table, rows)
            print(f"saved {new} new {table} of {len(rows)}")
        except Exception as error:  # unofficial API: any shape change can land here
            print(f"could not collect {table}: {error!r}", file=sys.stderr)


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
            collect_evidence(conn)  # commits, so an odds failure below keeps it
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
