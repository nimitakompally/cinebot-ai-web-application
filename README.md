# CineBot

Movie picks for you, or one movie your whole group can agree on.

**Just me:** describe a mood and get three recommendations. CineBot remembers the conversation and learns from what you rate.

**Movie Night:** friends join a room from their own phones, privately say what they want, and swipe on the same shortlist. CineBot picks the movie that is fairest to everyone.

**On your own?** Choose "Try it with demo friends" in Movie Night. Two simulated friends join and vote, so you can see the whole flow.

## How it works

```
Browser (HTML/CSS/JS)
   | HTTP: chat, ratings, join, vote      ^ WebSocket: live room updates
   v                                      |
FastAPI -----------------------------------
   |-- llm.py       Groq LLM, output validated with Pydantic, retry + fallback model
   |-- tmdb.py      confirms each movie exists; adds poster, runtime, streaming
   |-- ranking.py   picks the group's movie from the votes (no AI involved)
   '-- database.py  SQLite: sessions, messages, ratings, rooms, members, votes
```

## Design decisions

- **The LLM suggests, code decides.** The model proposes movies. A deterministic, tested algorithm picks the winner, so the result can be explained.
- **Fairness over averages.** The score is `0.6 x lowest vote + 0.4 x average`, a blend with the "least misery" strategy from group recommender research. A movie nobody rejected always beats one somebody did.
- **Model output isn't trusted.** Malformed JSON is retried, and movies TMDB can't find are dropped.
- **One person can try a group feature.** Demo friends' votes are predicted in the same LLM call that picks the movies, then cast through the same voting and ranking code as real votes.
- **Votes and preferences stay private.** Other members see only who has finished and the final totals.

## Run it

```
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # add your Groq key, and optionally a TMDB token
python -m uvicorn cinebot:app --reload
```

Open http://127.0.0.1:8000. To play several real people, open the invite link in more tabs.

Tests: `python -m pytest`

## Limits

SQLite is a local file, so hosts without a persistent disk lose data on restart. Live connections are held in memory, so the app runs as a single process.

Movie data from [TMDB](https://www.themoviedb.org); streaming data from JustWatch. This product uses the TMDB API but is not endorsed or certified by TMDB.
