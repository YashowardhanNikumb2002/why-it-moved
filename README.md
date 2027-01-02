<p align="center">
  <img src="assets/banner.svg" alt="Why It Moved: the odds jumped, something happened, find out what." width="100%">
</p>

<p align="center">
  <a href="https://github.com/YashowardhanNikumb2002/why-it-moved/actions/workflows/test.yml"><img src="https://github.com/YashowardhanNikumb2002/why-it-moved/actions/workflows/test.yml/badge.svg" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11 or later">
  <img src="https://img.shields.io/badge/postgres-17-4169E1?logo=postgresql&logoColor=white" alt="Postgres 17">
  <img src="https://img.shields.io/badge/status-early-ffb000" alt="Status: early">
</p>

<p align="center">
  <a href="#how-it-works">How it works</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#how-a-move-is-flagged">Rules</a> ·
  <a href="#evidence">Evidence</a> ·
  <a href="#roadmap">Roadmap</a>
</p>

When the odds on an NFL game change sharply, something usually happened: an injury, a lineup change, the weather. **Why It Moved** aims to find that cause and cite the evidence, or say **"unexplained"** when there isn't any.

> [!NOTE]
> This project is early. Today it collects odds, injuries and news, and flags sharp moves. **It does not explain them yet.**

## How it works

```mermaid
flowchart LR
    odds["🏈 Bookmaker odds"] --> db[("Postgres")]
    espn["🩹 Injuries and news"] --> db
    db --> moves["⚡ Sharp moves"]
    moves -.-> agent["🔎 AI investigator"]
    db -.-> agent
    agent -.-> yes["✅ Explained, with evidence"]
    agent -.-> no["🤷 Unexplained"]
```

Solid lines work today. Dotted lines are next.

A flagged move looks like this (made-up teams and numbers):

```text
Visitors at Hosts: home win 62% -> 48% (8 books, Jan 03 12:00 to Jan 03 14:00 UTC)
```

## Quick start

You need Python 3.11 or later, Docker, and a free key from [The Odds API](https://the-odds-api.com).

**1. Set up**

```sh
docker compose up -d --wait
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then add your key
```

**2. Run**

```sh
set -a; . ./.env; set +a
python why_it_moved.py collect   # save odds, injuries and news
python why_it_moved.py moves     # list sharp moves (needs at least two snapshots)
```

Each `collect` costs 1 API credit. The free plan has 500 a month, so every two hours fits.

Run the tests with `python -m unittest` while the database is up.

## How a move is flagged

1. 📸 Take a snapshot of moneyline odds from US bookmakers.
2. 🧮 Convert each bookmaker's odds to a win probability, with the bookmaker's margin removed.
3. ⚖️ Compare the median probability with the previous snapshot, using only bookmakers present in both.
4. 🚨 Flag a change of **5 percentage points or more**.

Some changes are noise, so these are ignored:

| Ignored | Why |
|---|---|
| Quotes more than 15 minutes old | They are usually suspended or stuck |
| Changes seen by fewer than 3 bookmakers | One or two moving is not the market |
| Games that have started | The score explains the move |

The thresholds are starting guesses and have not been tuned on real data yet. Slow drifts across several snapshots are not flagged.

## Evidence

Each `collect` also saves ESPN's NFL injury reports and latest news, with ESPN's timestamp and the time it was first seen. A report is saved again only when its timestamp or status changes. If ESPN is unavailable, the odds are still saved.

> [!WARNING]
> ESPN's feeds are unofficial and could change without notice. The news feed only goes back about a day, so gaps in collecting cannot be filled later.

## Roadmap

- [x] Collect NFL odds and flag sharp moves
- [x] Save timestamped injuries and news as evidence
- [ ] AI agent that looks for the cause and cites timestamped sources
- [ ] Test set of known moves that scores the agent's answers
- [ ] Deploy to AWS with Terraform
- [ ] College football, then the S&P 500

## Data

Odds come from [The Odds API](https://the-odds-api.com). Its terms do not allow republishing the raw data, so none is included here, and the tests use made-up data. Injuries and news come from ESPN and are not included either.

This project explains moves that already happened. **It does not give betting advice.**
