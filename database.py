"""Everything that touches SQLite lives here, so the endpoints never write SQL.

SQLite is a full SQL database stored in one file (cinebot.db). Python ships
with it, so there is no server to install.
"""
import json
import os
import secrets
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

-- Movie Night. status moves lobby -> picking -> voting -> done.
CREATE TABLE IF NOT EXISTS rooms (
    code       TEXT PRIMARY KEY,
    status     TEXT NOT NULL DEFAULT 'lobby',
    movies     TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- A member's id is random and only their own browser knows it, so it doubles
-- as their password for the room.
CREATE TABLE IF NOT EXISTS members (
    id        TEXT PRIMARY KEY,
    room_code TEXT NOT NULL REFERENCES rooms(code) ON DELETE CASCADE,
    name      TEXT NOT NULL,
    taste     TEXT NOT NULL,
    is_host   INTEGER NOT NULL DEFAULT 0,
    is_demo   INTEGER NOT NULL DEFAULT 0   -- 1 = a simulated demo friend
);

CREATE TABLE IF NOT EXISTS votes (
    member_id TEXT NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    movie     INTEGER NOT NULL,           -- position in the room's movie list
    vote      INTEGER NOT NULL CHECK (vote IN (0, 1, 2)),
    PRIMARY KEY (member_id, movie)        -- one vote per person per movie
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
        # CREATE TABLE IF NOT EXISTS won't change a table that already exists,
        # so databases made before demo friends need the new column added.
        columns = [c["name"] for c in conn.execute("PRAGMA table_info(members)")]
        if "is_demo" not in columns:
            conn.execute("ALTER TABLE members ADD COLUMN is_demo INTEGER NOT NULL DEFAULT 0")
        # If the server stopped while picking movies, let the host try again.
        conn.execute("UPDATE rooms SET status = 'lobby' WHERE status = 'picking'")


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


# ── Movie Night rooms ────────────────────────────────────────────────────────

MAX_MEMBERS = 8
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # no I, L, O, 0 or 1 to misread


def create_room():
    with connect() as conn:
        while True:
            code = "".join(secrets.choice(CODE_LETTERS) for _ in range(5))
            added = conn.execute("INSERT OR IGNORE INTO rooms (code) VALUES (?)", (code,))
            if added.rowcount:      # 0 means that code was already taken
                return code


def add_member(code, name, taste, is_host=False, is_demo=False):
    """Join a room that is still in the lobby. Returns the member id, or None."""
    member_id = str(uuid.uuid4())
    with connect() as conn:
        # Checking and inserting in ONE statement means two people joining at
        # the same moment can't both take the last seat.
        added = conn.execute(
            "INSERT INTO members (id, room_code, name, taste, is_host, is_demo) "
            "SELECT ?, code, ?, ?, ?, ? FROM rooms WHERE code = ? AND status = 'lobby' "
            "AND (SELECT COUNT(*) FROM members WHERE room_code = rooms.code) < ?",
            (member_id, name, taste, int(is_host), int(is_demo), code, MAX_MEMBERS))
        return member_id if added.rowcount else None


def get_room(code):
    """The room, its members and everyone's votes, or None."""
    with connect() as conn:
        room = conn.execute("SELECT * FROM rooms WHERE code = ?", (code,)).fetchone()
        if room is None:
            return None
        members = [dict(m, votes={}) for m in conn.execute(
            "SELECT * FROM members WHERE room_code = ? ORDER BY rowid", (code,))]
        by_id = {m["id"]: m for m in members}
        for v in conn.execute(
                "SELECT v.* FROM votes v JOIN members m ON m.id = v.member_id "
                "WHERE m.room_code = ?", (code,)):
            by_id[v["member_id"]]["votes"][v["movie"]] = v["vote"]
    return {"code": code, "status": room["status"],
            "movies": json.loads(room["movies"]), "members": members}


def move_room(code, old_status, new_status, movies=None):
    """Change a room's status, but only if it is still in old_status.

    Returns False if someone else got there first, so a double click on
    "Start" can't call the AI twice.
    """
    with connect() as conn:
        changed = conn.execute(
            "UPDATE rooms SET status = ?, movies = COALESCE(?, movies) "
            "WHERE code = ? AND status = ?",
            (new_status, json.dumps(movies) if movies else None, code, old_status))
        return changed.rowcount == 1


def save_vote(member_id, movie, vote):
    with connect() as conn:
        conn.execute(
            "INSERT INTO votes (member_id, movie, vote) VALUES (?, ?, ?) "
            "ON CONFLICT (member_id, movie) DO UPDATE SET vote = excluded.vote",
            (member_id, movie, vote))
