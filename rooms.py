"""Movie Night: a group agrees on one movie, each person on their own device.

How it fits together:
  - Actions (join, start, vote) are normal HTTP requests that change the database.
  - After each change, the server PUSHES the new state to everyone in the room
    over WebSockets, so all screens update without refreshing.
"""
import asyncio
import json
import random

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

import database as db
import llm
import ranking
import tmdb

router = APIRouter(prefix="/rooms")
MOVIES_TO_VOTE_ON = 6

# Simulated friends, so one person can try Movie Night alone. They are always
# labeled as demo friends on screen.
DEMO_FRIENDS = {
    "Maya": "Loves romances and musicals like La La Land. No horror or gore.",
    "Leo": "Loves heists and fast, funny action like Baby Driver. No slow dramas or anything over two hours.",
}
DEMO_PAUSE = (1.0, 2.5)     # seconds a demo friend "thinks" before each vote


class JoinRequest(BaseModel):
    name: str = Field(min_length=1, max_length=24, pattern=r"\S")
    taste: str = Field(min_length=1, max_length=400, pattern=r"\S")


class MemberRequest(BaseModel):
    member_id: str


class VoteRequest(MemberRequest):
    movie: int = Field(ge=0)
    vote: int = Field(ge=0, le=2)      # 0 = no, 1 = fine with it, 2 = love it


# ── Live connections ─────────────────────────────────────────────────────────

# room code -> list of (websocket, member_id). In memory, because an open
# connection can't be stored in a database.
connections: dict[str, list] = {}


def view_for(room, member_id):
    """What one person may see. Everyone's tastes and votes stay private."""
    total = len(room["movies"])
    me = next(m for m in room["members"] if m["id"] == member_id)
    view = {
        "code": room["code"],
        "status": room["status"],
        "movies": room["movies"],
        "is_host": bool(me["is_host"]),
        "my_votes": me["votes"],
        "members": [{"name": m["name"], "is_host": bool(m["is_host"]),
                     "is_demo": bool(m["is_demo"]),
                     "finished": total > 0 and len(m["votes"]) == total}
                    for m in room["members"]],
    }
    # Demo friends aren't real people, so showing their tastes and votes is fine
    # and helps explain the result. Real people's stay private.
    for shown, m in zip(view["members"], room["members"]):
        if m["is_demo"]:
            shown["taste"] = m["taste"]
            if room["status"] == "done":
                shown["votes"] = m["votes"]
    if room["status"] == "done":
        view["results"] = ranking.rank(finished_ballots(room))
    return view


def finished_ballots(room):
    count = len(room["movies"])
    return [[m["votes"][i] for i in range(count)]
            for m in room["members"] if len(m["votes"]) == count]


async def broadcast(code):
    """Send everyone in the room their own view of the latest state."""
    room = db.get_room(code)
    for connection in list(connections.get(code, [])):
        websocket, member_id = connection
        try:
            await websocket.send_json(view_for(room, member_id))
        except (WebSocketDisconnect, RuntimeError):
            pass     # they just left; the endpoint below cleans up


@router.websocket("/{code}/live")
async def live(websocket: WebSocket, code: str):
    await websocket.accept()
    # The first message says who this is. It isn't in the address, because
    # addresses end up in server logs.
    try:
        member_id = await websocket.receive_text()
    except WebSocketDisconnect:
        return
    room = db.get_room(code)
    if room is None or not any(m["id"] == member_id for m in room["members"]):
        await websocket.close(code=4404)
        return

    connection = (websocket, member_id)
    connections.setdefault(code, []).append(connection)
    try:
        await websocket.send_json(view_for(room, member_id))
        while True:
            await websocket.receive_text()   # waits here until they disconnect
    except WebSocketDisconnect:
        pass
    finally:
        connections[code].remove(connection)
        if not connections[code]:
            del connections[code]


# ── Picking the movies ───────────────────────────────────────────────────────

GROUP_PROMPT = """
You pick movies for a group that must watch ONE movie together.
Below is what each person said they want or refuse to watch.
Suggest 10 real, varied movies. Look for ones that bridge their tastes, and
respect every dealbreaker. Don't name or quote any person in a reason.

Respond only with JSON in this format:
{"reply": "", "movies": [{"title": "Movie Title", "year": 2020,
 "genre": "Genre", "reason": "One sentence on why it could work for this group"}]}
"""


DEMO_PROMPT = """
Some people have a name. For every movie, also predict how each named person
would vote, going only by their taste. Add this to each movie:
"demo_votes": {"Maya": 2, "Leo": 0}
2 = love it, 1 = fine with it, 0 = no. Be honest rather than polite: people with
different tastes should often disagree, and a dealbreaker is always 0.
"""


class GroupMovie(llm.Movie):
    demo_votes: dict[str, int] = {}


class GroupReply(llm.LLMReply):
    movies: list[GroupMovie] = []


def pick_movies(members):
    """Choose the shortlist. Demo friends' votes come from the same AI call,
    so a demo costs no extra requests."""
    people = [{"name": m["name"], "taste": m["taste"]} if m["is_demo"]
              else {"taste": m["taste"]} for m in members]
    has_demo = any(m["is_demo"] for m in members)
    answer = llm.ask([
        {"role": "system", "content": GROUP_PROMPT + (DEMO_PROMPT if has_demo else "")},
        {"role": "user", "content": json.dumps(people)},
    ], GroupReply)
    unique = {m["title"].lower(): m for m in tmdb.verify(answer.movies)}
    movies = list(unique.values())[:MOVIES_TO_VOTE_ON]
    if len(movies) < 3:
        raise llm.LLMError("CineBot couldn't find enough good options. Please try again.")
    return movies


# ── Voting ───────────────────────────────────────────────────────────────────

async def record_vote(code, member_id, movie, vote):
    """Save one vote, finish the room if it was the last, and update everyone."""
    db.save_vote(member_id, movie, vote)
    room = db.get_room(code)
    if len(finished_ballots(room)) == len(room["members"]):
        db.move_room(code, "voting", "done")
    await broadcast(code)


async def demo_friend_votes(code, member_id, votes):
    """One demo friend working through the movies at a human pace."""
    for movie, vote in enumerate(votes):
        await asyncio.sleep(random.uniform(*DEMO_PAUSE))
        if db.get_room(code)["status"] != "voting":
            return
        await record_vote(code, member_id, movie, vote)


# asyncio can drop a task nobody holds on to, so running ones are kept here.
demo_tasks = set()


def start_demo_friends(room, demo_votes):
    for member in room["members"]:
        if not member["is_demo"]:
            continue
        # A missing or odd prediction counts as "fine with it".
        votes = [v if (v := movie.get(member["name"])) in (0, 1, 2) else ranking.FINE
                 for movie in demo_votes]
        task = asyncio.create_task(demo_friend_votes(room["code"], member["id"], votes))
        demo_tasks.add(task)
        task.add_done_callback(demo_tasks.discard)


# ── Endpoints ────────────────────────────────────────────────────────────────

def load(code, member_id):
    """Get the room and this member, or stop with a 404."""
    room = db.get_room(code)
    member = next((m for m in room["members"] if m["id"] == member_id), None) if room else None
    if member is None:
        raise HTTPException(404, "You're not in that room.")
    return room, member


@router.post("")
async def create_room(request: JoinRequest):
    code = db.create_room()
    member_id = db.add_member(code, request.name.strip(), request.taste, is_host=True)
    return {"code": code, "member_id": member_id}


@router.post("/demo")
async def create_demo_room(request: JoinRequest):
    """A normal room that already has the demo friends in it."""
    seat = await create_room(request)
    for name, taste in DEMO_FRIENDS.items():
        db.add_member(seat["code"], name, taste, is_demo=True)
    return seat


@router.post("/{code}/join")
async def join_room(code: str, request: JoinRequest):
    code = code.upper()
    member_id = db.add_member(code, request.name.strip(), request.taste)
    if member_id is None:
        if db.get_room(code) is None:
            raise HTTPException(404, "No room has that code. Check it with your host.")
        raise HTTPException(409, "That room is full or has already started.")
    await broadcast(code)
    return {"code": code, "member_id": member_id}


@router.post("/{code}/start", status_code=204)
async def start(code: str, request: MemberRequest):
    room, member = load(code, request.member_id)
    if not member["is_host"]:
        raise HTTPException(403, "Only the host can start.")
    if len(room["members"]) < 2:
        raise HTTPException(409, "You need at least two people.")
    if not db.move_room(code, "lobby", "picking"):
        raise HTTPException(409, "This room has already started.")
    await broadcast(code)
    try:
        # Reload: someone may have joined just before the room locked.
        room = db.get_room(code)
        # The AI call is slow, so it runs in a thread. Otherwise it would
        # freeze the server for every other room.
        movies = await run_in_threadpool(pick_movies, room["members"])
    except Exception as error:
        db.move_room(code, "picking", "lobby")
        await broadcast(code)
        if isinstance(error, llm.LLMError):
            raise HTTPException(error.status, str(error))
        raise
    # Taken out of the movies so the predicted votes never reach a browser.
    demo_votes = [movie.pop("demo_votes", {}) for movie in movies]
    db.move_room(code, "picking", "voting", movies)
    await broadcast(code)
    start_demo_friends(room, demo_votes)


@router.post("/{code}/vote", status_code=204)
async def vote(code: str, request: VoteRequest):
    room, _ = load(code, request.member_id)
    if room["status"] != "voting" or request.movie >= len(room["movies"]):
        raise HTTPException(409, "Voting isn't open for that movie.")
    await record_vote(code, request.member_id, request.movie, request.vote)


@router.post("/{code}/finish", status_code=204)
async def finish(code: str, request: MemberRequest):
    """Lets the host end voting if someone wandered off."""
    room, member = load(code, request.member_id)
    if not member["is_host"]:
        raise HTTPException(403, "Only the host can end voting.")
    if len(finished_ballots(room)) < 2:
        raise HTTPException(409, "At least two people need to finish voting first.")
    db.move_room(code, "voting", "done")
    await broadcast(code)
