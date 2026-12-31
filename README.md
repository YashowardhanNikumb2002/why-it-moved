# Why It Moved

[![test](https://github.com/YashowardhanNikumb2002/why-it-moved/actions/workflows/test.yml/badge.svg)](https://github.com/YashowardhanNikumb2002/why-it-moved/actions/workflows/test.yml)

When the odds on an NFL game change sharply, something usually happened: an injury, a lineup change, the weather. Why It Moved aims to find that cause and cite the evidence, or say "unexplained" when there isn't any.

**Status:** early. It collects odds, injuries and news, and flags sharp moves. It does not explain them yet.

- [x] Collect NFL odds and flag sharp moves
- [x] Save timestamped injuries and news as evidence
- [ ] AI agent that looks for the cause and cites timestamped sources
- [ ] Test set of known moves that scores the agent's answers
- [ ] Deploy to AWS with Terraform
- [ ] College football, then the S&P 500

## How a move is flagged

1. Take a snapshot of moneyline odds from US bookmakers.
2. Convert each bookmaker's odds to a win probability, with the bookmaker's margin removed.
3. Compare the median probability with the previous snapshot, using only bookmakers present in both.
4. Flag a change of 5 percentage points or more.

Some changes are noise, so these are ignored:

- quotes more than 15 minutes old, which are usually suspended or stuck
- changes seen by fewer than 3 bookmakers
- games that have started, where the score explains the move

The thresholds are starting guesses and have not been tuned on real data yet. Slow drifts across several snapshots are not flagged.

## Evidence

Each `collect` also saves ESPN's NFL injury reports and latest news, with ESPN's timestamp and the time it was first seen. A report is saved again only when its timestamp or status changes. If ESPN is unavailable, the odds are still saved.

ESPN's feeds are unofficial and could change without notice. The news feed only goes back about a day, so gaps in collecting cannot be filled later.

## Run it

You need Python 3.11 or later, Docker, and a free key from [The Odds API](https://the-odds-api.com).

```sh
docker compose up -d --wait
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then add your key
set -a; . ./.env; set +a

python why_it_moved.py collect   # save odds, injuries and news
python why_it_moved.py moves     # list sharp moves (needs at least two snapshots)
```

Each `collect` costs 1 API credit. The free plan has 500 a month, so every two hours fits.

Run the tests with `python -m unittest` while the database is up.

## Data

Odds come from [The Odds API](https://the-odds-api.com). Its terms do not allow republishing the raw data, so none is included here, and the tests use made-up data. Injuries and news come from ESPN and are not included either.

This project explains moves that already happened. It does not give betting advice.
