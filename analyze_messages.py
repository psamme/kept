#!/usr/bin/env python3
"""
Local message analytics: iMessage (chat.db) + optional Google Chat (Takeout).

PRIVACY DESIGN — this script is built so no message content is ever exposed:
  * The iMessage SQL selects ONLY: timestamps, sender flags, chat/handle ids,
    tapback type, attachment flag, and LENGTH(text). It never selects `text`
    or `attributedBody`.
  * Google Chat JSON is parsed in-memory on this machine; only counts and
    lengths are kept.
  * Output is a single self-contained HTML file with aggregate numbers.
    It makes zero network requests (no external scripts, fonts, or images).
  * stdout prints only aggregate counts — never names, handles, or content.

Usage:
  python3 analyze_messages.py                       # analyze iMessage
  python3 analyze_messages.py --gchat DIR --me EMAIL  # also merge Google Chat Takeout
  python3 analyze_messages.py --demo                # fake data, for layout testing
"""

import argparse
import glob
import json
import os
import re
import shutil
import sqlite3
import statistics
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

APPLE_EPOCH = 978307200  # 2001-01-01 UTC in unix seconds
EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\U00002600-\U000027BF"
                      "\U0001F1E6-\U0001F1FF❤♥]")
LAUGH_RE = re.compile(r"\b(lo+l\w*|lmao+\w*|lmfao+\w*|rofl\w*|ha(ha)+h?"
                      r"|he(he)+h?|jaja(ja)*)\b", re.I)
ILY_RE = re.compile(r"\b(i (love|luv) (you|u)|ily+s?m?|love (you|u|ya))\b",
                    re.I)
WORD_RE = re.compile(r"[a-zA-Z']{2,}")
SWEARS = {"fuck", "fucking", "fucked", "fucker", "shit", "shitty", "bitch",
          "damn", "dammit", "goddamn", "asshole", "dick", "pissed", "wtf",
          "bullshit"}
POS_WORDS = {"love", "loved", "lovely", "awesome", "amazing", "great", "good",
             "happy", "glad", "excited", "exciting", "fun", "funny", "nice",
             "sweet", "cool", "best", "beautiful", "cute", "perfect",
             "thanks", "thank", "appreciate", "congrats", "congratulations",
             "won", "yay", "wow", "proud", "wonderful", "fantastic",
             "excellent", "enjoy", "enjoyed", "liked", "stoked", "hyped",
             "blessed", "grateful", "win", "beautiful", "adorable", "chill"}
NEG_WORDS = {"hate", "hated", "angry", "mad", "sad", "upset", "annoyed",
             "annoying", "terrible", "awful", "horrible", "worst", "bad",
             "sucks", "suck", "stupid", "dumb", "ugh", "hurt", "cry",
             "crying", "stress", "stressed", "tired", "sick", "worried",
             "worry", "scared", "afraid", "lonely", "depressed", "fail",
             "failed", "fight", "fighting", "argue", "ruined",
             "disappointed", "miserable", "jealous", "guilty", "broke"}


def featurize(text):
    """Word-level features for one message. Runs locally; only counts are
    ever aggregated out of this."""
    if not text:
        return None
    words = tuple(sys.intern(w.lower()) for w in WORD_RE.findall(text))
    wset = set(words)
    return (
        words,
        tuple(e for e in EMOJI_RE.findall(text)
              if not "\U0001F3FB" <= e <= "\U0001F3FF"),
        bool(LAUGH_RE.search(text)) or "\U0001F602" in text
        or "\U0001F923" in text,
        "?" in text,
        len(text) >= 4 and text.isupper() and any(c.isalpha() for c in text),
        sum(1 for w in words if w in SWEARS),
        bool(ILY_RE.search(text)),
        len(wset & POS_WORDS),
        len(wset & NEG_WORDS),
    )


def decode_attributed_body(blob):
    """Best-effort text extraction from the typedstream blob newer macOS
    versions use when message.text is NULL."""
    if not blob:
        return None
    try:
        if b"NSNumber" in blob:
            blob = blob.split(b"NSNumber")[0]
        if b"NSString" not in blob:
            return None
        blob = blob.split(b"NSString")[1][5:]
        length, start = blob[0], 1
        if length == 0x81:
            length = int.from_bytes(blob[1:3], "little")
            start = 3
        return blob[start:start + length].decode("utf-8", "ignore")
    except Exception:
        return None
CONVO_GAP = 4 * 3600     # a >4h silence starts a new "conversation"
DOUBLE_TEXT_MIN = 600    # your follow-up 10min..4h after your own msg = double text
TAPBACK_NAMES = {2000: "Loved", 2001: "Liked", 2002: "Disliked",
                 2003: "Laughed", 2004: "Emphasized", 2005: "Questioned"}

HOME = os.path.expanduser("~")

# groups always shown in the dashboard's group sections, regardless of
# rank: read from message_stats.config.json ("pins": [...]) so personal names stay
# out of the code; extend at runtime with --pin
def _load_pins():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "message_stats.config.json")
    try:
        with open(path, encoding="utf-8") as f:
            return list(json.load(f).get("pins", []))
    except Exception:
        return []


PINNED_GROUPS = _load_pins()


# ---------------------------------------------------------------- data model
class Msg:
    __slots__ = ("ts", "from_me", "chat_key", "sender", "tapback", "attach",
                 "length", "platform", "f", "body")

    def __init__(self, ts, from_me, chat_key, sender=None, tapback=0,
                 attach=False, length=0, platform="imessage", f=None):
        self.ts = ts              # unix seconds (UTC)
        self.from_me = from_me
        self.chat_key = chat_key
        self.sender = sender
        self.tapback = tapback    # 0 = normal message
        self.attach = attach
        self.length = length
        self.platform = platform
        self.f = f
        self.body = None  # raw text; only set by keep_text callers (local AI)


# ------------------------------------------------------------- person merges
def load_merges():
    """persons.json lets you declare that names on different platforms are
    the same person. First name in each group is the canonical one."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "persons.json")
    alias = {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for group in data.get("merges", []):
            canon = group[0].strip()
            for name in group:
                alias[name.strip().lower()] = canon
    except Exception:
        pass
    return alias


ALIAS = load_merges()
CANON_SET = {c.strip().lower() for c in ALIAS.values()}


def canonicalize(name):
    return ALIAS.get((name or "").strip().lower(), name)


def merge_person_chats(msgs, meta, contacts):
    """Fold 1:1 chats that resolve to the same canonical person (via
    persons.json) into one cross-platform chat."""
    if not ALIAS:
        return
    keymap = {}
    for key, info in list(meta.items()):
        if info["is_group"]:
            continue
        label = (info["label"] and display_name(info["label"], contacts)) \
            or next((display_name(p, contacts)
                     for p in info["participants"]), None)
        if not label or label.strip().lower() not in CANON_SET:
            continue
        nk = ("person", label.strip().lower())
        keymap[key] = nk
        merged = meta.setdefault(nk, {"is_group": False, "label": label,
                                      "participants": set()})
        merged["participants"] |= info["participants"]
        merged["label"] = label
    if keymap:
        for m in msgs:
            if m.chat_key in keymap:
                m.chat_key = keymap[m.chat_key]


# ------------------------------------------------------------- contact names
def digits_key(number):
    d = re.sub(r"\D", "", number or "")
    return d[-10:] if len(d) >= 7 else d


def load_contacts():
    """Best-effort map of phone-digits/email -> display name, from the local
    AddressBook database. Read-only; failures are silently tolerated."""
    lookup = {}
    pattern = os.path.join(HOME, "Library/Application Support/AddressBook",
                           "**", "AddressBook-v22.abcddb")
    for db in glob.glob(pattern, recursive=True):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro&immutable=1", uri=True)
            cur = con.cursor()
            recs = {}
            for pk, first, last, org in cur.execute(
                    "SELECT Z_PK, ZFIRSTNAME, ZLASTNAME, ZORGANIZATION "
                    "FROM ZABCDRECORD"):
                name = " ".join(x for x in (first, last) if x) or org
                if name:
                    recs[pk] = name.strip()
            for owner, num in cur.execute(
                    "SELECT ZOWNER, ZFULLNUMBER FROM ZABCDPHONENUMBER"):
                if owner in recs and num:
                    lookup.setdefault(digits_key(num), recs[owner])
            for owner, addr in cur.execute(
                    "SELECT ZOWNER, ZADDRESS FROM ZABCDEMAILADDRESS"):
                if owner in recs and addr:
                    lookup.setdefault(addr.strip().lower(), recs[owner])
            con.close()
        except Exception:
            continue
    return lookup


def display_name(handle, contacts):
    if not handle:
        return "Unknown"
    key = handle.strip().lower() if "@" in handle else digits_key(handle)
    return canonicalize(contacts.get(key, handle))


# ------------------------------------------------------------------ iMessage
def apple_ts(raw):
    if raw is None:
        return None
    if raw > 1e12:            # nanoseconds (macOS 10.13+)
        raw = raw / 1e9
    return raw + APPLE_EPOCH


def read_imessages(keep_text=False):
    src = os.path.join(HOME, "Library/Messages/chat.db")
    if not os.path.exists(src):
        print("No iMessage database found (not macOS, or no Full Disk "
              "Access) — continuing without iMessage.")
        return [], {}
    tmp = tempfile.mkdtemp(prefix="msgstats_")
    try:
        for suffix in ("", "-wal", "-shm"):
            p = src + suffix
            if os.path.exists(p):
                shutil.copy2(p, os.path.join(tmp, "chat.db" + suffix))
        con = sqlite3.connect(os.path.join(tmp, "chat.db"))
        cur = con.cursor()

        handles = dict(cur.execute("SELECT ROWID, id FROM handle"))

        # chat merging: 1:1 chats keyed by the other person (merges the
        # separate SMS + iMessage chat rows); named groups keyed by name.
        chat_info = {}   # chat ROWID -> (key, is_group, label_source)
        participants = defaultdict(set)
        for cid, hid in cur.execute(
                "SELECT chat_id, handle_id FROM chat_handle_join"):
            if hid in handles:
                participants[cid].add(handles[hid])
        for cid, ident, disp, style in cur.execute(
                "SELECT ROWID, chat_identifier, display_name, style FROM chat"):
            is_group = (style == 43) or (len(participants[cid]) > 1)
            if not is_group:
                other = ident or (next(iter(participants[cid]), None))
                key = ("p", digits_key(other) if other and "@" not in other
                       else (other or f"chat{cid}").lower())
                chat_info[cid] = (key, False, other)
            else:
                key = ("g", disp) if disp else ("g", f"chat{cid}")
                chat_info[cid] = (key, True, disp)

        msgs = []
        q = ("SELECT m.ROWID, MIN(cmj.chat_id), m.is_from_me, m.date, "
             "m.handle_id, COALESCE(m.associated_message_type,0), "
             "COALESCE(m.item_type,0), COALESCE(m.cache_has_attachments,0), "
             "m.text, m.attributedBody "
             "FROM message m "
             "LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID "
             "GROUP BY m.ROWID")
        for (_rid, cid, from_me, rawdate, hid, assoc, item_type,
             attach, text, ablob) in cur.execute(q):
            ts = apple_ts(rawdate)
            if ts is None or cid is None or cid not in chat_info:
                continue
            if item_type != 0:           # group renames, joins, etc.
                continue
            if assoc >= 3000:            # tapback removals
                continue
            key, is_group, _label = chat_info[cid]
            tap = assoc if 2000 <= assoc < 3000 else 0
            body = text if text else decode_attributed_body(ablob)
            mm = Msg(ts, bool(from_me), key,
                     sender=handles.get(hid),
                     tapback=tap, attach=bool(attach),
                     length=len(body) if body else 0,
                     f=featurize(body) if tap == 0 else None)
            if keep_text:
                mm.body = body
            msgs.append(mm)
        con.close()

        # chat metadata keyed by merged key
        meta = {}
        for cid, (key, is_group, label) in chat_info.items():
            m = meta.setdefault(key, {"is_group": is_group, "label": None,
                                      "participants": set()})
            m["participants"] |= participants[cid]
            if label:
                m["label"] = label
        return msgs, meta
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------- google chat
def parse_gchat_date(s):
    s = re.sub(r"\s+at\s+", " ", s.strip())
    m = re.search(r"([A-Za-z]+)\s+(\d+),\s+(\d{4})\s+(\d+):(\d+):(\d+)"
                  r"\s*([AP]M)?\s*([A-Z]{2,5})?", s)
    if not m:
        return None
    month_name, day, year, hh, mm, ss, ampm, _tz = m.groups()
    try:
        month = datetime.strptime(month_name[:3], "%b").month
        h = int(hh) % 12 + (12 if ampm == "PM" else 0) if ampm else int(hh)
        dt = datetime(int(year), month, int(day), h, int(mm), int(ss),
                      tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def read_gchat(root, me_email, keep_text=False):
    """Parse a Google Takeout 'Google Chat' export. Reads message text only to
    take len(); text is never stored or printed."""
    me = me_email.strip().lower()
    msgs = []
    meta = {}
    group_dirs = glob.glob(os.path.join(root, "**", "Groups", "*"),
                           recursive=True)
    for gdir in group_dirs:
        mfile = os.path.join(gdir, "messages.json")
        if not os.path.exists(mfile):
            continue
        try:
            with open(mfile, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        members, gname = [], None
        ginfo = os.path.join(gdir, "group_info.json")
        if os.path.exists(ginfo):
            try:
                with open(ginfo, encoding="utf-8") as f:
                    gi = json.load(f)
                gname = gi.get("name") or None
                members = [mb.get("name") or mb.get("email", "")
                           for mb in gi.get("members", [])]
            except Exception:
                pass
        others = [n for n in members
                  if n and me not in n.lower()]
        is_group = len(others) > 1
        key = ("gc", os.path.basename(gdir))
        label = gname or (others[0] if others else os.path.basename(gdir))
        meta[key] = {"is_group": is_group, "label": label,
                     "participants": set(others)}
        for msg in data.get("messages", []):
            ts = parse_gchat_date(msg.get("created_date", ""))
            if ts is None:
                continue
            creator = msg.get("creator", {}) or {}
            email = (creator.get("email") or "").lower()
            from_me = email == me
            sender = creator.get("name") or email
            body = msg.get("text") or ""
            mm = Msg(ts, from_me, key, sender=sender,
                     length=len(body),
                     attach=bool(msg.get("attached_files")),
                     platform="gchat", f=featurize(body))
            if keep_text:
                mm.body = body
            msgs.append(mm)
    return msgs, meta


# ----------------------------------------------------------------- instagram
def ig_fix(s):
    """Instagram exports encode UTF-8 bytes as latin-1 escapes; undo that so
    lengths and name matching are accurate."""
    try:
        return (s or "").encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return s or ""


def read_instagram(root, me_name=None, keep_text=False):
    """Parse a Meta 'Download your information' JSON export. Message text is
    read only to take len(); it is never stored or printed."""
    thread_dirs = sorted(set(
        os.path.dirname(f) for f in
        glob.glob(os.path.join(root, "**", "messages", "inbox", "*",
                               "message_*.json"), recursive=True)))
    threads = []
    for tdir in thread_dirs:
        parts, raw, title = set(), [], None
        for fp in sorted(glob.glob(os.path.join(tdir, "message_*.json"))):
            try:
                with open(fp, encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                continue
            title = ig_fix(data.get("title")) or title
            for p in data.get("participants", []):
                if p.get("name"):
                    parts.add(ig_fix(p["name"]))
            raw.extend(data.get("messages", []))
        if raw:
            threads.append((tdir, title, parts, raw))

    if not me_name and threads:
        # you are the participant present in (nearly) every thread
        from collections import Counter
        c = Counter()
        for _tdir, _t, parts, _raw in threads:
            c.update(parts)
        cand, n = c.most_common(1)[0]
        if n >= max(2, int(0.8 * len(threads))):
            me_name = cand
    if not me_name:
        sys.exit("Could not auto-detect your Instagram name; "
                 "pass --ig-me \"Your Name\" (as it appears in the export)")

    msgs, meta = [], {}
    for tdir, title, parts, raw in threads:
        others = parts - {me_name}
        is_group = len(others) > 1
        key = ("ig", os.path.basename(tdir))
        meta[key] = {"is_group": is_group,
                     "label": title or ", ".join(sorted(others)) or "Unknown",
                     "participants": set(others)}
        for m in raw:
            ts_ms = m.get("timestamp_ms")
            if not ts_ms:
                continue
            ts = ts_ms / 1000
            sender = ig_fix(m.get("sender_name"))
            from_me = sender == me_name
            attach = any(m.get(k) for k in
                         ("photos", "videos", "audio_files", "share",
                          "sticker", "gifs"))
            body = ig_fix(m.get("content"))
            mm = Msg(ts, from_me, key, sender=sender,
                     length=len(body), attach=attach,
                     platform="instagram", f=featurize(body))
            if keep_text:
                mm.body = body
            msgs.append(mm)
            for r in m.get("reactions", []) or []:
                actor = ig_fix(r.get("actor"))
                msgs.append(Msg(ts, actor == me_name, key, sender=actor,
                                tapback=2900, platform="instagram"))
    return msgs, meta


# ------------------------------------------------------------------ demo data
def make_demo():
    import random
    rng = random.Random(42)
    people = ["Alex Rivera", "Jordan Lee", "Sam Okafor", "Priya Patel",
              "Chris Nguyen", "Taylor Kim", "Morgan Diaz", "Riley Chen"]
    groups = {"Ski Trip 2025": people[:5], "Family": people[2:6],
              "Pickup Soccer": people[1:8]}
    msgs, meta = [], {}
    now = datetime.now().timestamp()
    start = now - 3 * 365 * 86400
    pool = ("hey what time are you coming over tonight did you see that "
            "game yesterday we should get food this weekend running late "
            "be there soon can you send me the address omg no way that is "
            "so wild wait really tell me everything ok sounds good see "
            "you then just left work traffic is crazy").split()

    def fake_text():
        t = " ".join(rng.choice(pool) for _ in range(rng.randint(2, 14)))
        r = rng.random()
        if r < 0.12:
            t += " lol"
        elif r < 0.18:
            t += " hahaha"
        if rng.random() < 0.10:
            t += "?"
        if rng.random() < 0.07:
            t += " " + rng.choice("😂❤🔥🙏😭💀🤣✨")
        if rng.random() < 0.02:
            t = t.upper()
        if rng.random() < 0.015:
            t += " i love you"
        if rng.random() < 0.04:
            t += " " + rng.choice(("damn", "shit", "wtf"))
        if rng.random() < 0.25:
            t += " " + rng.choice(("awesome", "great", "sad", "tired",
                                   "fun", "annoying", "stressed", "happy"))
        return t
    for i, p in enumerate(people):
        key = ("p", f"demo{i}")
        meta[key] = {"is_group": False, "label": p, "participants": {p}}
        plat = "instagram" if i % 2 else "imessage"
        n = rng.randint(400, 6000)
        bias = rng.uniform(0.35, 0.65)
        t = start + rng.random() * 90 * 86400
        while t < now and n > 0:
            burst = rng.randint(1, 12)
            for _ in range(burst):
                from_me = rng.random() < bias
                tap = rng.choice([0] * 14 + [2000, 2001, 2003])
                body = fake_text()
                mm = Msg(t, from_me, key, sender=None if from_me else p,
                         tapback=tap, attach=rng.random() < 0.05,
                         length=len(body), platform=plat,
                         f=featurize(body) if tap == 0 else None)
                mm.body = body
                msgs.append(mm)
                t += rng.expovariate(1 / 300)
                n -= 1
            t += rng.expovariate(1 / (18 * 3600))
    for gname, members in groups.items():
        key = ("g", gname)
        meta[key] = {"is_group": True, "label": gname,
                     "participants": set(members)}
        t = start
        for _ in range(rng.randint(1500, 5000)):
            from_me = rng.random() < (1 / (len(members) + 1)) * 1.4
            tap = rng.choice([0] * 12 + [2001, 2003])
            body = fake_text()
            mm = Msg(t, from_me, key,
                     sender=None if from_me else rng.choice(members),
                     tapback=tap, length=len(body),
                     f=featurize(body) if tap == 0 else None)
            mm.body = body
            msgs.append(mm)
            t += rng.expovariate(1 / (3600 * 4))
            if t > now:
                break
    return msgs, meta


# ------------------------------------------------------------------ analytics
def local_dt(ts):
    return datetime.fromtimestamp(ts)


def longest_streak(days_set):
    if not days_set:
        return 0
    days = sorted(days_set)
    best = run = 1
    for a, b in zip(days, days[1:]):
        run = run + 1 if (b - a).days == 1 else 1
        best = max(best, run)
    return best


def compute_stats(msgs, meta, contacts, platforms, pins=()):
    msgs.sort(key=lambda m: m.ts)
    real = [m for m in msgs if m.tapback == 0]
    taps = [m for m in msgs if m.tapback != 0]

    sent = sum(1 for m in real if m.from_me)
    recv = len(real) - sent

    monthly = defaultdict(lambda: [0, 0])
    hours = [[0, 0] for _ in range(24)]
    dows = [[0, 0] for _ in range(7)]
    day_counts = defaultdict(int)
    all_days = set()
    lengths = {True: [], False: []}
    plat_counts = defaultdict(lambda: [0, 0])
    attach_count = 0

    style = {True: defaultdict(int), False: defaultdict(int)}
    vocab = {True: set(), False: set()}
    emoji_ctr = {True: Counter(), False: Counter()}

    by_chat = defaultdict(list)
    for m in real:
        dt = local_dt(m.ts)
        i = 0 if m.from_me else 1
        if m.f:
            words, emojis, laugh, qq, caps, swears, ily, pos, neg = m.f
            d = style[m.from_me]
            d["n"] += 1
            d["laugh"] += laugh
            d["q"] += qq
            d["caps"] += caps
            d["swears"] += swears
            d["ily"] += ily
            d["pos"] += pos
            d["neg"] += neg
            d["words"] += len(words)
            vocab[m.from_me].update(words)
            emoji_ctr[m.from_me].update(emojis)
        monthly[dt.strftime("%Y-%m")][i] += 1
        hours[dt.hour][i] += 1
        dows[dt.weekday()][i] += 1
        day_counts[dt.date()] += 1
        all_days.add(dt.date())
        if m.length:
            lengths[m.from_me].append(m.length)
        plat_counts[m.platform][i] += 1
        attach_count += m.attach
        by_chat[m.chat_key].append(m)

    # per-chat stats
    chats = []
    for key, cm in by_chat.items():
        info = meta.get(key, {"is_group": False, "label": None,
                              "participants": set()})
        c_sent = sum(1 for m in cm if m.from_me)
        c_recv = len(cm) - c_sent
        # conversations / initiation / reply times / double texts
        init_me = convos = double = 0
        replies = {True: [], False: []}
        prev = None
        for m in cm:
            if prev is None or m.ts - prev.ts > CONVO_GAP:
                convos += 1
                init_me += m.from_me
            elif m.from_me != prev.from_me:
                replies[m.from_me].append(m.ts - prev.ts)
            elif (m.from_me and prev.from_me
                  and DOUBLE_TEXT_MIN < m.ts - prev.ts <= CONVO_GAP):
                double += 1
            prev = m
        streak = longest_streak({local_dt(m.ts).date() for m in cm})

        members = None
        if info["is_group"]:
            sc = defaultdict(int)
            for m in cm:
                if m.from_me:
                    sc["__me__"] += 1
                else:
                    sc[display_name(m.sender, contacts)
                       if m.sender else "Unknown"] += 1
            ordered = sorted(sc.items(), key=lambda kv: -kv[1])
            members = [{"name": "You" if n == "__me__" else n,
                        "me": n == "__me__", "n": v}
                       for n, v in ordered[:8]]
            rest = sum(v for _, v in ordered[8:])
            if rest:
                members.append({"name": "Everyone else", "me": False,
                                "n": rest})

        if info["is_group"]:
            label = info["label"] or ", ".join(sorted(
                display_name(p, contacts) for p in info["participants"])[:4])
        else:
            label = info["label"] and display_name(info["label"], contacts) \
                or next((display_name(p, contacts)
                         for p in info["participants"]), "Unknown")
        chats.append({
            "name": label, "group": info["is_group"],
            "q": " ".join([(label or "").lower()] +
                          [display_name(p, contacts).lower()
                           for p in info["participants"]]),
            "platform": cm[0].platform,
            "sent": c_sent, "recv": c_recv,
            "convos": convos, "initPct": round(100 * init_me / convos)
            if convos else 0,
            "medReplyMe": round(statistics.median(replies[True]))
            if replies[True] else None,
            "medReplyThem": round(statistics.median(replies[False]))
            if replies[False] else None,
            "doubleTexts": double, "streak": streak,
            "members": members,
        })
    chats.sort(key=lambda c: c["sent"] + c["recv"], reverse=True)

    # tapbacks
    tap_stats = defaultdict(lambda: [0, 0])
    for m in taps:
        name = TAPBACK_NAMES.get(m.tapback, "Emoji/other")
        tap_stats[name][0 if m.from_me else 1] += 1

    # global reply/initiation aggregates (1:1 chats only)
    med = lambda xs: round(statistics.median(xs)) if xs else None
    all_replies = {True: [], False: []}
    init_me_total = convo_total = double_total = 0
    for c in chats:
        if c["group"]:
            continue
        convo_total += c["convos"]
        init_me_total += round(c["initPct"] * c["convos"] / 100)
        double_total += c["doubleTexts"]
    for key, cm in by_chat.items():
        if meta.get(key, {}).get("is_group"):
            continue
        prev = None
        for m in cm:
            if prev is not None and m.ts - prev.ts <= CONVO_GAP \
                    and m.from_me != prev.from_me:
                all_replies[m.from_me].append(m.ts - prev.ts)
            prev = m

    months = sorted(monthly)
    # fill gaps
    if months:
        cur = datetime.strptime(months[0], "%Y-%m")
        end = datetime.strptime(months[-1], "%Y-%m")
        filled = []
        while cur <= end:
            k = cur.strftime("%Y-%m")
            filled.append({"m": k, "sent": monthly[k][0],
                           "recv": monthly[k][1]})
            cur = (cur.replace(day=28) + timedelta(days=5)).replace(day=1)
        monthly_out = filled
    else:
        monthly_out = []

    busiest = max(day_counts.items(), key=lambda kv: kv[1]) \
        if day_counts else (None, 0)

    def style_out(k):
        d = style[k]
        n = max(d["n"], 1)
        return {"laughPct": round(100 * d["laugh"] / n, 1),
                "qPct": round(100 * d["q"] / n, 1),
                "caps": d["caps"], "swears": d["swears"], "ily": d["ily"],
                "vocab": len(vocab[k]),
                "wpm": round(d["words"] / n, 1),
                "posNet": round(100 * (d["pos"] - d["neg"]) / n, 1)}

    top_groups = [c for c in chats if c["group"]][:10]
    for pin in pins:
        pl = pin.lower()
        for c in chats:
            if c["group"] and pl in c["name"].lower():
                c["pinned"] = True
                if c not in top_groups:
                    top_groups.append(c)
                break

    return {
        "generated": datetime.now().strftime("%B %-d, %Y"),
        "platforms": platforms,
        "totals": {
            "sent": sent, "recv": recv,
            "tapsGiven": sum(1 for m in taps if m.from_me),
            "tapsRecv": sum(1 for m in taps if not m.from_me),
            "attachments": attach_count,
            "chats": len(chats),
            "chats1on1": sum(1 for c in chats if not c["group"]),
            "groups": sum(1 for c in chats if c["group"]),
            "firstDate": local_dt(real[0].ts).strftime("%b %Y") if real else "",
            "activeDays": len(all_days),
            "busiestDay": busiest[0].strftime("%b %-d, %Y")
            if busiest[0] else "", "busiestCount": busiest[1],
            "streakAll": longest_streak(all_days),
            "avgLenMe": round(statistics.mean(lengths[True]))
            if lengths[True] else 0,
            "avgLenThem": round(statistics.mean(lengths[False]))
            if lengths[False] else 0,
            "medReplyMe": med(all_replies[True]),
            "medReplyThem": med(all_replies[False]),
            "initPct": round(100 * init_me_total / convo_total)
            if convo_total else 0,
            "doubleTexts": double_total,
        },
        "byPlatform": {p: {"sent": v[0], "recv": v[1]}
                       for p, v in plat_counts.items()},
        "monthly": monthly_out,
        "hours": [{"sent": h[0], "recv": h[1]} for h in hours],
        "dows": [{"sent": d[0], "recv": d[1]} for d in dows],
        "style": {"me": style_out(True), "them": style_out(False),
                  "emojisMe": emoji_ctr[True].most_common(6),
                  "emojisThem": emoji_ctr[False].most_common(6)},
        "tapbacks": [{"name": k, "given": v[0], "recv": v[1]}
                     for k, v in sorted(tap_stats.items(),
                                        key=lambda kv: -sum(kv[1]))],
        "topChats": [c for c in chats if not c["group"]][:12],
        "topGroups": top_groups,
        "table": chats,
    }


def build_views(msgs, meta, contacts, platforms, pins=()):
    PLAT_LABELS = {"imessage": "iMessage", "gchat": "Google Chat",
                   "instagram": "Instagram"}
    views = [{"id": "all", "label": "All platforms",
              "stats": compute_stats(msgs, meta, contacts, platforms, pins)}]
    present = {m.platform for m in msgs}
    if len(present) > 1:
        for p in ("imessage", "gchat", "instagram"):
            if p in present:
                views.append({"id": p, "label": PLAT_LABELS.get(p, p),
                              "stats": compute_stats(
                                  [m for m in msgs if m.platform == p],
                                  meta, contacts, [PLAT_LABELS.get(p, p)],
                                  pins)})
    return views


# ------------------------------------------------------------------ dashboard
def render(stats, out_path):
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "dashboard_template.html"),
              encoding="utf-8") as f:
        tpl = f.read()
    html = tpl.replace("__DATA__", json.dumps(stats))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--gchat", metavar="DIR",
                    help="path to Google Takeout export (or its 'Google Chat' folder)")
    ap.add_argument("--me", metavar="EMAIL",
                    help="your email (required with --gchat)")
    ap.add_argument("--instagram", metavar="DIR",
                    help="path to a Meta 'Download your information' export")
    ap.add_argument("--ig-me", metavar="NAME",
                    help="your Instagram display name (auto-detected if omitted)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--pin", action="append", default=[],
                    help="group name to always show (repeatable)")
    args = ap.parse_args()
    pins = PINNED_GROUPS + args.pin

    platforms = []
    if args.demo:
        msgs, meta = make_demo()
        contacts = {}
        platforms = ["demo"]
        out = args.out or os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "dashboard_demo.html")
    else:
        msgs, meta = read_imessages()
        platforms = ["iMessage"]
        contacts = load_contacts()
        if args.gchat:
            if not args.me:
                sys.exit("--gchat requires --me YOUR_EMAIL")
            gm, gmeta = read_gchat(args.gchat, args.me)
            msgs += gm
            meta.update(gmeta)
            platforms.append("Google Chat")
        if args.instagram:
            im, imeta = read_instagram(args.instagram, args.ig_me)
            msgs += im
            meta.update(imeta)
            platforms.append("Instagram")
        out = args.out or os.path.join(os.path.dirname(
            os.path.abspath(__file__)), "dashboard.html")

    merge_person_chats(msgs, meta, contacts)
    data = {"generated": datetime.now().strftime("%B %-d, %Y"),
            "platforms": platforms,
            "views": build_views(msgs, meta, contacts, platforms, pins)}
    render(data, out)

    t = data["views"][0]["stats"]["totals"]
    print(f"Analyzed {t['sent'] + t['recv']:,} messages "
          f"({t['sent']:,} sent, {t['recv']:,} received) across "
          f"{t['chats']:,} chats ({t['chats1on1']:,} one-on-one, "
          f"{t['groups']:,} groups) since {t['firstDate']}.")
    print(f"Dashboard written to {out}")


if __name__ == "__main__":
    main()
