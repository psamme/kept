"""Page rendering for Message Stats, the local message-history app.

Pure functions: data in, HTML strings out. No I/O, no network. All content
rendered here stays in local files.
"""

import html as _html
import json
import re


def esc(s):
    return _html.escape(str(s if s is not None else ""))


def clean(s):
    """House style for generated copy: no em dashes."""
    s = str(s if s is not None else "")
    s = re.sub(r"\s*[—–]\s*", ", ", s)
    return re.sub(r",\s*,", ", ", s)


CSS = """
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb;
  --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --baseline: #c3c2b7;
  --border: rgba(11,11,11,0.10);
  --accent: #2a78d6; --accent-2: #eb6834;
  --wash: rgba(42,120,214,0.10); --bubble: #efeeea;
  --serif: "Iowan Old Style", "Palatino", Georgia, serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19;
    --ink: #ffffff; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --baseline: #383835;
    --border: rgba(255,255,255,0.10);
    --accent: #3987e5; --accent-2: #d95926;
    --wash: rgba(57,135,229,0.16); --bubble: #262624;
  }
}
* { margin: 0; box-sizing: border-box; }
body { background: var(--page); color: var(--ink);
  font: 14px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }
a { color: inherit; }
.shell { max-width: 1020px; margin: 0 auto; padding: 0 24px 72px; }
nav { display: flex; align-items: baseline; gap: 22px;
  padding: 22px 0 18px; border-bottom: 1px solid var(--grid);
  margin-bottom: 36px; flex-wrap: wrap; }
.wordmark { font: 600 21px/1 var(--serif); letter-spacing: -0.01em;
  text-decoration: none; margin-right: 8px; }
nav a.lnk { text-decoration: none; color: var(--muted); font-size: 12.5px;
  text-transform: uppercase; letter-spacing: 0.09em; padding-bottom: 2px; }
nav a.lnk:hover { color: var(--ink-2); }
nav a.lnk.on { color: var(--ink); border-bottom: 2px solid var(--accent); }
h1.display { font: 400 clamp(30px, 4.5vw, 44px)/1.15 var(--serif);
  letter-spacing: -0.015em; margin-bottom: 10px; }
.lede { color: var(--ink-2); font-size: 15px; max-width: 60ch; }
section { margin-top: 52px; }
.kicker { font-size: 11.5px; text-transform: uppercase;
  letter-spacing: 0.12em; color: var(--muted); margin-bottom: 6px; }
h2.sect { font: 400 24px/1.25 var(--serif); margin-bottom: 4px; }
.sect-sub { color: var(--muted); font-size: 13px; margin-bottom: 18px; }
.grid { display: grid; gap: 14px; }
.cols2 { grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); }
.cols3 { grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
.card { background: var(--surface); border: 1px solid var(--border);
  border-radius: 12px; padding: 18px 20px; }
.name-serif { font: 400 21px/1.2 var(--serif); }
.small { font-size: 12.5px; color: var(--muted); }
.body2 { font-size: 13.5px; color: var(--ink-2); }
.hr { border: 0; border-top: 1px solid var(--grid); margin: 14px 0; }
.thread { display: flex; flex-direction: column; margin: 10px 0 4px; }
.bubble { max-width: 82%; padding: 7px 12px; border-radius: 15px;
  margin: 2.5px 0; font-size: 13.5px; width: fit-content; }
.bubble.me { margin-left: auto; background: var(--wash);
  border-bottom-right-radius: 5px; }
.bubble.them { background: var(--bubble); border-bottom-left-radius: 5px; }
.who { font-size: 11px; color: var(--muted); margin: 6px 0 0 4px; }
.who.me { text-align: right; margin-right: 4px; }
.caption { font: italic 400 14.5px/1.5 var(--serif); color: var(--ink-2);
  margin-top: 10px; }
.meta-line { display: flex; justify-content: space-between;
  align-items: baseline; gap: 10px; margin-bottom: 2px; }
.badge { font-size: 11px; color: var(--muted); border: 1px solid var(--border);
  border-radius: 999px; padding: 1px 9px; white-space: nowrap; }
.spark { display: block; margin-top: 8px; }
.award .cat { font-size: 11.5px; text-transform: uppercase;
  letter-spacing: 0.11em; color: var(--muted); }
.award .winner { font: 400 22px/1.25 var(--serif); margin: 6px 0 2px; }
.award .val { color: var(--accent); font-weight: 600; }
.award .why { font-size: 13px; color: var(--ink-2); margin-top: 6px; }
.award .ru { font-size: 12px; color: var(--muted); margin-top: 8px; }
.footer { margin-top: 64px; color: var(--muted); font-size: 12px;
  border-top: 1px solid var(--grid); padding-top: 16px; }
.notice { border: 1px dashed var(--baseline); border-radius: 12px;
  padding: 14px 18px; color: var(--ink-2); font-size: 13px; }
code.inline { background: var(--bubble); border-radius: 5px;
  padding: 1px 6px; font: 12px ui-monospace, monospace; }
.pager { display: flex; align-items: baseline; gap: 14px; }
.pager button { font: inherit; font-size: 13px; padding: 4px 13px;
  border-radius: 999px; border: 1px solid var(--border);
  background: var(--surface); color: var(--ink-2); cursor: pointer; }
.pager button:hover:not([disabled]) { color: var(--ink); }
.pager button[disabled] { opacity: 0.4; cursor: default; }
input[type=text] { font: inherit; padding: 8px 12px; width: 100%;
  max-width: 340px; border: 1px solid var(--border); border-radius: 8px;
  background: var(--page); color: var(--ink); outline: none; }
input[type=text]:focus { border-color: var(--baseline); }
.btn { font: inherit; font-weight: 600; font-size: 13px; padding: 8px 16px;
  border-radius: 8px; border: none; background: var(--accent);
  color: #fff; cursor: pointer; }
.btn[disabled] { opacity: 0.5; }
.btn.quiet { background: var(--surface); color: var(--ink-2);
  border: 1px solid var(--border); font-weight: 500; }
.btn.quiet:hover { color: var(--ink); }
.mergerow { display: flex; align-items: center; justify-content:
  space-between; gap: 10px; padding: 7px 0; border-bottom: 1px solid
  var(--grid); font-size: 13px; }
.mergerow:last-child { border-bottom: none; }
@media (max-width: 640px) { .bubble { max-width: 94%; } }
"""

PAGES = [("index", "Stats"), ("memories", "Memories"),
         ("people", "People"), ("superlatives", "Superlatives")]


def nav(active):
    links = "".join(
        f'<a class="lnk{" on" if p == active else ""}" '
        f'href="{p}.html">{label}</a>' for p, label in PAGES)
    return (f'<nav><a class="wordmark" href="memories.html">Message Stats</a>{links}'
            f'</nav>')


def page(title, active, body):
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{esc(title)}</title><style>{CSS}</style></head><body>'
        f'<div class="shell">{nav(active)}{body}'
        '<div class="footer">Message Stats · generated locally · nothing here ever '
        'leaves this computer</div></div></body></html>')


def spark_svg(series, w=150, h=30, color="var(--accent)"):
    if not series or max(series) == 0:
        return ""
    mx = max(series)
    n = len(series)
    pts = " ".join(f"{(i * (w - 2) / max(n - 1, 1)) + 1:.1f},"
                   f"{h - 1 - (v / mx) * (h - 4):.1f}"
                   for i, v in enumerate(series))
    return (f'<svg class="spark" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}"><polyline points="{pts}" fill="none" '
            f'stroke="{color}" stroke-width="1.5" '
            f'stroke-linejoin="round"/></svg>')


def bubbles(lines, max_lines=12):
    out = ['<div class="thread">']
    last_who = None
    for ln in lines[:max_lines]:
        who, text = ln.get("who", ""), ln.get("text", "")
        if not text:
            continue
        me = who == "Me"
        if who != last_who and not me:
            out.append(f'<div class="who">{esc(who)}</div>')
        elif who != last_who and me:
            out.append('<div class="who me">you</div>')
        out.append(f'<div class="bubble {"me" if me else "them"}">'
                   f'{esc(text)}</div>')
        last_who = who
    out.append("</div>")
    return "".join(out)


def _sect(kicker, title, sub=""):
    s = f'<section><div class="kicker">{esc(kicker)}</div>' \
        f'<h2 class="sect">{esc(title)}</h2>'
    if sub:
        s += f'<div class="sect-sub">{esc(sub)}</div>'
    return s


def memory_card(date_label, chat, lines, caption, max_lines=9):
    cap = (f'<div class="caption">{esc(clean(caption))}</div>'
           if caption else "")
    return (f'<div class="card"><div class="meta-line">'
            f'<span class="name-serif">{esc(date_label)}</span>'
            f'<span class="badge">{esc(chat)}</span></div>'
            f'{bubbles(lines, max_lines)}{cap}</div>')


# ------------------------------------------------------------ memories page
def render_memories(d):
    t = d["totals"]
    total = t["sent"] + t["recv"]
    # pre-render each day's cards server-side; the pager just swaps HTML
    days_payload = []
    for day in d.get("days", []):
        cards = [memory_card(y["date"], y["chat"], y["lines"],
                             y.get("caption")) for y in day["years"]]
        cards += [memory_card(m["date"], m["chat"], m["lines"],
                              m.get("caption")) for m in day.get("finds", [])]
        if not cards:
            cards = ['<div class="notice">A quiet day, every year it '
                     'happened.</div>']
        days_payload.append({"label": day["label"],
                             "html": '<div class="grid cols2">'
                                     + "".join(cards) + "</div>"})

    body = [f'''
<h1 class="display">Every message you&rsquo;ve kept.</h1>
<div class="lede">{total:,} messages with {t["chats1on1"]:,} people since
{esc(t["firstDate"])}, remembered one day at a time. All of it lives on
this computer, and nowhere else.</div>''']

    body.append('<section><div class="kicker">On this day</div>'
                '<div class="pager"><h2 class="sect" id="day-label"></h2>'
                '<button id="prev" title="earlier">&larr; earlier</button>'
                '<button id="next" title="later">later &rarr;</button></div>'
                '<div class="sect-sub">The same date, across the years. '
                'Step back through the last month of days.</div>'
                '<div id="day-body"></div></section>')

    for cat in d.get("archive", []):
        if not cat.get("items"):
            continue
        body.append(_sect(cat.get("kicker", ""), cat["title"],
                          cat.get("sub", "")))
        body.append('<div class="grid cols2">')
        for it in cat["items"]:
            body.append(memory_card(it["date"], it["chat"], it["lines"],
                                    it.get("caption")))
        body.append("</div></section>")

    body.append("<script>const DAYS=" + json.dumps(days_payload) + """;
let i = 0;
const lab = document.getElementById('day-label');
const bod = document.getElementById('day-body');
const prev = document.getElementById('prev');
const next = document.getElementById('next');
function show() {
  lab.textContent = DAYS[i].label;
  bod.innerHTML = DAYS[i].html;
  prev.disabled = i >= DAYS.length - 1;
  next.disabled = i <= 0;
}
prev.onclick = () => { if (i < DAYS.length - 1) { i++; show(); } };
next.onclick = () => { if (i > 0) { i--; show(); } };
if (DAYS.length) show();
</script>""")
    return page("Memories · Message Stats", "memories", "".join(body))


# --------------------------------------------------------------- people page
PEOPLE_JS = """
const API = 'http://127.0.0.1:8765';
async function call(path, body) {
  const r = await fetch(API + path, {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body)});
  if (!r.ok) throw new Error((await r.json()).error || r.status);
  return r.json();
}
function offline(el) {
  el.textContent = 'The local AI isn\\u2019t running. Start it with: ' +
    'python3 local_ai.py serve';
}
function profileCard(p) {
  const div = document.createElement('div');
  div.className = 'card';
  const quirks = (p.quirks || []).join(' \\u00b7 ');
  div.innerHTML = '<div class="meta-line"><span class="name-serif"></span>' +
    '<span class="badge"></span></div>' +
    '<div class="body2" style="margin-top:8px"></div>' +
    (quirks ? '<hr class="hr"><div class="small"></div>' : '');
  div.querySelector('.name-serif').textContent = p.name;
  div.querySelector('.badge').textContent = p.vibe || '';
  div.querySelector('.body2').textContent = p.summary || '';
  if (quirks) div.querySelector('.small:last-child').textContent = quirks;
  return div;
}
const pbtn = document.getElementById('pgo');
pbtn.onclick = async () => {
  const name = document.getElementById('pname').value.trim();
  const note = document.getElementById('pnote');
  if (!name) return;
  pbtn.disabled = true;
  note.textContent = 'reading your history with ' + name +
    '\\u2026 (30\\u201390s)';
  try {
    const p = await call('/profile', {name});
    document.getElementById('profiles').prepend(profileCard(p));
    note.textContent = 'saved. it will be part of every future rebuild.';
  } catch (e) {
    if (String(e).includes('fetch')) offline(note);
    else note.textContent = 'could not do it: ' + e.message;
  }
  pbtn.disabled = false;
};
async function merge(names, el) {
  try {
    await call('/merge', {names});
    el.innerHTML = '<span class="small">merged as \\u201c' + names[0] +
      '\\u201d. applies on the next rebuild.</span>';
  } catch (e) {
    if (String(e).includes('fetch')) offline(el);
    else el.textContent = 'failed: ' + e.message;
  }
}
document.querySelectorAll('.mergebtn').forEach(b => {
  b.onclick = () => merge(JSON.parse(b.dataset.names), b.parentElement);
});
document.getElementById('mgo').onclick = () => {
  const raw = document.getElementById('mnames').value;
  const names = raw.split(',').map(s => s.trim()).filter(Boolean);
  const note = document.getElementById('mnote');
  if (names.length < 2) { note.textContent =
    'give at least two names, separated by commas.'; return; }
  merge(names, note);
};
"""


def render_people(d):
    body = ['<h1 class="display">Your people, in a paragraph.</h1>'
            '<div class="lede">Close reads of the people you text most, '
            'written on this computer by a model that read the room. '
            'Ask for anyone else by name.</div>']

    body.append(_sect("New", "Request a close read",
                      "Needs the local AI running: python3 local_ai.py "
                      "serve"))
    body.append('<div class="card" style="max-width:520px">'
                '<input type="text" id="pname" placeholder="Their name, as '
                'it appears in your chats">'
                '<div style="margin-top:10px"><button class="btn" id="pgo">'
                'Write it</button></div>'
                '<div class="small" id="pnote" style="margin-top:8px">'
                '</div></div></section>')

    body.append(_sect("Close reads", "The regulars"))
    body.append('<div class="grid cols2" id="profiles">')
    for p in d.get("profiles", []):
        card = [f'<div class="card"><div class="meta-line">'
                f'<span class="name-serif">{esc(p["name"])}</span>'
                f'<span class="badge">{esc(clean(p.get("vibe", "")))}'
                f'</span></div>']
        if p.get("spark"):
            card.append(spark_svg(p["spark"]))
        card.append(f'<div class="body2" style="margin-top:8px">'
                    f'{esc(clean(p.get("summary", "")))}</div>')
        if p.get("quirks"):
            card.append('<hr class="hr"><div class="small">'
                        + " · ".join(esc(clean(q))
                                     for q in p["quirks"][:3])
                        + "</div>")
        card.append("</div>")
        body.append("".join(card))
    body.append("</div></section>")

    body.append(_sect("One person, many names", "Merge identities",
                      "The same friend on iMessage, Instagram and Google "
                      "Chat can be folded into one person."))
    rows = []
    for s in d.get("suggestions", [])[:14]:
        names_json = esc(json.dumps(s))
        rows.append(f'<div class="mergerow"><span>{esc(" · ".join(s))}'
                    f'</span><button class="btn quiet mergebtn" '
                    f"data-names='{names_json}'>Merge</button></div>")
    manual = ('<hr class="hr"><div class="small" style="margin-bottom:8px">'
              'Or type any names yourself; the first becomes the display '
              'name.</div>'
              '<input type="text" id="mnames" placeholder="Ana Silva, '
              'ana.silva, Ana Silva Marques">'
              '<div style="margin-top:10px"><button class="btn" id="mgo">'
              'Merge these</button></div>'
              '<div class="small" id="mnote" style="margin-top:8px"></div>')
    body.append('<div class="card">'
                + ("".join(rows) if rows else
                   '<div class="small">No likely duplicates spotted.</div>')
                + manual + "</div></section>")

    body.append(f"<script>{PEOPLE_JS}</script>")
    return page("People · Message Stats", "people", "".join(body))


# --------------------------------------------------------- superlatives page
def render_superlatives(d):
    body = ['<h1 class="display">The yearbook.</h1>'
            '<div class="lede">Awards decided by the numbers, and by a '
            'model that has read every message you two ever sent. Decided '
            'locally; contestable never.</div>']
    stat = [a for a in d.get("awards", []) if a.get("kind") == "stat"]
    ai = [a for a in d.get("awards", []) if a.get("kind") == "ai"]
    if stat:
        body.append(_sect("By the numbers", "Measured superlatives"))
        body.append('<div class="grid cols3">')
        for a in stat:
            body.append(
                f'<div class="card award"><div class="cat">{esc(a["title"])}'
                f'</div><div class="winner">{esc(a["winner"])}</div>'
                f'<div class="val">{esc(a.get("value", ""))}</div>'
                f'<div class="why">{esc(clean(a.get("why", "")))}</div>'
                f'</div>')
        body.append("</div></section>")
    if ai:
        body.append(_sect("By the vibes", "Judged superlatives",
                          "A local model read the receipts."))
        body.append('<div class="grid cols2">')
        for a in ai:
            ru = (f'<div class="ru">runner-up: {esc(a["runnerUp"])}</div>'
                  if a.get("runnerUp") else "")
            body.append(
                f'<div class="card award"><div class="cat">{esc(a["title"])}'
                f'</div><div class="winner">{esc(a["winner"])}</div>'
                f'<div class="why">{esc(clean(a.get("why", "")))}</div>'
                f'{ru}</div>')
        body.append("</div></section>")
    if not stat and not ai:
        body.append('<div class="notice">No awards yet. Run the build with '
                    'Ollama running.</div>')
    return page("Superlatives · Message Stats", "superlatives", "".join(body))
