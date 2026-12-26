"""End-to-end API smoke test against a running server (http://127.0.0.1:5000)."""

import http.cookiejar
import json
import os
import random
import urllib.request

BASE = "http://127.0.0.1:5000"

def make_client():
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    return opener, None

def req(opener, method, path, body=None, csrf=None, form=None):
    url = BASE + path
    data = None
    headers = {}
    if form is not None:
        data = form
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if csrf:
        headers["X-CSRF-Token"] = csrf
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(r, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}

opener, _ = make_client()
failures = []

def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + ((" | " + str(extra)[:200]) if not cond else ""))
    if not cond:
        failures.append(name)

# 1. session bootstrap
st, s = req(opener, "GET", "/api/session")
csrf = s["csrf"]
check("session returns csrf + guest", st == 200 and csrf and s["user"] is None)

# 2. CSRF enforcement
st, _ = req(opener, "POST", "/api/chat", body={"message": "hi"})
check("chat without csrf token rejected", st == 403)

# 3. guest chat round-trip
st, r = req(opener, "POST", "/api/chat", body={"message": "What is photosynthesis?"}, csrf=csrf)
check("guest chat works", st == 200 and r["reply"]["content"], r)
guest_chat = r["chat_id"]

# 3b. explicit memory: "remember that ..." is stored and acknowledged
st, r = req(opener, "POST", "/api/chat",
            body={"chat_id": guest_chat,
                  "message": "remember that my final exam is on Monday and it covers units 1 to 5"},
            csrf=csrf)
check("remember command acknowledged", st == 200 and "remember" in r["reply"]["content"].lower(), r)

# 3c. same-chat recall of the stored fact
st, r = req(opener, "POST", "/api/chat",
            body={"chat_id": guest_chat, "message": "when is my final exam and which units does it cover?"},
            csrf=csrf)
check("same-chat memory recall", st == 200 and "monday" in r["reply"]["content"].lower(), r)

# 3d. cross-chat recall: brand-new chat still answers from stored memory
st, r = req(opener, "POST", "/api/chats", body={}, csrf=csrf)
mem_chat = r["chat_id"]
st, r = req(opener, "POST", "/api/chat",
            body={"chat_id": mem_chat, "message": "remind me, when is my final exam?"},
            csrf=csrf)
check("cross-chat memory recall", st == 200 and "monday" in r["reply"]["content"].lower(), r)

# 4. upload a text document (multipart)
boundary = "----smartchattest" + str(random.randint(0, 10**9))
doc_text = (
    "Photosynthesis is the process by which green plants convert sunlight into chemical energy. "
    "Chlorophyll is the pigment inside chloroplasts that absorbs red and blue wavelengths of light. "
    "The light-dependent reactions occur in the thylakoid membranes and split water to release oxygen. "
    "The Calvin cycle takes place in the stroma and fixes carbon dioxide into glucose molecules. "
    "Stomata are tiny pores on leaves that regulate gas exchange and water loss during transpiration. "
    "Photosynthesis forms the base of most food chains because producers create energy-rich sugars."
)
doc_text = " ".join([doc_text] * 4)
parts = []
parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{guest_chat}\r\n'.encode())
parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="notes.txt"\r\n'
             f'Content-Type: text/plain\r\n\r\n{doc_text}\r\n'.encode())
parts.append(f'--{boundary}--\r\n'.encode())
payload = b"".join(parts)
upload_req = urllib.request.Request(
    BASE + "/api/upload", data=payload, method="POST",
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
             "X-CSRF-Token": csrf})
with opener.open(upload_req, timeout=30) as resp:
    up = json.loads(resp.read().decode())
check("txt upload extracts text", resp_ok := up.get("characters", 0) > 500, up)
check("doc message appears", up.get("message", {}).get("kind") == "doc")

# 5. disallowed extension
parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="evil.exe"\r\n'
         f'Content-Type: application/octet-stream\r\n\r\nMZ\r\n'.encode(),
         f'--{boundary}--\r\n'.encode()]
bad_req = urllib.request.Request(
    BASE + "/api/upload", data=b"".join(parts), method="POST",
    headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
             "X-CSRF-Token": csrf})
try:
    with opener.open(bad_req, timeout=30) as resp:
        code, out = resp.status, json.loads(resp.read().decode())
except urllib.error.HTTPError as e:
    code, out = e.code, json.loads(e.read().decode())
check("exe upload rejected", code == 400, out)

# 6. weak password rejected
st, r = req(opener, "POST", "/api/register", body={"username": "stu", "password": "123"}, csrf=csrf)
check("weak register rejected", st == 400, r)

# 7. register new user
uname = "student" + str(random.randint(1000, 9999))
st, r = req(opener, "POST", "/api/register", body={"username": uname, "password": "StrongPass123"}, csrf=csrf)
check("register works", st == 200 and r["user"]["username"] == uname, r)
st, s2 = req(opener, "GET", "/api/session")
check("logged-in session", s2["user"] == {"username": uname})
csrf = s2["csrf"]  # server rotates the token on privilege change

# 8. register duplicate
dup = opener if False else None
opener2, _ = make_client()
st, s3 = req(opener2, "GET", "/api/session")
st, r = req(opener2, "POST", "/api/register", body={"username": uname, "password": "StrongPass123"}, csrf=s3["csrf"])
check("duplicate username rejected", st == 409, r)

# 9. wrong password + throttling
for _ in range(5):
    st, r = req(opener2, "POST", "/api/login", body={"username": uname, "password": "WrongPass999"}, csrf=s3["csrf"])
check("bad password rejected", st == 401, r)
st, r = req(opener2, "POST", "/api/login", body={"username": uname, "password": "WrongPass999"}, csrf=s3["csrf"])
check("next bad attempt throttled", st == 429, r)

# 10. owner isolation: guest chat invisible after login (owner_key changed)
st, r = req(opener, "GET", f"/api/chats/{guest_chat}/messages")
check("guest chat hidden from logged-in session", st == 404, r)

# 11. generators on uploaded doc (still logged in as new user -> need own chat with doc)
st, r = req(opener, "POST", "/api/chats", body={}, csrf=csrf)
chat2 = r["chat_id"]
parts = []
parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat2}\r\n'.encode())
parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="notes.txt"\r\n'
             f'Content-Type: text/plain\r\n\r\n{doc_text}\r\n'.encode())
parts.append(f'--{boundary}--\r\n'.encode())
up_req = urllib.request.Request(BASE + "/api/upload", data=b"".join(parts), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                          "X-CSRF-Token": csrf})
with opener.open(up_req, timeout=30) as resp:
    json.loads(resp.read().decode())

for kind, verify in [
    ("summary", lambda p: p.get("kind") == "summary" and "Key points" in p.get("text", "")),
    ("mcq", lambda p: p.get("kind") == "mcq" and len(p.get("items", [])) >= 3
        and all(len(i["options"]) == 4 and i["answer"] in i["options"] for i in p["items"])),
    ("quiz", lambda p: p.get("kind") == "quiz" and len(p.get("items", [])) >= 3),
    ("flashcards", lambda p: p.get("kind") == "flashcards" and len(p.get("items", [])) >= 3),
]:
    st, r = req(opener, "POST", "/api/generate", body={"kind": kind, "chat_id": chat2, "count": 5}, csrf=csrf)
    payload = json.loads(r["message"]["content"]) if r["message"]["kind"] not in ("notice",) else {}
    check(f"generator {kind}", st == 200 and verify(payload), r)

# 12. generator with thin context -> notice, not crash
st, r = req(opener, "POST", "/api/chats", body={}, csrf=csrf)
fresh = r["chat_id"]
st, r = req(opener, "POST", "/api/generate", body={"kind": "mcq", "chat_id": fresh}, csrf=csrf)
check("thin context returns notice", st == 200 and r["message"]["kind"] == "notice", r)

# 13. logout returns to guest assistant mode
st, r = req(opener, "POST", "/api/logout", body={}, csrf=csrf)
check("logout ok", st == 200 and r["user"] is None, r)
st, s4 = req(opener, "GET", "/api/session")
check("back to guest session", s4["user"] is None)
csrf = s4["csrf"]

# 14. personal chat still invisible to other users
st, r = req(opener, "GET", f"/api/chats/{chat2}/messages")
check("personal chat hidden from others", st == 404, r)

print("\n" + ("ALL TESTS PASSED" if not failures else f"{len(failures)} FAILURES: {failures}"))
