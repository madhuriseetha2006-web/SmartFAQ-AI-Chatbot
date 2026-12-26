"""Content generation engine.

Two backends:
1. LLM backend (optional): any OpenAI-compatible chat/completions API,
   enabled by setting SMARTCHAT_API_KEY (+ SMARTCHAT_BASE_URL, SMARTCHAT_MODEL).
2. Local fallback: extractive NLP over the uploaded document text /
   conversation transcript. No network needed. Used automatically when
   no API key is configured or when the API call fails.
"""

import json
import os
import random
import re
import urllib.request
from collections import Counter

STOPWORDS = set("""
a about above after again against all am an and any are as at be because been
before being below between both but by could did do does doing down during each
few for from further had has have having he her here hers herself him himself
his how i if in into is it its itself just me more most my myself no nor not of
off on once only or other our ours ourselves out over own same she should so
some such than that the their theirs them themselves then there these they this
those through to too under until up very was we were what when where which
while who whom why will with you your yours yourself also may can many use used
using one two first second etc
""".split())

GENERIC_DISTRACTORS = ["concept", "process", "method", "structure", "system", "principle", "framework", "component"]


# ---------------------------------------------------------------- text utils

def split_sentences(text):
    parts = re.split(r"(?<=[.!?])\s+", text.replace("\n", " "))
    return [p.strip() for p in parts if len(p.strip()) > 40]


def tokenize(text):
    return [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-']{3,}", text)]


def keyword_scores(text):
    counts = Counter(t for t in tokenize(text) if t not in STOPWORDS)
    return counts


def rank_sentences(text):
    freq = keyword_scores(text)
    sents = split_sentences(text)
    scored = []
    for i, s in enumerate(sents):
        toks = [t for t in tokenize(s) if t not in STOPWORDS]
        if not toks:
            continue
        score = sum(freq.get(t, 0) for t in toks) / (len(toks) ** 0.5)
        scored.append((score, i, s))
    scored.sort(reverse=True)
    return scored, freq


def context_stats(text):
    if not text or len(text.strip()) < 200:
        return None
    scored, freq = rank_sentences(text)
    if not scored or not freq:
        return None
    return {"sentences": scored, "terms": freq, "raw": text}


def _pick_term(sentence, freq):
    toks = [t for t in tokenize(sentence) if t not in STOPWORDS]
    if not toks:
        return None
    return max(toks, key=lambda t: freq.get(t, 0))


def _titleize(term):
    return term[:1].upper() + term[1:]


# ---------------------------------------------------------------- features

def local_summary(text, count=6):
    stats = context_stats(text)
    if not stats:
        return None
    picked = sorted(stats["sentences"], key=lambda x: x[1])[:count]
    lines = ["**Key points from the material**", ""]
    for _, _, s in picked:
        lines.append("- " + s)
    lines += ["", f"Generated from {len(stats['sentences'])} sentences of source material."]
    return {"kind": "summary", "text": "\n".join(lines)}


def local_mcq(text, count=5):
    stats = context_stats(text)
    if not stats:
        return None
    terms = [t for t, _ in stats["terms"].most_common(60)]
    questions = []
    used_sents = set()
    for score, idx, s in stats["sentences"]:
        if len(questions) >= count:
            break
        if idx in used_sents or len(s) > 320:
            continue
        term = _pick_term(s, stats["terms"])
        if not term or s.lower().count(term) != 1:
            continue
        blanked = re.sub(re.escape(term), "______", s, count=1, flags=re.IGNORECASE)
        pool = [t for t in terms if t != term and t not in blanked.lower()]
        random.shuffle(pool)
        distractors = pool[:3]
        while len(distractors) < 3:
            g = random.choice(GENERIC_DISTRACTORS)
            if g.lower() not in [d.lower() for d in distractors] and g.lower() != term:
                distractors.append(g)
        options = distractors + [term]
        random.shuffle(options)
        questions.append({
            "question": f"Fill in the blank: {blanked}",
            "options": [_titleize(o) for o in options],
            "answer": _titleize(term),
        })
        used_sents.add(idx)
    if not questions:
        return None
    return {"kind": "mcq", "title": "Multiple-choice questions", "items": questions}


def local_quiz(text, count=6):
    stats = context_stats(text)
    if not stats:
        return None
    items = []
    seen_terms = set()
    for score, idx, s in stats["sentences"]:
        if len(items) >= count:
            break
        term = _pick_term(s, stats["terms"])
        if not term or len(s) > 320:
            continue
        if term in seen_terms and len(items) % 2 == 0:
            items.append({
                "type": "short",
                "question": f"In your own words, explain the role of '{_titleize(term)}' in this material.",
                "answer": s,
            })
        else:
            blanked = re.sub(re.escape(term), "______", s, count=1, flags=re.IGNORECASE)
            items.append({
                "type": "fill",
                "question": f"Complete the statement: {blanked}",
                "answer": _titleize(term),
            })
        seen_terms.add(term)
    if not items:
        return None
    return {"kind": "quiz", "title": "Practice quiz", "items": items}


def local_flashcards(text, count=8):
    stats = context_stats(text)
    if not stats:
        return None
    cards = []
    seen = set()
    for term, _ in stats["terms"].most_common(100):
        if len(cards) >= count:
            break
        best = None
        for score, idx, s in stats["sentences"]:
            if re.search(r"\b" + re.escape(term) + r"\b", s, flags=re.IGNORECASE):
                best = s
                break
        if not best or term in seen:
            continue
        seen.add(term)
        cards.append({"front": _titleize(term), "back": best})
    if not cards:
        return None
    return {"kind": "flashcards", "title": "Flashcards", "items": cards}


def retrieve_lines(query, corpora, top=3, min_overlap=1):
    """Rank individual lines of the given texts against the query by keyword
    overlap. Returns the best matching lines, best first."""
    q = set(t for t in tokenize(query) if t not in STOPWORDS)
    if not q:
        return []
    scored = []
    for corpus in corpora:
        if not corpus:
            continue
        for line in corpus.splitlines():
            line = line.strip()
            if len(line) < 15:
                continue
            toks = set(t for t in tokenize(line) if t not in STOPWORDS)
            overlap = len(q & toks)
            if overlap >= min_overlap:
                scored.append((overlap, len(line), line))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, seen = [], set()
    for _, _, line in scored:
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
        if len(out) >= top:
            break
    return out


def local_chat_reply(message, doc_text, history, memory_text=None):
    """Offline answer: always try to answer, drawing on the uploaded documents,
    stored memories, earlier conversations, and the current chat history."""
    if doc_text:
        stats = context_stats(doc_text)
        if stats:
            lines = retrieve_lines(message, [doc_text], top=1)
            if lines:
                return ("Here is the most relevant passage from your document:\n\n> " + lines[0] +
                        "\n\nOffline mode: upload more material or configure an LLM API key for "
                        "full conversational answers (see README).")
    history_text = "\n".join(m["content"] for m in (history or []))
    memory_lines = retrieve_lines(message, [memory_text or "", history_text], top=3)
    if memory_lines:
        quoted = "\n\n".join("> " + l for l in memory_lines)
        return ("From what you've told me in our earlier conversations:\n\n" + quoted +
                "\n\nOffline mode recalls your past chats and saved facts. For fully generated "
                "answers to any question, configure an LLM API key (see README).")
    if history_text:
        lines = retrieve_lines(message, [history_text], top=2)
        if lines:
            return ("From our conversation so far:\n\n> " + "\n\n> ".join(lines))
    return ("I don't have anything stored on that yet. Upload a document (paper clip icon), "
            "tell me about it in chat, or start a fact with \"remember that ...\" and I'll keep "
            "it for every future chat. For free-form answers on any topic, configure an LLM API "
            "key as described in the README.")


# ---------------------------------------------------------------- LLM backend

def llm_enabled():
    return bool(os.environ.get("SMARTCHAT_API_KEY"))


def _llm_call(system_prompt, user_prompt):
    base = os.environ.get("SMARTCHAT_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("SMARTCHAT_MODEL", "gpt-4o-mini")
    body = json.dumps({
        "model": model,
        "temperature": 0.3,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["SMARTCHAT_API_KEY"]})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode())
    return data["choices"][0]["message"]["content"]


def _llm_json(system_prompt, user_prompt):
    raw = _llm_call(system_prompt, user_prompt)
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?|```$", "", raw).strip()
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1 or end == -1:
        return None
    try:
        return json.loads(raw[start:end + 1])
    except ValueError:
        return None


def llm_chat_reply(message, doc_text, history, memory_text=None):
    system = ("You are a concise, friendly study assistant. Answer the user's question directly, "
              "like a general-purpose AI chat assistant. If a document excerpt is provided, ground "
              "your answer in it. If MEMORIES or PAST CONVERSATIONS are provided, they are from "
              "this user's earlier chats: use them whenever the question refers to them, and say "
              "plainly when you are recalling something from an earlier conversation.")
    parts = []
    if doc_text:
        parts.append("DOCUMENT EXCERPT:\n" + doc_text[:12000])
    if memory_text and memory_text.strip():
        parts.append("USER MEMORY (memories and earlier chats, use when relevant):\n" + memory_text[:24000])
    for m in history[-24:]:
        parts.append(f"{m['role'].upper()}: {m['content']}")
    parts.append("USER QUESTION: " + message)
    return _llm_call(system, "\n\n".join(parts))


def llm_summary(text):
    out = _llm_json(
        "You produce study summaries. Reply with JSON only: "
        '{"kind":"summary","text":"markdown summary"}',
        "Summarize the key concepts in the following material in 5-8 bullet points, "
        "at a level a student revising the topic would benefit from:\n\n" + text[:24000])
    return out if out and out.get("kind") == "summary" else None


def llm_mcq(text, count):
    out = _llm_json(
        "You write multiple-choice questions. Reply with JSON only: "
        '{"kind":"mcq","title":"...","items":[{"question":"...","options":["A","B","C","D"],'
        '"answer":"exact correct option"}]}',
        f"Write {count} exam-style multiple-choice questions testing understanding "
        "(not trivia recall) of the material below. Exactly 4 options each, one correct, "
        "plausible distractors.\n\n" + text[:24000])
    if out and out.get("kind") == "mcq" and isinstance(out.get("items"), list) and out["items"]:
        return out
    return None


def llm_quiz(text, count):
    out = _llm_json(
        "You write exam-prep quizzes. Reply with JSON only: "
        '{"kind":"quiz","title":"...","items":[{"type":"fill","question":"...","answer":"short answer"}]}',
        f"Create a {count}-item revision quiz over the material below. Mix 'fill' items "
        "(complete-the-statement, one-word answer) and 'short' items (explain X, model answer). "
        "Vary the types.\n\n" + text[:24000])
    if out and out.get("kind") == "quiz" and isinstance(out.get("items"), list) and out["items"]:
        return out
    return None


def llm_flashcards(text, count):
    out = _llm_json(
        "You write flashcards. Reply with JSON only: "
        '{"kind":"flashcards","title":"...","items":[{"front":"term/question","back":"definition/answer"}]}',
        f"Create {count} flashcards covering the most important concepts in the material below. "
        "Front: a term or short question. Back: a one-to-two sentence definition or answer.\n\n"
        + text[:24000])
    if out and out.get("kind") == "flashcards" and isinstance(out.get("items"), list) and out["items"]:
        return out
    return None


# ---------------------------------------------------------------- public API

def generate(kind, context_text, count=5):
    """Return a structured payload for the UI, or None if context is too thin."""
    try:
        if llm_enabled():
            result = {"summary": llm_summary, "mcq": llm_mcq,
                      "quiz": llm_quiz, "flashcards": llm_flashcards}[kind](context_text, count) \
                if kind != "summary" else llm_summary(context_text)
            if result:
                return result
    except Exception:
        pass
    local = {"summary": local_summary, "mcq": local_mcq,
             "quiz": local_quiz, "flashcards": local_flashcards}[kind]
    return local(context_text, count)


def chat_reply(message, doc_text, history, memory_text=None):
    if llm_enabled():
        try:
            return llm_chat_reply(message, doc_text, history, memory_text)
        except Exception:
            pass
    return local_chat_reply(message, doc_text, history, memory_text)
