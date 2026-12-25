"""Everything that touches SQLite lives here, so the endpoints never write SQL.

SQLite is a full SQL database stored in one file (cinebot.db). Python ships
with it, so there is no server to install.
"""
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager

# "IF NOT EXISTS" makes this safe to run every time the server starts.
SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- One row per chat message. session_id links each message to its conversation.
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content    TEXT NOT NULL,
    movies     TEXT NOT NULL DEFAULT '[]',   -- JSON list of recommended movies
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- An index lets SQLite jump to one session's messages instead of scanning all.
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

-- One verdict per movie per session; rating it again replaces the old verdict.
CREATE TABLE IF NOT EXISTS ratings (
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    liked      INTEGER NOT NULL,
    PRIMARY KEY (session_id, title)
);

-- TMDB answers, kept for a week so repeat movies don't need another lookup.
CREATE TABLE IF NOT EXISTS movie_cache (
    key       TEXT PRIMARY KEY,
    details   TEXT NOT NULL,
    cached_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


@contextmanager
def connect():
    """Open a connection, save (commit) if all went well, undo (rollback) if not."""
    conn = sqlite3.connect(os.environ.get("CINEBOT_DB", "cinebot.db"))
    conn.row_factory = sqlite3.Row            # lets us write row["content"]
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite leaves this off by default
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init_db():
    with connect() as conn:
        conn.executescript(SCHEMA)


# ── Chat sessions ────────────────────────────────────────────────────────────

def get_or_create_session(session_id=None):
    """Return the given session if it exists, otherwise start a new one."""
    with connect() as conn:
        if session_id:
            # The ? placeholder keeps user input separate from the SQL itself,
            # which is what prevents SQL injection.
            row = conn.execute(
                "SELECT id FROM sessions WHERE id = ?", (session_id,)).fetchone()
            if row:
                return row["id"]
        new_id = str(uuid.uuid4())
        conn.execute("INSERT INTO sessions (id) VALUES (?)", (new_id,))
        return new_id


def session_exists(session_id):
    with connect() as conn:
        return conn.execute("SELECT 1 FROM sessions WHERE id = ?",
                            (session_id,)).fetchone() is not None


def save_exchange(session_id, user_message, reply, movies):
    """Save the user's message and CineBot's answer together: both or neither."""
    with connect() as conn:
        conn.execute(
            "INSERT INTO messages (session_id, role, content) VALUES (?, 'user', ?)",
            (session_id, user_message))
        conn.execute(
            "INSERT INTO messages (session_id, role, content, movies) "
            "VALUES (?, 'assistant', ?, ?)",
            (session_id, reply, json.dumps(movies)))


def get_messages(session_id, limit=100):
    """The newest `limit` messages, returned oldest first."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content, movies FROM messages "
            "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit)).fetchall()
    return [{"role": r["role"], "content": r["content"],
             "movies": json.loads(r["movies"])} for r in reversed(rows)]


# ── Ratings ──────────────────────────────────────────────────────────────────

def save_rating(session_id, title, liked):
    with connect() as conn:
        conn.execute(
            "INSERT INTO ratings (session_id, title, liked) VALUES (?, ?, ?) "
            "ON CONFLICT (session_id, title) DO UPDATE SET liked = excluded.liked",
            (session_id, title, int(liked)))


def get_ratings(session_id):
    """Return {title: True/False} for everything this session has rated."""
    with connect() as conn:
        rows = conn.execute("SELECT title, liked FROM ratings WHERE session_id = ?",
                            (session_id,)).fetchall()
    return {r["title"]: bool(r["liked"]) for r in rows}


# ── TMDB cache ───────────────────────────────────────────────────────────────

def get_cached_movie(key):
    with connect() as conn:
        row = conn.execute(
            "SELECT details FROM movie_cache "
            "WHERE key = ? AND cached_at > datetime('now', '-7 days')", (key,)).fetchone()
    return json.loads(row["details"]) if row else None


def cache_movie(key, details):
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO movie_cache (key, details) VALUES (?, ?)",
                     (key, json.dumps(details)))
