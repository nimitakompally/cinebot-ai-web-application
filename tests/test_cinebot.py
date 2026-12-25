"""Run with:  python -m pytest
The AI is replaced with a fake, so tests are free and give the same answer every time."""
import os
import sys
import tempfile
from datetime import date
from itertools import product
from pathlib import Path

os.environ["CINEBOT_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["TMDB_TOKEN"] = ""
os.environ["GROQ_API_KEY"] = "test"
sys.path.insert(0, str(Path(__file__).parent.parent))

import httpx
import openai
import pytest
from fastapi.testclient import TestClient

import cinebot
import database as db
import llm
import tmdb
from ranking import FINE, LOVE, NO, rank

client = TestClient(cinebot.app)
MOVIES = [llm.Movie(title=f"Movie {n}", year=2000 + n) for n in range(3)]


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch):
    calls = []

    def ask(messages, schema=None):
        calls.append(messages)
        return llm.LLMReply(reply="Try these", movies=MOVIES)

    monkeypatch.setattr(llm, "ask", ask)
    return calls


# ── Ranking ──────────────────────────────────────────────────────────────────

def test_fair_pick_beats_the_favorite_of_the_majority():
    # Movie 0: two love it, one refuses. Movie 1: everyone is fine with it.
    # An average would choose movie 0.
    results = rank([[LOVE, FINE], [LOVE, FINE], [NO, FINE]])
    assert results[0]["movie"] == 1


def test_a_movie_with_a_no_never_beats_one_without():
    for people in range(2, 6):
        for a, b in product(product([NO, FINE, LOVE], repeat=people), repeat=2):
            if NO in a and NO not in b:
                assert rank(list(zip(a, b)))[0]["movie"] == 1


# ── Chat ─────────────────────────────────────────────────────────────────────

def test_history_comes_from_the_database_and_sessions_stay_separate(fake_ai):
    first = client.post("/chat", json={"message": "sci-fi"}).json()
    client.post("/chat", json={"message": "more", "session_id": first["session_id"]})
    assert [m["role"] for m in fake_ai[1]] == ["system", "user", "assistant", "user"]
    assert "Movie 1" in fake_ai[1][2]["content"]
    client.post("/chat", json={"message": "someone else"})
    assert len(fake_ai[2]) == 2


def test_ai_is_told_the_date_and_to_keep_earlier_requests(fake_ai):
    client.post("/chat", json={"message": "recent rom-coms"})
    prompt = fake_ai[0][0]["content"]
    assert str(date.today()) in prompt and "still applies" in prompt


def test_rejected_tmdb_token_still_returns_movies(monkeypatch, capsys):
    monkeypatch.setenv("TMDB_TOKEN", "wrong")
    monkeypatch.setattr(tmdb.httpx, "get", lambda url, **_: httpx.Response(
        401, request=httpx.Request("GET", url)))
    assert tmdb.verify([llm.Movie(title="Moon", year=2009)])[0]["title"] == "Moon"
    assert "rejected the token" in capsys.readouterr().out


def test_ratings_reach_the_ai(fake_ai):
    sid = client.post("/chat", json={"message": "hi"}).json()["session_id"]
    for liked in (True, False):       # changing your mind replaces the rating
        client.put(f"/sessions/{sid}/ratings", json={"title": "Cats", "liked": liked})
    client.post("/chat", json={"message": "more", "session_id": sid})
    assert 'disliked: ["Cats"]' in fake_ai[-1][0]["content"]


def test_private_files_are_not_served():
    for path in ("/.env", "/cinebot.db", "/cinebot.py", "/../cinebot.py"):
        assert client.get(path).status_code == 404


# ── AI output and TMDB ───────────────────────────────────────────────────────

def test_malformed_answers_are_retried_and_busy_models_are_skipped(monkeypatch):
    monkeypatch.undo()                # use the real llm.ask with a fake client
    seen = []
    busy = openai.RateLimitError(
        "busy", response=httpx.Response(429, request=httpx.Request("POST", "http://x")), body=None)
    outcomes = [busy, "not json", '{"reply": "ok", "movies": [{"title": "Moon"}]}']

    def create(model, **_):
        seen.append(model)
        outcome = outcomes[len(seen) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        message = type("M", (), {"content": outcome})
        return type("R", (), {"choices": [type("C", (), {"message": message})]})

    monkeypatch.setattr(llm.client.chat.completions, "create", create)
    monkeypatch.setattr(llm, "MODELS", ["a", "b"])
    assert llm.ask([]).movies[0].title == "Moon"
    assert seen == ["a", "b", "b"]


def test_invented_movies_are_dropped(monkeypatch):
    monkeypatch.setenv("TMDB_TOKEN", "test")

    def fake_get(path, **params):
        if path == "/search/movie":
            return {"results": [{"id": 1, "title": "Moon", "release_date": "2009-06-12"}]}
        return {"title": "Moon", "release_date": "2009-06-12", "poster_path": "/m.jpg",
                "vote_average": 7.6, "runtime": 97}

    monkeypatch.setattr(tmdb, "_get", fake_get)
    found = tmdb.verify([llm.Movie(title="Moon", year=2009),
                         llm.Movie(title="The Lunar Accountant", year=2009),
                         llm.Movie(title="Moon", year=1950)])
    assert [m["title"] for m in found] == ["Moon"]
    assert found[0]["poster"].endswith("/m.jpg")


def test_where_to_watch_prefers_streaming_and_skips_repeats():
    def offers(**groups):
        return {"watch/providers": {"results": {tmdb.REGION: {
            kind: [{"provider_name": n, "logo_path": "/x.jpg"} for n in names]
            for kind, names in groups.items()}}}}

    both = tmdb._where_to_watch(offers(
        flatrate=["Netflix", "Netflix Standard with Ads", "Hulu"], rent=["Apple TV"]))
    assert both["how"] == "Stream"
    assert [s["name"] for s in both["services"]] == ["Netflix", "Hulu"]
    assert tmdb._where_to_watch(offers(rent=["Apple TV"]))["how"] == "Rent or buy"
    assert tmdb._where_to_watch({})["services"] == []


# ── Movie Night ──────────────────────────────────────────────────────────────

def test_full_movie_night():
    host = client.post("/rooms", json={"name": "Nimi", "taste": "secret-taste"}).json()
    url = f"/rooms/{host['code']}"
    guest = client.post(f"{url}/join", json={"name": "Sam", "taste": "no horror"}).json()

    assert client.post(f"{url}/start", json={"member_id": guest["member_id"]}).status_code == 403
    with client.websocket_connect(f"{url}/live") as ws:
        ws.send_text(guest["member_id"])
        assert ws.receive_json()["status"] == "lobby"
        assert client.post(f"{url}/start", json={"member_id": host["member_id"]}).status_code == 204
        assert ws.receive_json()["status"] == "picking"
        state = ws.receive_json()
        assert state["status"] == "voting"
        assert "secret-taste" not in str(state) and host["member_id"] not in str(state)

        for person, votes in ((host, [LOVE, FINE, NO]), (guest, [NO, FINE, NO])):
            for movie, vote in enumerate(votes):
                sent = client.post(f"{url}/vote", json={
                    "member_id": person["member_id"], "movie": movie, "vote": vote})
                assert sent.status_code == 204
                state = ws.receive_json()
    assert state["status"] == "done"
    assert state["results"][0]["movie"] == 1
    # Too late to join or start again.
    assert client.post(f"{url}/join", json={"name": "Late", "taste": "x"}).status_code == 409
    assert client.post(f"{url}/start", json={"member_id": host["member_id"]}).status_code == 409


def test_a_failed_ai_call_reopens_the_lobby(monkeypatch):
    def fail(*_):
        raise llm.LLMError("busy", 429)
    monkeypatch.setattr(llm, "ask", fail)
    host = client.post("/rooms", json={"name": "A", "taste": "x"}).json()
    client.post(f"/rooms/{host['code']}/join", json={"name": "B", "taste": "y"})
    sent = client.post(f"/rooms/{host['code']}/start", json={"member_id": host["member_id"]})
    assert sent.status_code == 429
    assert db.get_room(host["code"])["status"] == "lobby"


def test_demo_friends_vote_by_themselves(monkeypatch):
    calls = []

    def ask(messages, schema):
        calls.append(messages)
        # Leo's vote on movie 1 is missing, so it should count as "fine".
        votes = [{"Maya": LOVE, "Leo": NO}, {"Maya": FINE}, {"Maya": NO, "Leo": 7}]
        return schema.model_validate({"reply": "", "movies": [
            {"title": f"Movie {n}", "demo_votes": v} for n, v in enumerate(votes)]})

    monkeypatch.setattr(llm, "ask", ask)
    monkeypatch.setattr("rooms.DEMO_PAUSE", (0, 0))
    with TestClient(cinebot.app) as live:      # keeps background tasks running
        seat = live.post("/rooms/demo", json={"name": "Nimi", "taste": "comedy"}).json()
        url = f"/rooms/{seat['code']}"
        with live.websocket_connect(f"{url}/live") as ws:
            ws.send_text(seat["member_id"])
            lobby = ws.receive_json()
            assert [m["is_demo"] for m in lobby["members"]] == [False, True, True]
            live.post(f"{url}/start", json={"member_id": seat["member_id"]})
            for movie, vote in enumerate([LOVE, FINE, LOVE]):
                live.post(f"{url}/vote", json={
                    "member_id": seat["member_id"], "movie": movie, "vote": vote})
            state = ws.receive_json()
            while state["status"] != "done":
                assert "demo_votes" not in str(state)
                assert not any("votes" in m for m in state["members"])
                state = ws.receive_json()
    assert state["results"][0] == {"movie": 1, "score": 50, "loves": 0, "fine": 3, "noes": 0}
    assert len(calls) == 1
    # Demo friends explain themselves; the real person's taste stays private.
    you, maya, leo = state["members"]
    assert "taste" not in you and "votes" not in you
    assert "La La Land" in maya["taste"] and leo["votes"]["0"] == NO


def test_databases_from_before_demo_friends_are_upgraded(monkeypatch, tmp_path):
    monkeypatch.setenv("CINEBOT_DB", str(tmp_path / "old.db"))
    with db.connect() as conn:
        conn.execute("CREATE TABLE members (id TEXT PRIMARY KEY, room_code TEXT NOT NULL, "
                     "name TEXT NOT NULL, taste TEXT NOT NULL, is_host INTEGER NOT NULL DEFAULT 0)")
    db.init_db()
    db.init_db()      # running it twice must be safe
    assert db.add_member(db.create_room(), "Maya", "musicals", is_demo=True)


def test_rooms_hold_eight():
    host = client.post("/rooms", json={"name": "A", "taste": "x"}).json()
    codes = [client.post(f"/rooms/{host['code']}/join", json={"name": "B", "taste": "y"}).status_code
             for _ in range(8)]
    assert codes == [200] * 7 + [409]
