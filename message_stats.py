#!/usr/bin/env python3
"""Message Stats — turn your message history in the light.

Everything runs on your computer. Nothing is uploaded, ever.

Commands:
  python3 message_stats.py setup     walk through pointing Message Stats at your exports
  python3 message_stats.py build     build the full app -> app/index.html
  python3 message_stats.py demo      build with fake data, to try it out safely
  python3 message_stats.py index     build the local AI search index (needs Ollama)
  python3 message_stats.py serve     start the local AI (ask/judge/profile/merge)
"""

import json
import os
import subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(BASE, "message_stats.config.json")


def load_cfg():
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def cfg_flags(cfg):
    flags = []
    if cfg.get("instagram"):
        flags += ["--instagram", os.path.expanduser(cfg["instagram"])]
    if cfg.get("ig_name"):
        flags += ["--ig-me", cfg["ig_name"]]
    if cfg.get("gchat") and cfg.get("gchat_email"):
        flags += ["--gchat", os.path.expanduser(cfg["gchat"]),
                  "--me", cfg["gchat_email"]]
    return flags


def ask(prompt, default=""):
    tail = f" [{default}]" if default else ""
    val = input(f"  {prompt}{tail}: ").strip()
    return val or default


def setup():
    print("\nMessage Stats setup — your answers stay in message_stats.config.json on this")
    print("computer (it is gitignored; nothing you enter leaves here).\n")
    cfg = load_cfg()

    print("iMessage: read automatically from this Mac if your terminal has")
    print("Full Disk Access (System Settings > Privacy & Security).\n")

    print("Instagram: request your data at Accounts Center > Download your")
    print("information (Messages only, JSON). Unzip it, then enter the")
    print("folder path below, or press enter to skip.")
    cfg["instagram"] = ask("Instagram export folder",
                           cfg.get("instagram", ""))

    print("\nGoogle Chat: export at takeout.google.com (Google Chat only).")
    print("Unzip it, then enter the folder path, or press enter to skip.")
    cfg["gchat"] = ask("Google Takeout folder", cfg.get("gchat", ""))
    if cfg.get("gchat"):
        cfg["gchat_email"] = ask("The Google account email for that export",
                                 cfg.get("gchat_email", ""))

    pins = ask("Group chats to always feature, comma-separated (optional)",
               ", ".join(cfg.get("pins", [])))
    cfg["pins"] = [p.strip() for p in pins.split(",") if p.strip()]

    cfg = {k: v for k, v in cfg.items() if v}
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    print(f"\nSaved {CFG_PATH}")
    print("Next: python3 message_stats.py demo   (fake data, instant tour)")
    print("      python3 message_stats.py build  (your real archive)")


def run(script, extra):
    return subprocess.call([sys.executable, os.path.join(BASE, script)]
                          + extra)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "help"
    rest = sys.argv[2:]
    cfg = load_cfg()
    if cmd == "setup":
        setup()
    elif cmd == "build":
        code = run("build_app.py", cfg_flags(cfg) + rest)
        if code == 0:
            print("\nOpen app/index.html in your browser.")
        sys.exit(code)
    elif cmd == "demo":
        code = run("build_app.py", ["--demo", "--quick"] + rest)
        if code == 0:
            print("\nOpen app_demo/index.html in your browser.")
        sys.exit(code)
    elif cmd == "index":
        sys.exit(run("local_ai.py", ["index"] + cfg_flags(cfg) + rest))
    elif cmd == "serve":
        sys.exit(run("local_ai.py", ["serve"] + rest))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
