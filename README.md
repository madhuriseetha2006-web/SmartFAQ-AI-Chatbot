# SmartChat — Study Assistant

A ChatGPT-style study chatbot with file upload, login-protected personal chats,
and four study tools: Summary, MCQs, Quiz, and Flashcards.

## Run it

```
cd C:\Users\student\smartchat
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000 in a browser.

## How the modes work

- **General assistant** — open to every visitor, no login. Chats are keyed to an
  anonymous browser session.
- **Personal chat** — click *Log in / Sign up*, create an account (username +
  password of 8+ characters). You land in your personal chat space; the chat
  list in the sidebar now shows only your saved chats, and they persist across
  visits. Click **Exit personal chat** (top right) or *Log out* to return to
  the shared general assistant.

## Study tools

Attach a PDF / TXT / MD file with the paper clip (or just discuss a topic in
chat), then use the four buttons under the message box:

| Button | What it produces |
|---|---|
| Summary | Key-point summary of the document and the discussion so far |
| MCQs | Interactive multiple-choice questions with instant right/wrong feedback |
| Quiz | Exam-prep practice quiz with fill-in-the-blank and short-answer items and hidden answers |
| Flashcards | Click-to-flip flashcards for the most important terms |

## Generation engine

The app ships with an offline extractive engine, so everything works with no API
key. To use a real language model, set these environment variables to any
OpenAI-compatible endpoint before starting the server:

```
set SMARTCHAT_API_KEY=sk-...
set SMARTCHAT_BASE_URL=https://api.openai.com/v1     (optional)
set SMARTCHAT_MODEL=gpt-4o-mini                       (optional)
python app.py
```

If the API call fails, the app automatically falls back to the offline engine.

## Security measures included

- Passwords hashed with scrypt; plaintext never stored or logged.
- Signed, HttpOnly, SameSite=Lax session cookies.
- Per-session CSRF token required on every state-changing request.
- Login throttling: 5 failed attempts per username+IP, then a 15-minute lockout.
- Chat history and uploads are readable only by their owner; personal chats are
  keyed to the logged-in account.
- Parameterized SQL throughout (no query string interpolation).
- Uploads restricted to .pdf/.txt/.md and 10 MB, saved under random names, and
  deleted from disk after text extraction; the document text lives in the app
  database only.
- CSP, `X-Content-Type-Options`, `X-Frame-Options` and `Referrer-Policy` headers.
- All rendered text is escaped client-side; generated content is rendered from
  structured JSON fields, never injected as raw HTML.

## Data

Everything is stored locally in `data/app.db` (SQLite). Delete that file to
reset all accounts and chats.
