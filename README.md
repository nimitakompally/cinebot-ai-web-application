# CineBot

**Get a movie pick for yourself, or one your whole group can agree on.**

CineBot is a full-stack LLM application. You can chat with it for recommendations, or start a Movie Night: everyone votes privately from their own device, and a fairness algorithm picks the winner.

**Built with** Python, FastAPI, WebSockets, SQLite, Pydantic, the Groq LLM API, the TMDB API and vanilla JavaScript.

## Features

**Just me**
- Describe a mood and get three picks, each with a poster, rating, runtime, trailer and where to stream, rent or buy it.
- Conversations are saved, so a refresh doesn't lose them and earlier requests still count.
- "Loved it" and "Not for me" shape the next recommendations.

**Movie Night**
- Up to 8 people join with a link or a 5-character code.
- Everyone privately says what they want and what's a dealbreaker.
- The group swipes on the same shortlist, and every screen updates live.
- The winner is the movie that's fairest to everyone, not just the most popular.

**On your own?** Choose **Try it with demo friends**. Two simulated friends join and vote, so one person can see the whole flow.

## How it works

```
Browser (HTML, CSS, JavaScript)
   |                              ^
   | HTTP: chat, rate, join,      | WebSocket: the room's new
   | start, vote                  | state after every change
   v                              |
FastAPI
   |-- cinebot.py    chat, ratings, serves the frontend
   |-- rooms.py      Movie Night: rooms, live updates, voting, demo friends
   |-- llm.py        LLM calls: validation, retry, backup model
   |-- tmdb.py       checks that movies exist; posters and where to watch
   |-- ranking.py    picks the group's movie from the votes
   '-- database.py   all SQLite access
```

## Design decisions

- **The LLM suggests, code decides.** The model proposes movies, but a tested algorithm picks the winner, so the result can be explained and repeated.
- **Fairness over averages.** Each movie scores `0.6 x lowest vote + 0.4 x average vote`, which builds on the "least misery" idea from group recommender research. A movie nobody rejected always beats one somebody did. The tests check this for every possible pair of vote patterns in groups of 2 to 5.
- **Model output isn't trusted.** Replies are validated with Pydantic and retried if malformed. When a TMDB token is set, movies TMDB can't find are dropped.
- **Race conditions are handled in SQL.** Joining a room and starting it are single conditional statements, so two people can't take the last seat and a double click can't call the LLM twice.
- **Votes stay private.** Real members' tastes and votes are never sent to other browsers. Only totals are shown.
- **Demo friends use the real path.** Their votes are predicted in the same LLM call that picks the movies, then cast through the same code as everyone else's.

## Run it locally

You need Python 3.10 or newer and a free [Groq API key](https://console.groq.com/keys).

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # then paste your keys into .env
python -m uvicorn cinebot:app --reload
```

Open http://127.0.0.1:8000.

A [TMDB token](https://www.themoviedb.org/settings/api) is optional. Without it, cards have no posters or streaming info, and movies aren't checked. Use the long "API Read Access Token".

## Tests

```bash
python -m pytest
```

The 15 tests replace the LLM and TMDB with fakes, so they're free and don't need keys. They cover ranking, retries, chat memory, privacy, database upgrades and a full Movie Night over WebSockets.

## Known limits

- SQLite is a local file, so hosts without a persistent disk lose data on restart. Postgres would be the next step.
- Live connections are held in memory, so the app runs as one process. Running several would need something like Redis to share updates.
- The LLM only knows movies from its training data, so it can miss new releases.

## Credits

Movie data from [TMDB](https://www.themoviedb.org) and streaming data from [JustWatch](https://www.justwatch.com). This product uses the TMDB API but is not endorsed or certified by TMDB.
