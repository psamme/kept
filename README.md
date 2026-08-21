# Message Stats

Your message history, kept close and kept private.

> This is the stats-and-memories half of [Chatoyant](https://github.com/psamme/chatoyant),
> kept as its own repo. Chatoyant contains everything here plus a fully local
> iMessage assistant (search, catch up, draft, send) that plugs into any
> open-weight model. If you want the whole thing, start there.

Message Stats turns your iMessage, Instagram, and Google Chat archives into a local
app: charts of a decade of texting, yearbook superlatives judged by a local
LLM, and a memories page that resurfaces what you and your people said on
this day, every year you've known each other.

**Nothing leaves your computer.** No accounts, no telemetry, no cloud.
The AI features run on your own GPU through [Ollama](https://ollama.com),
and work with Wi-Fi off.

![Memories](docs/memories.png)

## What you get

- **Stats** — sent/received ratios per person and group, monthly volume
  across every platform, texting-style analysis (top emojis, laugh rate,
  swear counts, vocabulary, reply times), a per-member breakdown of who
  carries each group chat, and search across every conversation.
- **Memories** — an "on this day" pager: the same date across all your
  years, plus big news, trip planning, and 2am conversations surfaced from
  the archive by meaning (semantic search over a local embedding index).
- **People** — a written close read of each person you text most, by a
  local model that read the room. Request one for anyone by name. Merge
  one friend's identities across platforms with a click.
- **Superlatives** — measured awards (fastest replier, night owl, the
  novelist) and judged ones (funniest, most unhinged, smartest in the
  archive), each with receipts.
- **Ask your history** — a local chat UI that answers questions about your
  own archive with retrieved excerpts as sources.

![Superlatives](docs/superlatives.png)
![Stats](docs/stats.png)

*All screenshots show generated fake data.*

## Privacy design

- Everything is computed locally; output is plain HTML files on your disk.
- The generated pages and the AI index contain your message text — they
  are exactly as private as your chat database, and every one of those
  paths is gitignored. The code contains no data. Never commit `app/`,
  `index/`, `dashboard*.html`, `persons.json`, or `message_stats.config.json`.
- LLM and embedding calls go only to `127.0.0.1` (Ollama). The optional
  AI server binds localhost only.

## Setup

Requirements: Python 3.10+, macOS for iMessage (Instagram and Google Chat
exports work anywhere), and optionally [Ollama](https://ollama.com) for
the AI features.

```bash
git clone https://github.com/psamme/message-stats && cd message-stats
python3 message_stats.py setup     # point Message Stats at your exports (all optional)
python3 message_stats.py demo      # instant tour with fake data
python3 message_stats.py build     # your real archive -> app/index.html
```

For iMessage, give your terminal Full Disk Access (System Settings →
Privacy & Security) so it can read `~/Library/Messages/chat.db`. For
Instagram, request your data in Accounts Center (Messages only, JSON
format). For Google Chat, export from [takeout.google.com](https://takeout.google.com).

### AI features (optional)

```bash
brew install ollama
ollama pull nomic-embed-text && ollama pull gpt-oss:20b
python3 message_stats.py index     # embed your archive locally (one-time, ~30 min)
python3 message_stats.py build     # now includes memories, close reads, judged awards
python3 message_stats.py serve     # ask-your-history UI at http://127.0.0.1:8765
```

Use a smaller model with `LOCAL_AI_MODEL=llama3.1:8b` if 13 GB of weights
is more than your machine wants to hold.

## Merging one person across platforms

The same friend often has three names: a contact card on iMessage, a
handle on Instagram, a full name on Google Chat. The People page suggests
likely duplicates and lets you merge them in place, or edit
`persons.json` by hand (see `persons.example.json`). The first name in a
group becomes the display name everywhere.

## License

MIT
