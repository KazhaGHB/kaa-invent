#!/usr/bin/env python3
"""Buat record.json publik dari hasil pencatat v11, format sama dengan publisher sebelumnya."""
import json
import os
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(BASE)
WIB = timezone(timedelta(hours=7))


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


wd = read_json(os.path.join(BASE, "web_data.json"))
ms = wd.get("maink_stats") or {}
hist = []
for ev in wd.get("decrease_history") or []:
    delta = int(ev.get("delta", 0) or 0)
    dec = int(ev.get("decrease", abs(delta)) or 0)
    hist.append({
        "time": str(ev.get("time", "")),
        "before": int(ev.get("before", 0) or 0),
        "after": int(ev.get("after", 0) or 0),
        "delta": delta if delta < 0 else -dec,
        "decrease": dec,
        "accounts_before": int(ev.get("accounts_before", 0) or 0),
        "accounts_after": int(ev.get("accounts_after", 0) or 0),
    })

payload = {
    "updated": datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S") + " WIB",
    "record": (wd.get("record") or read_text(os.path.join(BASE, "Kaa_Invent.txt"))).strip("\n"),
    "beast_egg_total": int(wd.get("beast_egg_total", 0) or 0),
    "maink_stats": {
        "folder_name": str(ms.get("folder_name") or "Anime Pixel Legends ( Maink ) Speed Gem"),
        "running_accounts": int(ms.get("running_accounts", 0) or 0),
        "waiting_accounts": int(ms.get("waiting_accounts", 0) or 0),
        "active_accounts": int(ms.get("active_accounts", 0) or 0),
        "beast_eggs": int(ms.get("beast_eggs", 0) or 0),
        "accounts_with_eggs": int(ms.get("accounts_with_eggs", 0) or 0),
        "checked_at": str(ms.get("checked_at") or wd.get("last_check") or ""),
    },
    "decrease_history": hist,
    "history": read_text(os.path.join(BASE, "riwayat_berkurang.txt")),
}
text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
key = os.environ.get("W_API_KEY") or ""
if key and key in text:
    raise SystemExit("record.json mengandung rahasia, batal")
with open(os.path.join(REPO, "record.json"), "w", encoding="utf-8") as f:
    f.write(text)
print("record.json:", payload["updated"], "| cek", payload["maink_stats"]["checked_at"],
      "| Beast Eggs", payload["maink_stats"]["beast_eggs"], "| total", payload["beast_egg_total"])
