#!/usr/bin/env python3
"""
Local AI over your message history — 100% on-device.

PRIVACY DESIGN:
  * All model inference runs on this Mac via Ollama (http://127.0.0.1:11434).
    Nothing is sent to any external service; works with Wi-Fi off once
    models are downloaded.
  * `index` builds an embedding index under ./index/ (or ./index_demo/).
    Those files CONTAIN message text — they stay local, like chat.db itself.
  * `serve` starts a web UI bound to 127.0.0.1 only.
  * stdout prints only progress counts, never message content.

Usage:
  python3 local_ai.py index [--instagram DIR] [--gchat DIR --me EMAIL]
  python3 local_ai.py index --demo          # fake data, for testing
  python3 local_ai.py serve [--demo] [--port 8765]
"""

import argparse
import json
import os
import sys
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_messages as am  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
EMBED_MODEL = "nomic-embed-text"
CHAT_MODEL = os.environ.get("LOCAL_AI_MODEL", "gpt-oss:20b")
BASE = os.path.dirname(os.path.abspath(__file__))
CHUNK_GAP = 4 * 3600
CHUNK_CHARS = 900
CHUNK_MSGS = 14


def api(path, payload, timeout=900):
    req = urllib.request.Request(
        OLLAMA + path, json.dumps(payload).encode(),
        {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def embed(texts):
    return api("/api/embed", {"model": EMBED_MODEL, "input": texts,
                              "truncate": True})["embeddings"]


def llm(system, user):
    out = api("/api/chat", {
        "model": CHAT_MODEL, "stream": False,
        "options": {"num_ctx": 16384},
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}]})
    return out["message"]["content"]


def llm_json(system, user, retries=2):
    for attempt in range(retries):
        try:
            out = api("/api/chat", {
                "model": CHAT_MODEL, "stream": False, "format": "json",
                "options": {"num_ctx": 16384},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]})
            return json.loads(out["message"]["content"])
        except Exception:
            if attempt == retries - 1:
                return None
    return None


# ------------------------------------------------------------------- indexing
def chat_label(key, meta, contacts):
    info = meta.get(key)
    if not info:
        return "Unknown"
    if info["is_group"]:
        return info["label"] or ", ".join(sorted(
            am.display_name(p, contacts) for p in info["participants"])[:4])
    return (info["label"] and am.display_name(info["label"], contacts)) \
        or next((am.display_name(p, contacts)
                 for p in info["participants"]), "Unknown")


def gather(args):
    if args.demo:
        msgs, meta = am.make_demo()
        return msgs, meta, {}
    msgs, meta = am.read_imessages(keep_text=True)
    contacts = am.load_contacts()
    if args.instagram:
        im, imeta = am.read_instagram(args.instagram, args.ig_me,
                                      keep_text=True)
        msgs += im
        meta.update(imeta)
    if args.gchat:
        if not args.me:
            sys.exit("--gchat requires --me YOUR_EMAIL")
        gm, gmeta = am.read_gchat(args.gchat, args.me, keep_text=True)
        msgs += gm
        meta.update(gmeta)
    return msgs, meta, contacts


def build_chunks(msgs, meta, contacts):
    by_chat = defaultdict(list)
    for m in msgs:
        if m.tapback == 0 and m.body and m.body.strip():
            by_chat[m.chat_key].append(m)

    chunks = []
    person_msgs = Counter()

    def flush(label, group, cur):
        if not cur:
            return
        date = datetime.fromtimestamp(cur[0][0]).strftime("%b %Y")
        chunks.append({
            "chat": label, "group": group, "ts": cur[0][0], "date": date,
            "senders": sorted({s for _, s, _ in cur if s != "Me"}),
            "text": "\n".join(line for _, _, line in cur),
        })

    for key, cm in by_chat.items():
        cm.sort(key=lambda m: m.ts)
        label = chat_label(key, meta, contacts)
        group = meta.get(key, {}).get("is_group", False)
        cur, size, prev_ts = [], 0, None
        for m in cm:
            if cur and (m.ts - prev_ts > CHUNK_GAP or size > CHUNK_CHARS
                        or len(cur) >= CHUNK_MSGS):
                flush(label, group, cur)
                cur, size = [], 0
            if m.from_me:
                sender = "Me"
            else:
                sender = (am.display_name(m.sender, contacts)
                          if m.sender else label if not group else "Unknown")
                person_msgs[sender] += 1
            line = f"{sender}: {m.body.strip()}"[:300]
            cur.append((m.ts, sender, line))
            size += len(line)
            prev_ts = m.ts
        flush(label, group, cur)
    return chunks, person_msgs


def cmd_index(args):
    import numpy as np
    idx_dir = os.path.join(BASE, "index_demo" if args.demo else "index")
    os.makedirs(idx_dir, exist_ok=True)

    msgs, meta, contacts = gather(args)
    chunks, person_msgs = build_chunks(msgs, meta, contacts)
    n = len(chunks)
    print(f"Built {n:,} conversation chunks from "
          f"{sum(1 for m in msgs if m.body):,} messages with text. "
          f"Embedding with {EMBED_MODEL} (local)...")

    vecs = None
    B = 64
    for i in range(0, n, B):
        batch = [f"Chat with {c['chat']} ({c['date']}):\n{c['text']}"
                 for c in chunks[i:i + B]]
        embs = embed(batch)
        if vecs is None:
            vecs = np.empty((n, len(embs[0])), dtype=np.float32)
        vecs[i:i + len(embs)] = embs
        if (i // B) % 20 == 0:
            print(f"  embedded {min(i + B, n):,}/{n:,}", flush=True)
    if vecs is None:
        sys.exit("No chunks to index.")
    vecs /= np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)

    np.save(os.path.join(idx_dir, "vectors.npy"), vecs)
    with open(os.path.join(idx_dir, "meta.jsonl"), "w",
              encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    with open(os.path.join(idx_dir, "info.json"), "w",
              encoding="utf-8") as f:
        json.dump({"embed_model": EMBED_MODEL, "count": n,
                   "dim": int(vecs.shape[1]),
                   "built": datetime.now().isoformat(timespec="seconds"),
                   "contacts": [p for p, _ in person_msgs.most_common(200)]},
                  f, ensure_ascii=False)
    print(f"Index complete: {n:,} chunks -> {idx_dir}/")


# -------------------------------------------------------------------- serving
def load_index(demo):
    import numpy as np
    idx_dir = os.path.join(BASE, "index_demo" if demo else "index")
    if not os.path.exists(os.path.join(idx_dir, "info.json")):
        sys.exit(f"No index at {idx_dir}/ — run `python3 local_ai.py index` "
                 f"first{' with --demo' if demo else ''}.")
    vecs = np.load(os.path.join(idx_dir, "vectors.npy"))
    metas = [json.loads(line) for line in
             open(os.path.join(idx_dir, "meta.jsonl"), encoding="utf-8")]
    info = json.load(open(os.path.join(idx_dir, "info.json"),
                          encoding="utf-8"))
    return vecs, metas, info


def do_ask(q, vecs, metas):
    import numpy as np
    qv = np.array(embed([q])[0], dtype=np.float32)
    qv /= max(float(np.linalg.norm(qv)), 1e-9)
    scores = vecs @ qv
    top = np.argsort(-scores)[:60]
    picked, total = [], 0
    for i in top:
        c = metas[int(i)]
        block = f"[{c['chat']} — {c['date']}]\n{c['text']}"
        if total + len(block) > 14000:
            continue
        picked.append((float(scores[int(i)]), c, block))
        total += len(block)
        if len(picked) >= 24:
            break
    context = "\n\n".join(b for _, _, b in picked)
    system = (
        "You are a private, local assistant answering questions about the "
        "user's own message history ('Me' is the user). Use ONLY the "
        "excerpts provided. Be specific: mention chat names, people, and "
        "approximate dates. If the excerpts don't contain the answer, say "
        "so plainly. Keep the answer concise and conversational.")
    answer = llm(system, f"Question: {q}\n\nExcerpts from my message "
                         f"history:\n\n{context}")
    return {"answer": answer,
            "sources": [{"chat": c["chat"], "date": c["date"],
                         "text": c["text"]} for _, c, _ in picked[:10]]}


def do_judge(name, mode, vecs, metas):
    import random
    cand = [c for c in metas if name in c["senders"]]
    if not cand:
        return {"answer": f"No indexed messages found from {name}."}
    cand.sort(key=lambda c: c["ts"])
    if len(cand) > 40:
        rng = random.Random(7)
        keep = cand[:5] + rng.sample(cand[5:-5], 30) + cand[-5:]
        keep.sort(key=lambda c: c["ts"])
    else:
        keep = cand
    sample, total = [], 0
    for c in keep:
        block = f"[{c['chat']} — {c['date']}]\n{c['text']}"
        if total + len(block) > 13000:
            break
        sample.append(block)
        total += len(block)
    styles = {
        "roast": ("Write a playful, affectionate roast of this person based "
                  "on how they text. Punchy, funny, specific — quote their "
                  "actual quirks. Never cruel about anything sensitive."),
        "profile": ("Write a perceptive personality profile of this person "
                    "based on how they text: communication style, humor, "
                    "what they care about, how they treat the user. "
                    "Specific and warm, not generic."),
        "superlatives": ("Award this person 5 funny superlatives (like "
                         "yearbook awards) based on their texting, each "
                         "with a one-line justification quoting evidence."),
    }
    system = (
        "You are a private, local assistant. 'Me' is the user; you are "
        "analyzing how their contact texts, using ONLY the excerpts. "
        + styles.get(mode, styles["profile"]))
    joined = "\n\n".join(sample)
    answer = llm(system, f"The person to analyze is: {name}\n\nExcerpts "
                         f"(from chats over time):\n\n{joined}")
    return {"answer": answer, "chunks_used": len(sample)}


PROFILE_SYS = (
    "You are analyzing how one of the user's friends texts, from excerpts "
    "('Me' is the user). Be perceptive, specific, and warm, never generic, "
    "never cruel. Never use em dashes. Return JSON: {\"summary\": \"2-3 "
    "sentences about who they are over text and what the friendship is "
    "like\", \"vibe\": \"2-3 word label\", \"quirks\": [\"three short "
    "specific texting quirks\"]}")


def profile_for(name, metas):
    """On-demand close read of one person, from their indexed messages."""
    cand = [c for c in metas if name in c.get("senders", [])
            or c.get("chat") == name]
    if not cand:
        return None
    cand.sort(key=lambda c: c["ts"])
    if len(cand) > 28:
        step = len(cand) / 28
        cand = [cand[int(i * step)] for i in range(28)]
    sample = "\n\n".join(f"[{c['chat']}, {c['date']}]\n{c['text'][:600]}"
                         for c in cand)[:9000]
    res = llm_json(PROFILE_SYS, f"Friend: {name}\n\nExcerpts:\n{sample}")
    if not res or not res.get("summary"):
        return None
    profile = {"name": name, "summary": str(res["summary"])[:600],
               "vibe": str(res.get("vibe", ""))[:40],
               "quirks": [str(q)[:80] for q in (res.get("quirks") or [])[:3]]}
    # persist so future rebuilds keep it
    cache_path = os.path.join(BASE, "app", "_cache.json")
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    profs = [p for p in cache.get("profiles", []) if p["name"] != name]
    profs.append(profile)
    cache["profiles"] = profs
    try:
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
    except Exception:
        pass
    return profile


def add_merge(names):
    names = [str(n).strip() for n in names if str(n).strip()]
    if len(names) < 2:
        return {"error": "need at least two names"}
    path = os.path.join(BASE, "persons.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {"merges": []}
    existing = {tuple(sorted(g)) for g in data.get("merges", [])}
    if tuple(sorted(names)) not in existing:
        data.setdefault("merges", []).append(names)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    return {"ok": True, "canonical": names[0],
            "note": "applies on the next rebuild"}


UI = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Message AI (local)</title>
<style>
:root { color-scheme: light dark;
  --page:#f9f9f7; --surface:#fcfcfb; --ink:#0b0b0b; --ink2:#52514e;
  --muted:#898781; --border:rgba(11,11,11,.1); --accent:#2a78d6; }
@media (prefers-color-scheme: dark) { :root {
  --page:#0d0d0d; --surface:#1a1a19; --ink:#fff; --ink2:#c3c2b7;
  --border:rgba(255,255,255,.1); --accent:#3987e5; } }
* { margin:0; box-sizing:border-box; }
body { background:var(--page); color:var(--ink); padding:32px 20px;
  font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; }
.wrap { max-width:760px; margin:0 auto; }
h1 { font-size:20px; font-weight:650; }
.sub { color:var(--muted); font-size:12.5px; margin:4px 0 20px; }
.tabs { display:flex; gap:8px; margin-bottom:16px; }
.tabs button { font:inherit; font-size:13px; padding:5px 14px;
  border-radius:999px; border:1px solid var(--border);
  background:var(--surface); color:var(--ink2); cursor:pointer; }
.tabs button.active { color:var(--ink); font-weight:600;
  border-color:var(--muted); }
.card { background:var(--surface); border:1px solid var(--border);
  border-radius:12px; padding:18px; margin-bottom:16px; }
textarea, select { width:100%; font:inherit; padding:9px 12px;
  border:1px solid var(--border); border-radius:8px;
  background:var(--page); color:var(--ink); }
textarea { resize:vertical; min-height:64px; }
.row { display:flex; gap:8px; margin-top:10px; flex-wrap:wrap; }
.go { font:inherit; font-weight:600; padding:8px 18px; border-radius:8px;
  border:none; background:var(--accent); color:#fff; cursor:pointer; }
.go[disabled] { opacity:.5; }
.mode { font:inherit; padding:8px 14px; border-radius:8px;
  border:1px solid var(--border); background:var(--surface);
  color:var(--ink2); cursor:pointer; }
.mode.active { color:var(--ink); border-color:var(--muted); font-weight:600; }
#answer { white-space:pre-wrap; }
.src { border-top:1px solid var(--border); margin-top:12px; padding-top:10px;
  color:var(--ink2); font-size:12.5px; }
.src summary { cursor:pointer; color:var(--muted); }
.src pre { white-space:pre-wrap; font:12px ui-monospace,monospace;
  margin:8px 0; padding:8px; background:var(--page); border-radius:8px; }
.spin { color:var(--muted); }
footer { color:var(--muted); font-size:12px; margin-top:24px; }
</style></head><body><div class="wrap">
<h1>Message AI</h1>
<div class="sub" id="stat">loading…</div>
<div class="tabs">
  <button id="t-ask" class="active">Ask your history</button>
  <button id="t-judge">Judge a contact</button>
</div>
<div class="card" id="p-ask">
  <textarea id="q" placeholder="e.g. What did we plan for spring break? Who do I complain about work to?"></textarea>
  <div class="row"><button class="go" id="ask">Ask</button></div>
</div>
<div class="card" id="p-judge" style="display:none">
  <select id="who"></select>
  <div class="row">
    <button class="mode active" data-m="roast">Roast</button>
    <button class="mode" data-m="profile">Profile</button>
    <button class="mode" data-m="superlatives">Superlatives</button>
    <button class="go" id="judge">Judge</button>
  </div>
</div>
<div class="card" id="out" style="display:none">
  <div id="answer"></div>
  <div id="sources"></div>
</div>
<footer>Everything runs on this Mac via Ollama. No network requests leave
localhost.</footer>
</div><script>
const $ = id => document.getElementById(id);
let mode = 'roast';
fetch('/info').then(r=>r.json()).then(i=>{
  $('stat').textContent = `${i.count.toLocaleString()} conversation chunks indexed · ${i.model} · built ${i.built}`;
  $('who').innerHTML = i.contacts.map(c=>`<option>${c}</option>`).join('');
});
$('t-ask').onclick = ()=>{tab('ask')}; $('t-judge').onclick = ()=>{tab('judge')};
function tab(t){ for (const x of ['ask','judge']) {
  $('t-'+x).classList.toggle('active', x===t);
  $('p-'+x).style.display = x===t?'':'none'; } }
document.querySelectorAll('.mode').forEach(b=>b.onclick=()=>{
  mode=b.dataset.m;
  document.querySelectorAll('.mode').forEach(x=>x.classList.toggle('active',x===b));});
async function run(btn, url, body){
  $('out').style.display=''; $('sources').innerHTML='';
  $('answer').innerHTML='<span class="spin">thinking locally… (first answer loads the model, ~20s)</span>';
  btn.disabled=true;
  try {
    const r = await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const j = await r.json();
    $('answer').textContent = j.answer || j.error || 'no answer';
    if (j.sources) $('sources').innerHTML = '<details class="src"><summary>' +
      j.sources.length + ' source excerpts (local only)</summary>' +
      j.sources.map(s=>`<pre>[${s.chat} — ${s.date}]\n${s.text.replace(/&/g,'&amp;').replace(/</g,'&lt;')}</pre>`).join('') + '</details>';
  } catch(e) { $('answer').textContent = 'Error: '+e; }
  btn.disabled=false;
}
$('ask').onclick = ()=> $('q').value.trim() && run($('ask'),'/ask',{q:$('q').value.trim()});
$('judge').onclick = ()=> run($('judge'),'/judge',{name:$('who').value, mode});
</script></body></html>"""


def cmd_serve(args):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    vecs, metas, info = load_index(args.demo)
    print(f"Loaded index: {info['count']:,} chunks "
          f"({'demo' if args.demo else 'real'} data). Chat model: "
          f"{CHAT_MODEL}")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else \
                json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self):
            if self.path == "/":
                self._send(200, UI.encode(), "text/html")
            elif self.path == "/info":
                self._send(200, {"count": info["count"],
                                 "model": CHAT_MODEL,
                                 "built": info.get("built", "?"),
                                 "contacts": info.get("contacts", [])})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                req = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/ask":
                    self._send(200, do_ask(req.get("q", ""), vecs, metas))
                elif self.path == "/judge":
                    self._send(200, do_judge(req.get("name", ""),
                                             req.get("mode", "profile"),
                                             vecs, metas))
                elif self.path == "/profile":
                    p = profile_for(req.get("name", "").strip(), metas)
                    if p:
                        self._send(200, p)
                    else:
                        self._send(404, {"error": "no messages found for "
                                                  "that name"})
                elif self.path == "/merge":
                    self._send(200, add_merge(req.get("names", [])))
                else:
                    self._send(404, {"error": "not found"})
            except Exception as e:
                self._send(500, {"error": str(e)})

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), H)
    print(f"Message AI running at http://127.0.0.1:{args.port} "
          f"(localhost only, Ctrl-C to stop)")
    srv.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("index", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--demo", action="store_true")
        if name == "index":
            p.add_argument("--instagram", metavar="DIR")
            p.add_argument("--ig-me", metavar="NAME")
            p.add_argument("--gchat", metavar="DIR")
            p.add_argument("--me", metavar="EMAIL")
        else:
            p.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    if args.cmd == "index":
        cmd_index(args)
    else:
        cmd_serve(args)


if __name__ == "__main__":
    main()
