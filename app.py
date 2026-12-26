"""SmartChat study assistant server.

Security model:
- Passwords hashed with scrypt (werkzeug), never stored or logged in plaintext.
- Server-side sessions in a signed HttpOnly SameSite=Lax cookie.
- All state-changing endpoints require a per-session CSRF token header.
- Parameterized SQL everywhere; uploads whitelisted by extension and size,
  stored under random names and deleted after text extraction.
- Login attempts throttled per username+IP.
- Personal chat history is readable only by its owner; the general assistant
  is open to any visitor (guest session), per the product requirement.
"""

import json
import os
import re
import secrets
import sqlite3
import time

from flask import Flask, g, jsonify, request, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash

import generator

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "app.db")
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md"}

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES + 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_NAME"] = "smartchat_session"


def _secret_key():
    key_file = os.path.join(DATA_DIR, "secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as fh:
            return fh.read().strip()
    key = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


app.secret_key = _secret_key()

LOGIN_ATTEMPTS = {}  # key -> (count, window_start)


# --------------------------------------------------------------------- db

def db():
    if "db" not in g:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        g.db = conn
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        pw_hash TEXT NOT NULL,
        created_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS chats (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_key TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT 'New chat',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'text',
        content TEXT NOT NULL,
        created_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
        filename TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_key TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_chats_owner ON chats(owner_key);
    CREATE INDEX IF NOT EXISTS idx_messages_chat ON messages(chat_id);
    CREATE INDEX IF NOT EXISTS idx_memories_owner ON memories(owner_key);
    """)
    conn.commit()
    conn.close()


init_db()


# ---------------------------------------------------------------- helpers

def now():
    return int(time.time())


def owner_key():
    """Personal chats are keyed to the logged-in user; assistant chats to the
    anonymous browser session, so every visitor can use the shared assistant."""
    if g.user:
        return "user:" + g.user["username"]
    return "anon:" + session["sid"]


def get_json_body():
    try:
        data = request.get_json(force=False, silent=True)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


@app.before_request
def setup_session():
    g.user = None
    if "sid" in session:
        session.modified = True  # refresh cookie lifetime
    else:
        session["sid"] = secrets.token_hex(16)
    session["csrf"] = session.get("csrf") or secrets.token_hex(16)
    username = session.get("user")
    if username:
        row = db().execute("SELECT id, username FROM users WHERE username = ?", (username,)).fetchone()
        if row:
            g.user = dict(row)


def require_csrf():
    if request.headers.get("X-CSRF-Token") != session.get("csrf"):
        return False
    return True


def chat_owned(chat_id):
    row = db().execute(
        "SELECT id, owner_key, title FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if row is None or row["owner_key"] != owner_key():
        return None
    return row


def ensure_chat(chat_id=None):
    if chat_id:
        row = chat_owned(chat_id)
        if row:
            return row["id"]
    cur = db().execute(
        "INSERT INTO chats (owner_key, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
        (owner_key(), "New chat", now(), now()))
    db().commit()
    return cur.lastrowid


def chat_messages(chat_id):
    rows = db().execute(
        "SELECT id, role, kind, content, created_at FROM messages WHERE chat_id = ? ORDER BY id",
        (chat_id,)).fetchall()
    return [dict(r) for r in rows]


def chat_doc_text(chat_id):
    rows = db().execute(
        "SELECT filename, text FROM documents WHERE chat_id = ? ORDER BY id", (chat_id,)).fetchall()
    docs = [dict(r) for r in rows]
    text = "\n\n".join(r["text"] for r in rows)
    return docs, text


def chat_context(chat_id):
    """Everything the generators are allowed to see: uploaded documents plus
    the conversation transcript (so 'based on what we discussed' works)."""
    _docs, doc_text = chat_doc_text(chat_id)
    msgs = chat_messages(chat_id)
    transcript = "\n".join(
        f"{m['role']}: {m['content']}" for m in msgs if m["kind"] == "text")
    parts = [p for p in (doc_text, transcript) if p and p.strip()]
    return "\n\n".join(parts)


REMEMBER_RE = re.compile(r"^\s*(?:hey|hi|please)?[, ]*\s*remember(?: that)?[:,]?\s+(.+?)\s*$",
                         re.IGNORECASE)


def maybe_store_memory(text):
    """Explicit 'remember that ...' statements are kept for the owner account
    and injected into every later answer, across chats."""
    m = REMEMBER_RE.match(text)
    if not m:
        return None
    fact = m.group(1).strip()[:500]
    if len(fact) < 3:
        return None
    conn = db()
    conn.execute("INSERT INTO memories (owner_key, text, created_at) VALUES (?, ?, ?)",
                 (owner_key(), fact, now()))
    conn.commit()
    return fact


def build_memory_context(chat_id):
    """Cross-chat memory: stored facts plus the owner's other text conversations.
    Scoped to owner_key, so guest sessions and user accounts never mix."""
    parts = []
    mem_rows = db().execute(
        "SELECT text FROM memories WHERE owner_key = ? ORDER BY id DESC LIMIT 200",
        (owner_key(),)).fetchall()
    if mem_rows:
        parts.append("MEMORIES:\n" + "\n".join("- " + r["text"] for r in mem_rows))
    rows = db().execute(
        "SELECT m.role, m.content FROM messages m JOIN chats c ON c.id = m.chat_id "
        "WHERE c.owner_key = ? AND m.chat_id <> ? AND m.kind = 'text' "
        "ORDER BY m.id DESC LIMIT 400",
        (owner_key(), chat_id)).fetchall()
    lines = [f"{r['role']}: {r['content']}" for r in reversed(rows)]
    if lines:
        parts.append("PAST CONVERSATIONS:\n" + "\n".join(lines)[:60000])
    return "\n\n".join(parts)


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("Content-Security-Policy",
                            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


# ------------------------------------------------------------------ routes

@app.route("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route("/api/session")
def session_info():
    return jsonify({
        "user": {"username": g.user["username"]} if g.user else None,
        "csrf": session["csrf"],
        "llm": generator.llm_enabled(),
    })


@app.route("/api/register", methods=["POST"])
def register():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    body = get_json_body() or {}
    username = str(body.get("username", "")).strip()
    password = str(body.get("password", ""))
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,24}", username):
        return jsonify({"error": "Username must be 3-24 characters (letters, digits, _ . -)."}), 400
    if len(password) < 8:
        return jsonify({"error": "Password must be at least 8 characters."}), 400
    conn = db()
    try:
        conn.execute("INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
                     (username, generate_password_hash(password), now()))
        conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "That username is already taken."}), 409
    session["user"] = username
    return jsonify({"user": {"username": username}})


@app.route("/api/login", methods=["POST"])
def login():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    body = get_json_body() or {}
    username = str(body.get("username", "")).strip().lower()
    password = str(body.get("password", ""))

    key = f"{username}|{request.remote_addr}"
    rec = LOGIN_ATTEMPTS.get(key)
    if rec and rec[0] >= 5 and time.time() - rec[1] < 900:
        return jsonify({"error": "Too many failed attempts. Try again in 15 minutes."}), 429
    if rec and time.time() - rec[1] >= 900:
        LOGIN_ATTEMPTS.pop(key, None)

    row = db().execute("SELECT username, pw_hash FROM users WHERE lower(username) = ?",
                       (username,)).fetchone()
    if row and check_password_hash(row["pw_hash"], password):
        LOGIN_ATTEMPTS.pop(key, None)
        session["user"] = row["username"]
        session["csrf"] = secrets.token_hex(16)  # rotate token on privilege change
        return jsonify({"user": {"username": row["username"]}})
    count = 1 if not rec else rec[0] + 1
    LOGIN_ATTEMPTS[key] = (count, rec[1] if rec else time.time())
    return jsonify({"error": "Invalid username or password."}), 401


@app.route("/api/logout", methods=["POST"])
def logout():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    session.pop("user", None)
    session["csrf"] = secrets.token_hex(16)
    return jsonify({"user": None})


@app.route("/api/chats")
def list_chats():
    rows = db().execute(
        "SELECT id, title, updated_at FROM chats WHERE owner_key = ? ORDER BY updated_at DESC LIMIT 100",
        (owner_key(),)).fetchall()
    return jsonify({"chats": [dict(r) for r in rows]})


@app.route("/api/chats", methods=["POST"])
def new_chat():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    chat_id = ensure_chat(None)
    return jsonify({"chat_id": chat_id, "messages": []})


@app.route("/api/chats/<int:chat_id>", methods=["DELETE"])
def delete_chat(chat_id):
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    if not chat_owned(chat_id):
        return jsonify({"error": "Not found."}), 404
    conn = db()
    conn.execute("DELETE FROM documents WHERE chat_id = ?", (chat_id,))
    conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
    conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))
    conn.commit()
    return jsonify({"ok": True})


@app.route("/api/chats/<int:chat_id>/messages")
def get_messages(chat_id):
    if not chat_owned(chat_id):
        return jsonify({"error": "Not found."}), 404
    docs, _ = chat_doc_text(chat_id)
    return jsonify({"messages": chat_messages(chat_id), "documents": docs})


@app.route("/api/chat", methods=["POST"])
def send_message():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    body = get_json_body() or {}
    text = str(body.get("message", "")).strip()[:8000]
    if not text:
        return jsonify({"error": "Message is empty."}), 400
    chat_id = ensure_chat(body.get("chat_id"))
    _docs, doc_text = chat_doc_text(chat_id)
    history = [{"role": m["role"], "content": m["content"]}
               for m in chat_messages(chat_id) if m["kind"] == "text"]
    stored_fact = maybe_store_memory(text)
    memory_text = build_memory_context(chat_id)
    conn = db()
    conn.execute("INSERT INTO messages (chat_id, role, kind, content, created_at) VALUES (?, ?, ?, ?, ?)",
                 (chat_id, "user", "text", text, now()))
    reply = generator.chat_reply(text, doc_text, history, memory_text)
    if stored_fact:
        reply = ("Got it — I'll remember that for all your future chats.\n\n" + reply)
    conn.execute("INSERT INTO messages (chat_id, role, kind, content, created_at) VALUES (?, ?, ?, ?, ?)",
                 (chat_id, "assistant", "text", reply, now()))
    title_row = conn.execute("SELECT title FROM chats WHERE id = ?", (chat_id,)).fetchone()
    if title_row and title_row["title"] in ("New chat", ""):
        conn.execute("UPDATE chats SET title = ?, updated_at = ? WHERE id = ?",
                     (text[:48] + ("..." if len(text) > 48 else ""), now(), chat_id))
    else:
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now(), chat_id))
    conn.commit()
    return jsonify({
        "chat_id": chat_id,
        "user_message": {"role": "user", "kind": "text", "content": text},
        "reply": {"role": "assistant", "kind": "text", "content": reply},
    })


@app.route("/api/upload", methods=["POST"])
def upload():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify({"error": "No file received."}), 400
    filename = os.path.basename(file.filename)
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"error": "Only PDF, TXT and MD files are allowed."}), 400
    chat_id = ensure_chat(request.form.get("chat_id", type=int))
    safe_name = f"{secrets.token_hex(8)}{ext}"
    dest = os.path.join(UPLOAD_DIR, safe_name)
    try:
        file.save(dest)
        if os.path.getsize(dest) > MAX_UPLOAD_BYTES:
            return jsonify({"error": "File is larger than 10 MB."}), 413
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(dest)
            if reader.is_encrypted:
                return jsonify({"error": "That PDF is password-protected."}), 400
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:200])
        else:
            with open(dest, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read(MAX_UPLOAD_BYTES)
    except Exception:
        return jsonify({"error": "Could not read that file."}), 400
    finally:
        try:
            os.remove(dest)
        except OSError:
            pass
    text = text.strip()[:400000]
    if len(text) < 40:
        return jsonify({"error": "No extractable text found in that file (scanned images are not supported)."}), 400
    conn = db()
    conn.execute("INSERT INTO documents (chat_id, filename, text, created_at) VALUES (?, ?, ?, ?)",
                 (chat_id, filename[:120], text, now()))
    conn.execute("INSERT INTO messages (chat_id, role, kind, content, created_at) VALUES (?, ?, ?, ?, ?)",
                 (chat_id, "user", "doc", filename[:120], now()))
    conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now(), chat_id))
    conn.commit()
    return jsonify({"chat_id": chat_id, "filename": filename,
                    "characters": len(text),
                    "message": {"role": "user", "kind": "doc", "content": filename}})


@app.route("/api/generate", methods=["POST"])
def generate():
    if not require_csrf():
        return jsonify({"error": "Bad CSRF token."}), 403
    body = get_json_body() or {}
    kind = str(body.get("kind", ""))
    count = min(int(body.get("count", 5)), 12)
    if kind not in ("summary", "mcq", "quiz", "flashcards"):
        return jsonify({"error": "Unknown generator."}), 400
    chat_id = ensure_chat(body.get("chat_id"))
    context = chat_context(chat_id)
    payload = generator.generate(kind, context, count)
    if payload is None:
        notice = ("There isn't enough material yet. Upload a PDF/TXT (paper clip icon) or discuss "
                  "the topic in a few messages, then try again.")
        return jsonify({"chat_id": chat_id, "message": {"role": "assistant", "kind": "notice", "content": notice}})
    content = json.dumps(payload, ensure_ascii=False)
    conn = db()
    conn.execute("INSERT INTO messages (chat_id, role, kind, content, created_at) VALUES (?, ?, ?, ?, ?)",
                 (chat_id, "assistant", kind, content, now()))
    conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now(), chat_id))
    conn.commit()
    return jsonify({"chat_id": chat_id,
                    "message": {"role": "assistant", "kind": kind, "content": content}})


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
