/* SmartChat client.
   Rendering is XSS-safe by default: every piece of server/user text is inserted
   via textContent or passed through escapeHtml() before any markdown-lite
   conversion, and generated content is rendered only from structured fields. */

"use strict";

const state = {
  csrf: "",
  user: null,
  chatId: null,
  authTab: "login",
};

const el = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const headers = Object.assign({ "X-CSRF-Token": state.csrf }, options.headers || {});
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }
  const res = await fetch(path, Object.assign({}, options, { headers }));
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

/* --------------------------------------------------------------------- */

async function loadSession() {
  const info = await api("/api/session");
  state.csrf = info.csrf;
  state.user = info.user;
  el("llm-badge").textContent = info.llm ? "LLM connected" : "offline engine";
  renderAuthArea();
}

function renderAuthArea() {
  const box = el("auth-box");
  const badge = el("mode-badge");
  const note = el("mode-note");
  const exitBtn = el("exit-personal");
  const loginBtn = el("open-auth");
  box.innerHTML = "";
  if (state.user) {
    badge.textContent = "Personal chat";
    badge.style.color = "#10a37f";
    exitBtn.classList.remove("hidden");
    loginBtn.classList.add("hidden");
    note.textContent = `Signed in as ${state.user.username}. Chats shown here are private to your account and persist across devices you log in from.`;
    const who = document.createElement("div");
    who.className = "who";
    who.textContent = state.user.username;
    const logoutBtn = document.createElement("button");
    logoutBtn.className = "btn btn-ghost btn-block";
    logoutBtn.textContent = "Log out";
    logoutBtn.addEventListener("click", doLogout);
    box.append(who, logoutBtn);
  } else {
    badge.textContent = "General assistant";
    badge.style.color = "";
    exitBtn.classList.add("hidden");
    loginBtn.classList.remove("hidden");
    note.textContent = "Guest mode. This shared assistant is open to every visitor. Log in to enter your private personal chat space.";
  }
}

async function doLogout() {
  await api("/api/logout", { method: "POST" });
  await loadSession();
  await refreshChatList(true);
}

/* ------------------------------------------------------------------ chats */

async function refreshChatList(resetToNew = false) {
  const data = await api("/api/chats");
  const list = el("chat-list");
  list.innerHTML = "";
  for (const chat of data.chats) {
    const row = document.createElement("div");
    row.className = "chat-item" + (chat.id === state.chatId ? " active" : "");
    const title = document.createElement("button");
    title.className = "title";
    title.textContent = chat.title || "New chat";
    title.addEventListener("click", () => openChat(chat.id));
    const del = document.createElement("button");
    del.className = "del";
    del.title = "Delete chat";
    del.textContent = "🗑";
    del.addEventListener("click", async () => {
      await api(`/api/chats/${chat.id}`, { method: "DELETE" });
      if (state.chatId === chat.id) await newChat();
      await refreshChatList();
    });
    row.append(title, del);
    list.appendChild(row);
  }
  if (resetToNew || !state.chatId || !data.chats.some((c) => c.id === state.chatId)) {
    if (resetToNew) await newChat();
    else if (!state.chatId) await newChat();
  }
}

async function newChat() {
  const data = await api("/api/chats", { method: "POST" });
  state.chatId = data.chat_id;
  el("messages").innerHTML = "";
  renderWelcome();
  await refreshChatList();
}

async function openChat(chatId) {
  state.chatId = chatId;
  const data = await api(`/api/chats/${chatId}/messages`);
  const area = el("messages");
  area.innerHTML = "";
  if (!data.messages.length) renderWelcome();
  for (const m of data.messages) renderMessage(m.role, m.kind, m.content);
  area.scrollTop = area.scrollHeight;
  await refreshChatList();
}

function renderWelcome() {
  const row = document.createElement("div");
  row.className = "msg-row";
  const body = document.createElement("div");
  body.className = "msg-body";
  const h = document.createElement("h3");
  h.textContent = state.user ? `Welcome back, ${state.user.username}` : "Welcome to SmartChat";
  const p = document.createElement("p");
  p.style.color = "var(--dim)";
  p.textContent = "Ask anything, or attach a PDF / TXT / MD file with the paper clip. Then use the buttons below the chat to generate a Summary, MCQs, a practice Quiz, or Flashcards from the material we covered.";
  body.append(h, p);
  row.appendChild(body);
  el("messages").appendChild(row);
}

/* --------------------------------------------------------------- messages */

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function markdownLite(text) {
  let html = escapeHtml(text);
  html = html.replace(/```[\s\S]*?```/g, (m) => "<pre>" + m.slice(3, -3) + "</pre>");
  html = html.replace(/&gt; (.*)/g, "<blockquote>$1</blockquote>");
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/^### (.*)$/gm, "<h3>$1</h3>");
  html = html.replace(/^[-*] (.*)$/gm, "<li>$1</li>");
  html = html.replace(/(<li>[\s\S]*?<\/li>)(?!\s*<li>)/g, "<ul>$1</ul>");
  html = html.replace(/\n{2,}/g, "<br><br>").replace(/\n/g, "<br>");
  return html;
}

function renderMessage(role, kind, content) {
  const area = el("messages");
  const row = document.createElement("div");
  row.className = "msg-row " + role;

  const avatar = document.createElement("div");
  avatar.className = "avatar " + (role === "user" ? "human" : "bot");
  avatar.textContent = role === "user" ? "🧑" : "S";

  const body = document.createElement("div");
  body.className = "msg-body";
  const who = document.createElement("div");
  who.className = "who";
  who.textContent = role === "user" ? "You" : "SmartChat";
  body.appendChild(who);

  if (kind === "doc") {
    const chip = document.createElement("span");
    chip.className = "doc-chip";
    chip.textContent = "📎 " + content + " attached";
    body.appendChild(chip);
  } else if (kind === "notice") {
    const n = document.createElement("div");
    n.className = "notice";
    n.textContent = content;
    body.appendChild(n);
  } else if (kind === "text") {
    const div = document.createElement("div");
    div.innerHTML = markdownLite(content);
    body.appendChild(div);
  } else {
    body.appendChild(renderGenerated(kind, content));
  }

  row.append(avatar, body);
  area.appendChild(row);
  area.scrollTop = area.scrollHeight;
}

function parsePayload(kind, content) {
  try {
    const obj = JSON.parse(content);
    if (obj && typeof obj === "object") return obj;
  } catch (_) { /* fall through */ }
  return { kind, text: content };
}

function renderGenerated(kind, content) {
  const payload = parsePayload(kind, content);
  const card = document.createElement("div");
  card.className = "card";
  const title = document.createElement("div");
  title.className = "card-title";
  card.appendChild(title);

  if (kind === "summary" || payload.text) {
    title.textContent = payload.title || "Summary";
    const div = document.createElement("div");
    div.innerHTML = markdownLite(payload.text || String(content));
    card.appendChild(div);
    return card;
  }

  const items = Array.isArray(payload.items) ? payload.items : [];

  if (kind === "mcq" || payload.kind === "mcq") {
    title.textContent = payload.title || "Multiple-choice questions";
    items.forEach((item) => {
      const wrap = document.createElement("div");
      wrap.className = "q-item";
      const q = document.createElement("div");
      q.className = "q-text";
      q.textContent = item.question;
      const opts = document.createElement("div");
      opts.className = "options";
      let answered = false;
      (item.options || []).forEach((opt) => {
        const b = document.createElement("button");
        b.className = "option";
        b.textContent = opt;
        b.addEventListener("click", () => {
          if (answered) return;
          answered = true;
          const options = opts.querySelectorAll(".option");
          options.forEach((o) => {
            o.disabled = true;
            if (o.textContent === item.answer) o.classList.add("correct");
          });
          if (b.textContent !== item.answer) b.classList.add("wrong");
        });
        opts.appendChild(b);
      });
      wrap.append(q, opts);
      card.appendChild(wrap);
    });
    return card;
  }

  if (kind === "quiz" || payload.kind === "quiz") {
    title.textContent = payload.title || "Practice quiz";
    let n = 0;
    items.forEach((item) => {
      n += 1;
      const wrap = document.createElement("div");
      wrap.className = "q-item";
      const q = document.createElement("div");
      q.className = "q-text";
      q.textContent = `${n} (${item.type === "short" ? "short answer" : "fill in the blank"}). ${item.question}`;
      const btn = document.createElement("button");
      btn.className = "btn btn-ghost reveal-btn";
      btn.textContent = "Show answer";
      const box = document.createElement("div");
      box.className = "answer-box hidden";
      box.textContent = item.answer;
      btn.addEventListener("click", () => {
        box.classList.toggle("hidden");
        btn.textContent = box.classList.contains("hidden") ? "Show answer" : "Hide answer";
      });
      wrap.append(q, btn, box);
      card.appendChild(wrap);
    });
    return card;
  }

  if (kind === "flashcards" || payload.kind === "flashcards") {
    title.textContent = payload.title || "Flashcards";
    const grid = document.createElement("div");
    grid.className = "flip-grid";
    items.forEach((item) => {
      const fc = document.createElement("div");
      fc.className = "flashcard";
      fc.title = "Click to flip";
      const inner = document.createElement("div");
      inner.className = "flashcard-inner";
      const front = document.createElement("div");
      front.className = "flash-face";
      front.textContent = item.front;
      const back = document.createElement("div");
      back.className = "flash-face back";
      back.textContent = item.back;
      inner.append(front, back);
      fc.appendChild(inner);
      fc.addEventListener("click", () => fc.classList.toggle("flipped"));
      grid.appendChild(fc);
    });
    card.appendChild(grid);
    return card;
  }

  const div = document.createElement("div");
  div.innerHTML = markdownLite(String(content));
  card.appendChild(div);
  return card;
}

function showTyping() {
  const area = el("messages");
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.id = "typing-row";
  row.innerHTML = '<div class="avatar bot">S</div><div class="msg-body"><div class="typing">Thinking<span class="dots"></span></div></div>';
  area.appendChild(row);
  area.scrollTop = area.scrollHeight;
}

function hideTyping() {
  const row = el("typing-row");
  if (row) row.remove();
}

/* ----------------------------------------------------------------- actions */

async function sendMessage() {
  const input = el("composer-input");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  renderMessage("user", "text", text);
  showTyping();
  try {
    const data = await api("/api/chat", { method: "POST", body: { chat_id: state.chatId, message: text } });
    state.chatId = data.chat_id;
    hideTyping();
    renderMessage("assistant", "text", data.reply.content);
    await refreshChatList();
  } catch (err) {
    hideTyping();
    renderMessage("assistant", "notice", err.message);
  }
}

async function runGenerator(kind) {
  document.querySelectorAll(".tool-btn").forEach((b) => (b.disabled = true));
  showTyping();
  try {
    const data = await api("/api/generate", { method: "POST", body: { chat_id: state.chatId, kind } });
    state.chatId = data.chat_id;
    hideTyping();
    renderMessage("assistant", data.message.kind, data.message.content);
    await refreshChatList();
  } catch (err) {
    hideTyping();
    renderMessage("assistant", "notice", err.message);
  } finally {
    document.querySelectorAll(".tool-btn").forEach((b) => (b.disabled = false));
  }
}

async function uploadFile(file) {
  if (!file) return;
  const pill = el("upload-pill");
  pill.classList.remove("hidden");
  pill.textContent = `Uploading ${file.name}…`;
  try {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("chat_id", state.chatId || "");
    const data = await fetch("/api/upload", {
      method: "POST",
      headers: { "X-CSRF-Token": state.csrf },
      body: fd,
    }).then((r) => r.json());
    if (data.error) throw new Error(data.error);
    state.chatId = data.chat_id;
    pill.innerHTML = "";
    pill.append(`Read ${data.characters.toLocaleString()} characters from `);
    const span = document.createElement("span");
    span.textContent = data.filename;
    pill.appendChild(span);
    renderMessage("user", "doc", data.filename);
    await refreshChatList();
  } catch (err) {
    pill.classList.remove("hidden");
    pill.textContent = err.message || "Upload failed.";
  }
}

/* --------------------------------------------------------------------- auth */

function openAuthModal() { el("auth-modal").classList.remove("hidden"); el("auth-username").focus(); }
function closeAuthModal() { el("auth-modal").classList.add("hidden"); el("auth-error").textContent = ""; }

function setAuthTab(tab) {
  state.authTab = tab;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  el("auth-submit").textContent = tab === "login" ? "Log in" : "Sign up";
}

async function submitAuth(ev) {
  ev.preventDefault();
  const err = el("auth-error");
  err.textContent = "";
  const username = el("auth-username").value.trim();
  const password = el("auth-password").value;
  try {
    const data = await api(`/api/${state.authTab}`, { method: "POST", body: { username, password } });
    state.user = data.user;
    el("auth-password").value = "";
    closeAuthModal();
    await loadSession();
    await refreshChatList(true);
  } catch (e) {
    err.textContent = e.message;
  }
}

/* ------------------------------------------------------------------- wiring */

document.addEventListener("DOMContentLoaded", async () => {
  el("composer").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });
  el("composer-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
  });
  el("file-input").addEventListener("change", (e) => uploadFile(e.target.files[0]));
  el("new-chat").addEventListener("click", newChat);
  el("open-auth").addEventListener("click", openAuthModal);
  el("close-auth").addEventListener("click", closeAuthModal);
  el("auth-modal").addEventListener("click", (e) => { if (e.target === el("auth-modal")) closeAuthModal(); });
  el("auth-form").addEventListener("submit", submitAuth);
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => setAuthTab(t.dataset.tab)));
  el("exit-personal").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    await loadSession();
    await refreshChatList(true);
  });
  document.querySelectorAll(".tool-btn").forEach((b) => b.addEventListener("click", () => runGenerator(b.dataset.kind)));

  await loadSession();
  await refreshChatList();
});
