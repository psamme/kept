#!/usr/bin/env python3
"""
Build "Message Stats" — a multi-page, fully local app over your message history.

Pages: Home (on this day, pulse), People (drift/rising/rekindled/arcs/
profiles/merge), Superlatives (stat + AI awards), Moments (semantic mining),
Graph (who knows who, matchmaking), Stats (the original dashboard).

PRIVACY: all analysis is local. LLM/embedding calls go to Ollama on
127.0.0.1. Output pages contain message excerpts — they are local files,
like chat.db itself. stdout prints only counts.

Usage:
  python3 build_app.py [--instagram DIR] [--gchat DIR --me EMAIL]
  python3 build_app.py --demo --quick        # fast fake-data test
"""

import argparse
import json
import os
import random
import re
import sys
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import analyze_messages as am  # noqa: E402
import local_ai as lai         # noqa: E402
import message_stats_pages as kp        # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
RNG = random.Random(11)
SEASONS = {12: "Winter", 1: "Winter", 2: "Winter", 3: "Spring", 4: "Spring",
           5: "Spring", 6: "Summer", 7: "Summer", 8: "Summer", 9: "Fall",
           10: "Fall", 11: "Fall"}


def era(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{SEASONS[m]} {y}"


def dur(s):
    if s is None:
        return "—"
    if s < 60:
        return f"{s:.0f}s"
    if s < 3600:
        return f"{s / 60:.0f}m"
    return f"{s / 3600:.0f}h {s % 3600 / 60:.0f}m"


def is_named(name):
    return bool(name) and name != "Unknown" and "@" not in name \
        and any(c.isalpha() for c in name) and not name.startswith("chat") \
        and len(re.sub(r"[\d\s+()-]", "", name)) >= 2


def month_key(ts):
    return datetime.fromtimestamp(ts).strftime("%Y-%m")


def downsample(series, n=28):
    if len(series) <= n:
        return series
    step = len(series) / n
    return [sum(series[int(i * step):int((i + 1) * step)])
            for i in range(n)]


# ------------------------------------------------------------- person pass
def person_pass(msgs, meta, contacts):
    real = sorted((m for m in msgs if m.tapback == 0), key=lambda m: m.ts)
    by_chat = defaultdict(list)
    for m in real:
        by_chat[m.chat_key].append(m)

    def blank():
        return {"total": 0, "dm": 0, "dm_out": 0, "group_msgs": 0,
                "monthly": Counter(), "first": None, "last": None,
                "platforms": set(), "groups": set(), "words": 0,
                "tmsgs": 0, "emojis": 0, "night": 0, "doubles": 0,
                "replies": [], "their_lines": [], "my_lines": [],
                "group_lines": []}

    people = defaultdict(blank)

    def keep_line(bucket, ts, who, text, cap):
        if text and len(bucket) < cap:
            bucket.append((ts, who, text.strip()[:220]))
        elif text and RNG.random() < 0.05:
            bucket[RNG.randrange(len(bucket))] = (ts, who,
                                                  text.strip()[:220])

    for key, cm in by_chat.items():
        info = meta.get(key, {})
        if not info:
            continue
        if not info.get("is_group"):
            label = (info["label"] and am.display_name(info["label"],
                                                       contacts)) \
                or next((am.display_name(p, contacts)
                         for p in info["participants"]), None)
            if not label:
                continue
            p = people[label]
            prev = None
            for m in cm:
                p["total"] += 1
                p["dm"] += 1
                p["monthly"][month_key(m.ts)] += 1
                p["platforms"].add(m.platform)
                p["first"] = min(p["first"] or m.ts, m.ts)
                p["last"] = max(p["last"] or 0, m.ts)
                if m.from_me:
                    p["dm_out"] += 1
                    keep_line(p["my_lines"], m.ts, "Me", m.body, 120)
                else:
                    keep_line(p["their_lines"], m.ts, label, m.body, 400)
                    if m.f:
                        p["words"] += len(m.f[0])
                        p["tmsgs"] += 1
                        p["emojis"] += len(m.f[1])
                    hr = datetime.fromtimestamp(m.ts).hour
                    if 1 <= hr <= 4:
                        p["night"] += 1
                if prev is not None:
                    gap = m.ts - prev.ts
                    if not m.from_me and prev.from_me and gap <= am.CONVO_GAP:
                        p["replies"].append(gap)
                    elif not m.from_me and not prev.from_me \
                            and 600 < gap <= am.CONVO_GAP:
                        p["doubles"] += 1
                prev = m
        else:
            glabel = info["label"] or "group"
            for m in cm:
                if m.from_me or not m.sender:
                    continue
                name = am.display_name(m.sender, contacts)
                if not is_named(name):
                    continue
                p = people[name]
                p["total"] += 1
                p["group_msgs"] += 1
                p["monthly"][month_key(m.ts)] += 1
                p["platforms"].add(m.platform)
                p["groups"].add(glabel)
                p["first"] = min(p["first"] or m.ts, m.ts)
                p["last"] = max(p["last"] or 0, m.ts)
                if m.f:
                    p["words"] += len(m.f[0])
                    p["tmsgs"] += 1
                    p["emojis"] += len(m.f[1])
                keep_line(p["group_lines"], m.ts, name, m.body, 60)
    return {n: p for n, p in people.items() if is_named(n)}, by_chat


def monthly_series(p):
    if not p["monthly"]:
        return []
    keys = sorted(p["monthly"])
    cur, out = datetime.strptime(keys[0], "%Y-%m"), []
    end = datetime.strptime(keys[-1], "%Y-%m")
    from datetime import timedelta
    while cur <= end:
        out.append(p["monthly"].get(cur.strftime("%Y-%m"), 0))
        cur = (cur.replace(day=28) + timedelta(days=5)).replace(day=1)
    return out


# ---------------------------------------------------------- drift detection
def drift_sections(people):
    now = datetime.now().timestamp()
    fading, rising, rekindled = [], [], []
    this_ym = datetime.now().strftime("%Y-%m")
    for name, p in people.items():
        if p["total"] < 200 or not p["first"]:
            continue
        series = monthly_series(p)
        peak = max(series) if series else 0
        peak_ym = max(p["monthly"], key=p["monthly"].get)
        recent = sum(series[-3:])
        last_dt = datetime.fromtimestamp(p["last"])
        card = {
            "name": name,
            "badge": "last talked " + last_dt.strftime("%b %Y"),
            "sub": f"{p['total']:,} messages · peak {era(peak_ym)}",
            "spark": downsample(series),
            "_vol": p["total"],
        }
        days_quiet = (now - p["last"]) / 86400
        if peak >= 40 and days_quiet > 75 and recent <= max(3, peak * 0.03):
            fading.append(card)
        elif (now - p["first"]) < 400 * 86400 and p["total"] >= 150:
            card["badge"] = "since " + datetime.fromtimestamp(
                p["first"]).strftime("%b %Y")
            rising.append(card)
        else:
            # rekindled: a >=6 month dead zone, then real volume again
            months = sorted(p["monthly"])
            gap_end = None
            for a, b in zip(months, months[1:]):
                da = datetime.strptime(a, "%Y-%m")
                db = datetime.strptime(b, "%Y-%m")
                if (db - da).days >= 185 and \
                        sum(v for k, v in p["monthly"].items() if k <= a) \
                        >= 150 and \
                        sum(v for k, v in p["monthly"].items() if k >= b) \
                        >= 80:
                    gap_end = b
            if gap_end and gap_end >= this_ym[:4]:
                card["badge"] = "back since " + era(gap_end)
                rekindled.append(card)
    fading.sort(key=lambda c: -c["_vol"])
    rising.sort(key=lambda c: -c["_vol"])
    rekindled.sort(key=lambda c: -c["_vol"])
    return fading[:9], rising[:6], rekindled[:6]


# ------------------------------------------------------------------- graph
def build_graph(people, meta, contacts):
    nodes = sorted((n for n in people), key=lambda n: -people[n]["total"])
    nodes = nodes[:40]
    node_set = set(nodes)
    weights = Counter()
    edge_groups = defaultdict(list)
    for key, info in meta.items():
        if not info.get("is_group"):
            continue
        parts = {am.display_name(p, contacts) for p in info["participants"]}
        parts = sorted(parts & node_set)
        if not 2 <= len(parts) <= 30:
            continue
        glabel = info["label"] or "unnamed group"
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                pair = (parts[i], parts[j])
                weights[pair] += 1
                if len(edge_groups[pair]) < 3:
                    edge_groups[pair].append(glabel)
    # label propagation for communities
    labels = {n: i for i, n in enumerate(nodes)}
    neigh = defaultdict(list)
    for (a, b), w in weights.items():
        neigh[a].append((b, w))
        neigh[b].append((a, w))
    for _ in range(8):
        for n in sorted(nodes, key=lambda _: RNG.random()):
            if not neigh[n]:
                continue
            tally = Counter()
            for other, w in neigh[n]:
                tally[labels[other]] += w
            labels[n] = tally.most_common(1)[0][0]
    comm_ids = [c for c, _ in Counter(labels.values()).most_common(8)]
    remap = {c: i for i, c in enumerate(comm_ids)}
    graph = {
        "nodes": [{"id": n, "n": people[n]["total"],
                   "c": remap.get(labels[n], 7)} for n in nodes],
        "edges": [{"a": a, "b": b, "w": w} for (a, b), w in weights.items()],
    }
    # community legend: name each circle by its most-shared group
    comms = []
    palette = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4",
               "#008300", "#4a3aa7", "#e34948"]
    for cid in comm_ids:
        members = [n for n in nodes if labels[n] == cid]
        if len(members) < 2:
            continue
        gl = Counter()
        for (a, b), gs in edge_groups.items():
            if a in members and b in members:
                gl.update(gs)
        label = gl.most_common(1)[0][0] if gl else members[0]
        comms.append({"label": str(label)[:28], "color":
                      palette[remap[cid] % len(palette)]})
    bridges = []
    for n in nodes:
        spanned = {labels[o] for o, _ in neigh[n]} - {labels[n]}
        if len(spanned) >= 2 and len(neigh[n]) >= 3:
            bridges.append({"name": n, "_k": len(spanned),
                            "desc": f"links {len(spanned) + 1} circles · "
                                    f"{len(neigh[n])} shared-chat ties"})
    bridges.sort(key=lambda b: -b["_k"])
    return graph, comms, bridges[:6], weights


# ------------------------------------------------------------- stat awards
def stat_awards(people):
    import statistics
    awards = []

    def add(title, pick, value_fn, why, key, reverse, minimum):
        cand = [(n, p) for n, p in people.items() if pick(p)]
        if not cand:
            return
        cand.sort(key=lambda np: key(np[1]), reverse=reverse)
        n, p = cand[0]
        awards.append({"kind": "stat", "title": title, "winner": n,
                       "value": value_fn(p), "why": why})

    med = lambda xs: statistics.median(xs) if xs else None
    add("The flash", lambda p: len(p["replies"]) >= 40,
        lambda p: f"median reply {dur(med(p['replies']))}",
        "no one gets back to you faster", lambda p: med(p["replies"]),
        False, 0)
    add("Leaves you on read", lambda p: len(p["replies"]) >= 40,
        lambda p: f"median reply {dur(med(p['replies']))}",
        "worth the wait, presumably", lambda p: med(p["replies"]), True, 0)
    add("The novelist", lambda p: p["tmsgs"] >= 150,
        lambda p: f"{p['words'] / max(p['tmsgs'], 1):.1f} words per message",
        "never met a thought they didn't finish",
        lambda p: p["words"] / max(p["tmsgs"], 1), True, 0)
    add("Emoji maximalist", lambda p: p["tmsgs"] >= 150,
        lambda p: f"{100 * p['emojis'] / max(p['tmsgs'], 1):.0f} per 100 "
                  f"messages",
        "communicates in hieroglyphics",
        lambda p: p["emojis"] / max(p["tmsgs"], 1), True, 0)
    add("Night owl", lambda p: p["night"] >= 40,
        lambda p: f"{p['night']:,} messages between 1–4am",
        "the 2am dispatches are a lifestyle", lambda p: p["night"], True, 0)
    add("The double-texter", lambda p: p["doubles"] >= 20,
        lambda p: f"{p['doubles']:,} double texts",
        "silence is just an invitation", lambda p: p["doubles"], True, 0)
    add("Group chat engine", lambda p: p["group_msgs"] >= 200,
        lambda p: f"{p['group_msgs']:,} group messages",
        "the reason the chat is never dead",
        lambda p: p["group_msgs"], True, 0)
    add("Day one", lambda p: p["total"] >= 800 and p["first"],
        lambda p: "since " + datetime.fromtimestamp(
            p["first"]).strftime("%b %Y"),
        "been in the archive the longest", lambda p: p["first"], False, 0)
    return awards


# ---------------------------------------------------------------- LLM layer
def ollama_up():
    try:
        with urllib.request.urlopen(lai.OLLAMA + "/api/version",
                                    timeout=5):
            return True
    except Exception:
        return False


def llm_json(system, user, retries=2):
    for attempt in range(retries):
        try:
            out = lai.api("/api/chat", {
                "model": lai.CHAT_MODEL, "stream": False, "format": "json",
                "options": {"num_ctx": 16384},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]})
            return json.loads(out["message"]["content"])
        except Exception:
            if attempt == retries - 1:
                return None
    return None


def sample_lines(bucket, n):
    if len(bucket) <= n:
        chosen = bucket
    else:
        step = len(bucket) / n
        chosen = [bucket[int(i * step)] for i in range(n)]
    return [f"[{datetime.fromtimestamp(ts):%b %Y}] {who}: {text}"
            for ts, who, text in sorted(chosen)]


PROFILE_SYS = (
    "You are analyzing how one of the user's friends texts, from excerpts "
    "('Me' is the user). Be perceptive, specific, and warm — never generic, "
    "never cruel. Return JSON: {\"summary\": \"2-3 sentences about who they "
    "are over text and what the friendship is like\", \"vibe\": \"2-3 word "
    "label\", \"quirks\": [\"three short specific texting quirks\"]}. "
    "Never use em dashes.")

AWARD_SYS = (
    "You are the judge of a friend-group yearbook. From the roster, pick "
    "the best fit for the category. Playful and punchy, quoting or citing "
    "specific evidence from the profiles; affectionate, never cruel about "
    "anything sensitive (health, family, money). Slang like 'ngmi' or "
    "'chopped' is welcome where it fits. Return JSON: {\"winner\": \"name "
    "from roster\", \"runnerUp\": \"name\", \"why\": \"1-2 sentences, "
    "never an em dash\"}")

AI_AWARD_CATS = [
    ("Smartest in the archive", "sharpest mind in the messages — insight, "
     "wit, knowing things"),
    ("Most NGMI", "most gloriously not-gonna-make-it energy — chaotic "
     "decisions, unhinged plans, zero follow-through (affectionate)"),
    ("Most chopped", "most chopped — falls apart in the funniest ways, "
     "constant L-taking, still beloved"),
    ("Funniest", "genuinely funniest texter — timing, absurdity, bits"),
    ("Most unhinged", "most feral, least predictable energy"),
    ("Best vibes", "the one whose messages just feel good to receive"),
    ("The philosopher", "goes deepest — big questions, 2am wisdom"),
    ("Most chaotic planner", "plans that spiral gloriously out of control"),
    ("Most wholesome", "kindest, most supportive presence"),
    ("Driest texter", "one-word replies, lowercase, devastating brevity"),
    ("Most dramatic", "everything is a saga and we love that"),
    ("The therapist", "the one everyone brings their problems to"),
    ("Most likely to be famous", "main character energy, going somewhere"),
    ("Old soul", "texts like they've lived three lives already"),
]

MOMENT_CATS = [
    ("news", "Milestones", "Big news",
     "The announcements, as they landed.",
     ["huge news i got in i got the job acceptance congratulations "
      "celebration"]),
    ("plans", "Out the door", "Adventures in the making",
     "Trips, schemes, and late-night itineraries.",
     ["planning a trip together excited itinerary lets do it"]),
    ("deep", "After midnight", "The 2am talks",
     "Where the conversations went past small talk.",
     ["late night deep conversation about life the future meaning"]),
]


def chunk_lines(chunk_text):
    lines = []
    for raw in chunk_text.split("\n"):
        who, _, text = raw.partition(": ")
        if text:
            lines.append({"who": who, "text": text[:200]})
    return lines


def mine_moments(demo, quick, mega_chats, cache, save_cache):
    import numpy as np
    try:
        vecs, metas, _info = lai.load_index(demo)
    except SystemExit:
        print("  (no embedding index found — skipping moments)")
        return []
    cats = MOMENT_CATS[:2] if quick else MOMENT_CATS
    done = cache.setdefault("moments", {})
    out = []
    kept_total = 0
    for cid, kicker, title, sub, probes in cats:
        if cid in done:
            if done[cid]:
                out.append(done[cid])
            continue
        try:
            embs = lai.embed(probes)
        except Exception:
            break
        qv = np.mean(np.array(embs, dtype=np.float32), axis=0)
        qv /= max(float(np.linalg.norm(qv)), 1e-9)
        scores = vecs @ qv
        order = np.argsort(-scores)
        cand, per_chat = [], Counter()
        for i in order[:400]:
            c = metas[int(i)]
            if c["chat"] in mega_chats or per_chat[c["chat"]] >= 2:
                continue
            per_chat[c["chat"]] += 1
            cand.append(c)
            if len(cand) >= (8 if quick else 18):
                break
        items = []
        for start in range(0, len(cand), 6):
            batch = cand[start:start + 6]
            listing = "\n\n".join(
                f"#{i}\n[{c['chat']} — {c['date']}]\n{c['text'][:800]}"
                for i, c in enumerate(batch))
            res = llm_json(
                "You curate a person's message archive. From the numbered "
                "excerpts, keep ONLY ones that genuinely fit the theme "
                f"'{title}: {sub}' — great ones, not near-misses. For each "
                "keeper write one warm, specific caption (max 18 words, no "
                "em dashes) in second person. Return JSON: {\"keep\": "
                "[{\"i\": <number>, \"caption\": \"...\"}]}", listing)
            for k in (res or {}).get("keep", []):
                try:
                    c = batch[int(k["i"])]
                except (ValueError, IndexError, TypeError, KeyError):
                    continue
                items.append({"chat": c["chat"], "date": c["date"],
                              "caption": str(k.get("caption", ""))[:160],
                              "md": datetime.fromtimestamp(c["ts"])
                              .strftime("%m-%d"),
                              "lines": chunk_lines(c["text"])})
            if len(items) >= (3 if quick else 6):
                break
        cat_out = {"kicker": kicker, "title": title, "sub": sub,
                   "items": items[:6]} if items else None
        done[cid] = cat_out
        save_cache()
        if cat_out:
            out.append(cat_out)
            kept_total += len(items[:6])
        print(f"  moments/{cid}: {len(items[:6])} kept", flush=True)
    return out


# ----------------------------------------------------------------- pipeline
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--skip-llm", action="store_true")
    ap.add_argument("--fresh", action="store_true",
                    help="ignore cached AI results from a prior run")
    ap.add_argument("--instagram", metavar="DIR")
    ap.add_argument("--ig-me", metavar="NAME")
    ap.add_argument("--gchat", metavar="DIR")
    ap.add_argument("--me", metavar="EMAIL")
    args = ap.parse_args()

    out_dir = os.path.join(BASE, "app_demo" if args.demo else "app")
    os.makedirs(out_dir, exist_ok=True)

    # resumable AI cache: a killed run picks up where it left off
    cache_path = os.path.join(out_dir, "_cache.json")
    cache = {}
    if not args.fresh and os.path.exists(cache_path):
        try:
            with open(cache_path, encoding="utf-8") as f:
                cache = json.load(f)
            print("Resuming from cached AI results", flush=True)
        except Exception:
            cache = {}

    def save_cache():
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)

    print("Loading messages…", flush=True)
    msgs, meta, contacts = lai.gather(args)
    am.merge_person_chats(msgs, meta, contacts)
    platforms = sorted({m.platform for m in msgs})
    print(f"  {len(msgs):,} messages, {len(meta):,} chats", flush=True)

    print("Computing stats…", flush=True)
    views = am.build_views(msgs, meta, contacts, platforms,
                           am.PINNED_GROUPS)
    all_stats = views[0]["stats"]
    totals = all_stats["totals"]

    print("Person pass…", flush=True)
    people, by_chat = person_pass(msgs, meta, contacts)
    print(f"  {len(people):,} named people", flush=True)

    awards = stat_awards(people)

    # mega group chats (spaces) to keep out of "moments"
    mega_chats = set()
    for key, info in meta.items():
        if info.get("is_group") and len(info["participants"]) > 30:
            if info.get("label"):
                mega_chats.add(info["label"])

    # merge suggestions: same first name, different platforms
    firsts = defaultdict(list)
    for n, p in people.items():
        if p["total"] >= 50:
            firsts[n.split()[0].lower()].append(n)
    suggestions = []
    for group in firsts.values():
        if 2 <= len(group) <= 3:
            plats = [people[n]["platforms"] for n in group]
            if any(a.isdisjoint(b) for i, a in enumerate(plats)
                   for b in plats[i + 1:]):
                suggestions.append(sorted(group))

    # memories: same-date-across-years cards for a 30-day window
    from datetime import timedelta
    now = datetime.now()
    wanted = {}
    for off in range(30):
        dt = now - timedelta(days=off)
        wanted[(dt.month, dt.day)] = off
    day_buckets = defaultdict(list)
    for m in msgs:
        if m.tapback != 0 or not m.body:
            continue
        dt = datetime.fromtimestamp(m.ts)
        off = wanted.get((dt.month, dt.day))
        if off is None or dt.year >= now.year:
            continue
        day_buckets[(off, dt.year, m.chat_key)].append(m)
    per_day = defaultdict(lambda: defaultdict(list))
    for (off, year, key), ms in day_buckets.items():
        per_day[off][year].append((key, ms))
    days = []
    for off in range(30):
        dt = now - timedelta(days=off)
        years_out = []
        for year in sorted(per_day.get(off, {}), reverse=True):
            key, ms = max(per_day[off][year], key=lambda km: len(km[1]))
            if len(ms) < 4:
                continue
            ms.sort(key=lambda m: m.ts)
            label = lai.chat_label(key, meta, contacts)
            lines = [{"who": "Me" if m.from_me else
                      am.display_name(m.sender, contacts)
                      if m.sender else label,
                      "text": m.body.strip()[:180]} for m in ms[:10]]
            years_out.append({"year": year, "chat": label,
                              "date": datetime(year, dt.month, dt.day)
                              .strftime("%B %-d, %Y"),
                              "lines": lines, "caption": ""})
        days.append({"label": dt.strftime("%B %-d"),
                     "key": dt.strftime("%m-%d"),
                     "years": years_out[:4], "finds": []})

    top_dm = sorted((n for n, p in people.items() if p["dm"] >= 200),
                    key=lambda n: -people[n]["dm"])

    # ---------------- LLM passes ----------------
    profiles = []
    use_llm = not args.skip_llm and ollama_up()
    if not use_llm:
        print("Ollama not reachable — skipping AI sections", flush=True)
        moments = []
    else:
        prof_names = top_dm[:4] if args.quick else top_dm[:22]
        print(f"LLM: profiles for {len(prof_names)} people…", flush=True)
        cached_profiles = {c["name"]: c for c in cache.get("profiles", [])}
        for n in prof_names:
            if n in cached_profiles:
                profiles.append(cached_profiles[n])
                continue
            p = people[n]
            lines = sample_lines(p["their_lines"], 26) \
                + sample_lines(p["my_lines"], 6) \
                + sample_lines(p["group_lines"], 8)
            res = llm_json(PROFILE_SYS, f"Friend: {n}\n\nExcerpts:\n"
                           + "\n".join(lines)[:9000])
            if res and res.get("summary"):
                profiles.append({
                    "name": n, "summary": str(res["summary"])[:600],
                    "vibe": str(res.get("vibe", ""))[:40],
                    "quirks": [str(q)[:80] for q in
                               (res.get("quirks") or [])[:3]],
                    "spark": downsample(monthly_series(p)),
                })
                cache["profiles"] = profiles
                save_cache()
        print(f"  {len(profiles)} profiles", flush=True)

        roster = "\n\n".join(
            f"{p['name']} ({p['vibe']}): {p['summary']} "
            f"Quirks: {'; '.join(p['quirks'])}" for p in profiles)
        cats = AI_AWARD_CATS[:4] if args.quick else AI_AWARD_CATS
        print(f"LLM: {len(cats)} judged awards…", flush=True)
        names_ok = {p["name"] for p in profiles}
        cached_awards = {a["title"]: a for a in cache.get("ai_awards", [])}
        ai_awards = []
        for title, desc in cats:
            if title in cached_awards:
                ai_awards.append(cached_awards[title])
                continue
            res = llm_json(AWARD_SYS, f"Category: {title} — {desc}\n\n"
                           f"Roster:\n{roster}"[:12000])
            if res and res.get("winner") in names_ok:
                ai_awards.append({"kind": "ai", "title": title,
                                  "winner": res["winner"],
                                  "runnerUp":
                                      str(res.get("runnerUp", ""))[:60],
                                  "why": str(res.get("why", ""))[:300]})
                cache["ai_awards"] = ai_awards
                save_cache()
        awards.extend(ai_awards)

        print("LLM: memory captions (3 most recent days)…", flush=True)
        otd_cap = cache.setdefault("otd_captions", {})
        for day in days[:3]:
            for y in day["years"]:
                ck = f"{day['key']}:{y['year']}"
                if ck in otd_cap:
                    y["caption"] = otd_cap[ck]
                    continue
                res = llm_json(
                    "Write ONE warm, specific one-line caption (max 16 "
                    "words, second person, no em dashes) for this snippet "
                    "from the user's message archive. Return JSON: "
                    "{\"caption\": \"...\"}",
                    f"[{y['chat']}, {y['date']}]\n"
                    + "\n".join(f"{ln['who']}: {ln['text']}"
                                for ln in y["lines"]))
                y["caption"] = str((res or {}).get("caption", ""))[:160]
                otd_cap[ck] = y["caption"]
                save_cache()

        print("LLM: mining moments…", flush=True)
        moments = mine_moments(args.demo, args.quick, mega_chats,
                               cache, save_cache)

    # ---------------- render ----------------
    # fold mined moments into their matching day in the memory pager
    day_by_key = {d["key"]: d for d in days}
    for cat in moments:
        for it in cat["items"]:
            target = day_by_key.get(it.get("md"))
            if target:
                target["finds"].append(it)

    n_moments = sum(len(c["items"]) for c in moments)
    data = {
        "totals": totals,
        "days": days,
        "archive": moments,
        "profiles": profiles, "awards": awards,
        "suggestions": suggestions,
    }

    pages = {
        "memories.html": kp.render_memories(data),
        "people.html": kp.render_people(data),
        "superlatives.html": kp.render_superlatives(data),
    }
    for stale in ("graph.html", "moments.html"):
        try:
            os.remove(os.path.join(out_dir, stale))
        except OSError:
            pass
    # stats page = existing dashboard with the Kept nav injected
    with open(os.path.join(BASE, "dashboard_template.html"),
              encoding="utf-8") as f:
        tpl = f.read()
    nav_css = ("<style>.knav{max-width:1060px;margin:-6px auto 26px;"
               "display:flex;gap:22px;align-items:baseline;padding-bottom:"
               "16px;border-bottom:1px solid var(--grid)}.knav .wm{font:600 "
               "21px/1 'Iowan Old Style',Palatino,Georgia,serif;"
               "text-decoration:none}.knav a.l{color:var(--muted);"
               "text-decoration:none;font-size:12.5px;text-transform:"
               "uppercase;letter-spacing:.09em}.knav a.l:hover{color:"
               "var(--ink-2)}.knav a.l.on{color:var(--ink);border-bottom:"
               "2px solid var(--s1)}</style>")
    nav_html = ('<div class="knav"><a class="wm" href="memories.html">Message Stats'
                '</a>'
                + "".join(f'<a class="l{" on" if p == "index" else ""}" '
                          f'href="{p}.html">{label}</a>'
                          for p, label in kp.PAGES) + "</div>")
    plat_labels = {"imessage": "iMessage", "gchat": "Google Chat",
                   "instagram": "Instagram"}
    stats_html = tpl.replace("__DATA__", json.dumps(
        {"generated": datetime.now().strftime("%B %-d, %Y"),
         "platforms": [plat_labels.get(p, p.title()) for p in platforms],
         "views": views}))
    stats_html = stats_html.replace("<body>", "<body>" + nav_css + nav_html,
                                    1)
    pages["index.html"] = stats_html

    for fname, html_out in pages.items():
        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as f:
            f.write(html_out)

    day_cards = sum(len(d["years"]) + len(d["finds"]) for d in days)
    print(f"\nMessage Stats built → {out_dir}/index.html")
    print(f"  profiles {len(profiles)} · awards {len(awards)} · archive "
          f"finds {n_moments} · memory cards {day_cards} across "
          f"{len(days)} days · suggestions {len(suggestions)}")


if __name__ == "__main__":
    main()
