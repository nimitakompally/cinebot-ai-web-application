"""CineBot's server. Run it with:  python -m uvicorn cinebot:app --reload"""
import json
from datetime import date
from pathlib import Path
from typing import Optional

# Load the keys in .env before importing the files that read them.
from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import database as db
import llm
import rooms
import tmdb

app = FastAPI(title="CineBot")
db.init_db()
app.include_router(rooms.router)   # the Movie Night endpoints


# ── Shapes of the data coming in and going out ───────────────────────────────

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    # The first message has no session, so the server creates one.
    session_id: Optional[str] = None


class ChatResponse(BaseModel):
    reply: str
    movies: list[dict] = []
    session_id: str


class RatingRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    liked: bool


SYSTEM_PROMPT = """
You are CineBot, a movie recommendation assistant.
When a user describes their taste or mood, recommend 3 real movies.

Always respond in this exact JSON format:
{
  "reply": "A short friendly message to the user",
  "movies": [
    {"title": "Movie Title", "year": 2020, "genre": "Genre",
     "reason": "One sentence on why this matches what they said"}
  ]
}

Treat the conversation as one ongoing request. Everything the user asked for
earlier still applies unless they change it. For example, if they asked for
recent movies and then name old favorites, recommend RECENT movies with a
similar feel. Naming an old movie describes their taste, not the year they want.
"Recent" means the last 5 years unless they say otherwise.
Before answering, check every movie against all of their earlier requests, and
don't repeat movies you already recommended.

If the user asks about a movie you already recommended, or says something
unrelated to movies, set movies to [] and just answer in the reply field.
Always return valid JSON and nothing else.
"""


def build_messages(session_id, new_message):
    """Everything the AI needs: instructions, taste, history, new message.

    LLMs have no memory between calls, so we re-send this every time. History
    is capped at 20 messages to keep long chats fast.
    """
    # The AI doesn't know today's date, so "recent" means nothing without it.
    prompt = f"{SYSTEM_PROMPT}\nToday's date is {date.today()}."
    ratings = db.get_ratings(session_id)
    if ratings:
        liked = [title for title, yes in ratings.items() if yes]
        disliked = [title for title, yes in ratings.items() if not yes]
        prompt += (f"\nThis user liked: {json.dumps(liked)}"
                   f"\nThis user disliked: {json.dumps(disliked)}"
                   "\nLearn from these, and don't recommend any of them again.")

    messages = [{"role": "system", "content": prompt}]
    for msg in db.get_messages(session_id, limit=20):
        content = msg["content"]
        if msg["role"] == "assistant":
            # Include the movies so "tell me about the second one" works.
            movies = [{k: m.get(k) for k in ("title", "year", "genre", "reason")}
                      for m in msg["movies"]]
            content = json.dumps({"reply": content, "movies": movies})
        messages.append({"role": msg["role"], "content": content})
    messages.append({"role": "user", "content": new_message})
    return messages


# ── Endpoints ────────────────────────────────────────────────────────────────

@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    session_id = db.get_or_create_session(request.session_id)
    try:
        answer = llm.ask(build_messages(session_id, request.message))
    except llm.LLMError as error:
        raise HTTPException(error.status, str(error))
    movies = tmdb.verify(answer.movies)
    # Saved only after everything worked, so a failure leaves no half exchange.
    db.save_exchange(session_id, request.message, answer.reply, movies)
    return ChatResponse(reply=answer.reply, movies=movies, session_id=session_id)


@app.get("/sessions/{session_id}")
def get_session(session_id: str):
    """Lets the page bring back an earlier chat after a refresh."""
    return {"messages": db.get_messages(session_id),
            "ratings": db.get_ratings(session_id)}


@app.put("/sessions/{session_id}/ratings", status_code=204)
def rate_movie(session_id: str, request: RatingRequest):
    if not db.session_exists(session_id):
        raise HTTPException(404, "That chat no longer exists.")
    db.save_rating(session_id, request.title, request.liked)


@app.get("/health")
def health():
    return {"status": "ok"}


# The frontend. This must stay last: "/" matches every address that the
# endpoints above didn't. Only the static folder is public, never .env or the DB.
app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True))
