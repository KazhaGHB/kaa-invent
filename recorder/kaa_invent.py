#!/usr/bin/env python3
"""
Pencatat Kaa Invent (v11 — Pure Maink Stats Beast Eggs):
- Hanya membaca Beast Eggs dari Stats folder Maink (21360) di W Service.
- Hanya menghitung akun yang berstatus running atau waiting (akun yang tidak running
  tidak masuk stats, sudah sinkron dengan Stats Maink).
- Setiap kali total Beast Eggs di Stats Maink berkurang, selisihnya ditambahkan ke
  total dan dicatat ke riwayat berkurang (misal 13 -> 10 dicatat -3).
- Kenaikan tidak pernah dihitung.
- Tidak membaca log, tidak membaca inventory Kaa10060, tidak ada logika konfirmasi trade.
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE, "state.json")
RECORD_FILE = os.path.join(BASE, "Kaa_Invent.txt")
HISTORY_FILE = os.path.join(BASE, "riwayat_berkurang.txt")
WEB_DATA_FILE = os.path.join(BASE, "web_data.json")
LOG_FILE = os.path.join(BASE, "recorder.log")
LOCK_FILE = os.path.join(BASE, "recorder.lock")

MCP_URL = "https://wsrb.org/api/v1/mcp"
FOLDER_MAINK = 21360
FOLDER_MAINK_NAME = "Anime Pixel Legends ( Maink ) Speed Gem"
GAME = "sdk"
INTERVAL = 45
LOGIC_VERSION = 11
ACTIVE_STATES = {"running", "waiting"}
BEAST_EGG_STAT_KEYS = ("Beast Eggs", "Beast Egg", "beast_eggs", "beast_egg")
WIB = timezone(timedelta(hours=7))


def now_wib():
    return datetime.now(WIB)


def log(msg):
    line = f"{now_wib().strftime('%Y-%m-%d %H:%M:%S')} WIB | {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def to_int(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = re.sub(r"[^0-9-]", "", str(v))
    return int(s) if s and s != "-" else None


def mcp_call(tool, args):
    key = os.environ.get("W_API_KEY")
    if not key:
        raise RuntimeError("W_API_KEY tidak tersedia di environment")
    body = json.dumps({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": args},
    }).encode("utf-8")
    req = urllib.request.Request(
        MCP_URL,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "kaa-invent/11",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = None
    for line in raw.splitlines():
        if line.startswith("data:"):
            data = json.loads(line[5:].strip())
            break
    if data is None:
        data = json.loads(raw)
    if "error" in data:
        raise RuntimeError(f"MCP error {tool}: {data['error']}")
    res = data.get("result", {})
    if res.get("isError"):
        raise RuntimeError(f"Tool error {tool}: {res}")
    text = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
    return json.loads(text)


def paged(tool, args):
    out, cur = [], None
    while True:
        a = dict(args)
        if cur:
            a["cursor"] = cur
        d = mcp_call(tool, a)
        out.extend(d.get("items") or [])
        cur = d.get("next_cursor")
        if not cur:
            return out


def extract_beast_eggs(stats):
    if not isinstance(stats, dict):
        return None
    for sk in BEAST_EGG_STAT_KEYS:
        if sk in stats:
            val = to_int(stats.get(sk))
            if val is not None:
                return val
    return None


def compute_beast_egg_stats(accounts, inventory=None):
    """
    Hitung total Beast Eggs dari Stats folder Maink.
    Hanya akun dengan live.state in ('running', 'waiting') yang dihitung.
    Akun tidak running (stopped / None / lainnya) diabaikan.
    """
    inv_by_id = {it["id"]: it for it in (inventory or []) if isinstance(it, dict) and "id" in it}
    running_accounts = 0
    waiting_accounts = 0
    total_beast_eggs = 0
    accounts_with_eggs = 0
    missing_stats = []

    for a in accounts:
        live = a.get("live") or {}
        st_name = str(live.get("state") or "").strip().lower()
        if st_name not in ACTIVE_STATES:
            continue
        if st_name == "running":
            running_accounts += 1
        elif st_name == "waiting":
            waiting_accounts += 1

        val = extract_beast_eggs(live.get("stats"))
        if val is None and inv_by_id:
            inv = inv_by_id.get(a.get("id"))
            if inv is not None:
                val = extract_beast_eggs(inv.get("stats"))
        if val is None:
            missing_stats.append(a.get("label") or str(a.get("id")))
            val = 0
        if val > 0:
            total_beast_eggs += val
            accounts_with_eggs += 1

    return {
        "folder_name": FOLDER_MAINK_NAME,
        "running_accounts": running_accounts,
        "waiting_accounts": waiting_accounts,
        "active_accounts": running_accounts + waiting_accounts,
        "beast_eggs": total_beast_eggs,
        "accounts_with_eggs": accounts_with_eggs,
        "missing_stats": missing_stats,
    }


def record_stats_change(state, stats_snap, ts_label):
    """
    Bandingkan total Beast Eggs di Stats Maink sekarang dengan cek sebelumnya.
    Jika berkurang, tambahkan selisih ke totals['beast_egg'] dan catat di decrease_history.
    Jika naik atau tetap, tidak dicatat sebagai kekurangan.
    """
    prev = state.get("prev_beast_eggs")
    prev_acc = state.get("prev_accounts_with_eggs")
    cur = int(stats_snap["beast_eggs"])
    cur_acc = int(stats_snap["accounts_with_eggs"])

    state["maink_stats_current"] = {
        "folder_name": stats_snap["folder_name"],
        "running_accounts": int(stats_snap["running_accounts"]),
        "waiting_accounts": int(stats_snap["waiting_accounts"]),
        "active_accounts": int(stats_snap["active_accounts"]),
        "beast_eggs": cur,
        "accounts_with_eggs": cur_acc,
        "checked_at": ts_label,
    }
    state["prev_beast_eggs"] = cur
    state["prev_accounts_with_eggs"] = cur_acc

    if prev is None:
        return None
    if cur < prev:
        dec = prev - cur
        totals = state.setdefault("totals", {})
        totals["beast_egg"] = int(totals.get("beast_egg", 0)) + dec
        ev = {
            "time": ts_label,
            "before": int(prev),
            "after": cur,
            "delta": -dec,
            "decrease": dec,
            "accounts_before": int(prev_acc or 0),
            "accounts_after": cur_acc,
        }
        hist = state.setdefault("decrease_history", [])
        hist.insert(0, ev)
        return ev
    return None


def migrate_to_v11(state):
    """
    Migrasi state v10 (atau sebelumnya) ke v11:
    Ambil seluruh riwayat penurunan Beast Eggs dari maink_stats_history,
    hitung total berkurang dari riwayat tersebut, dan buang state log/trade lama.
    """
    old_hist = state.get("maink_stats_history") or []
    decreases = []
    for e in old_hist:
        if not isinstance(e, dict):
            continue
        if e.get("key") == "beast_eggs" and int(e.get("delta", 0) or 0) < 0:
            delta = int(e["delta"])
            decreases.append({
                "time": str(e.get("time", "")),
                "before": int(e.get("before", 0) or 0),
                "after": int(e.get("after", 0) or 0),
                "delta": delta,
                "decrease": abs(delta),
                "accounts_before": int(e.get("accounts_before", 0) or 0),
                "accounts_after": int(e.get("accounts_after", 0) or 0),
            })

    total_dec = sum(x["decrease"] for x in decreases)
    prev_map = state.get("maink_stats_prev") or {}
    prev_be = prev_map.get("beast_eggs") if isinstance(prev_map, dict) else None
    if isinstance(prev_be, dict) and prev_be.get("count") is not None:
        state["prev_beast_eggs"] = int(prev_be["count"])
        state["prev_accounts_with_eggs"] = int(prev_be.get("accounts", 0) or 0)
    else:
        state["prev_beast_eggs"] = None
        state["prev_accounts_with_eggs"] = None

    state["totals"] = {"beast_egg": total_dec}
    state["decrease_history"] = decreases

    cur = state.get("maink_stats_current") or {}
    be_cur = state["prev_beast_eggs"] if state["prev_beast_eggs"] is not None else 0
    be_acc = state["prev_accounts_with_eggs"] if state["prev_accounts_with_eggs"] is not None else 0
    run_n = int(cur.get("running_accounts", 0) or 0)
    state["maink_stats_current"] = {
        "folder_name": FOLDER_MAINK_NAME,
        "running_accounts": run_n,
        "waiting_accounts": 0,
        "active_accounts": run_n,
        "beast_eggs": be_cur,
        "accounts_with_eggs": be_acc,
        "checked_at": cur.get("checked_at") or state.get("last_check") or "",
    }

    for old_key in (
        "baseline", "held", "credits", "logs_seen", "kaa_gains", "kaa_exclusions",
        "kaa_baseline", "kaa_logs_seen", "kaa_trades", "kaa_trade_partner",
        "kaa_log_issues", "trade_history", "maink_stats_history", "maink_stats_prev",
        "settings", "last_valid",
    ):
        state.pop(old_key, None)

    state["logic_version"] = LOGIC_VERSION
    rewrite_history_file(state["decrease_history"])
    log(f"migrasi ke v11 selesai: total beast egg berkurang = {total_dec} ({len(decreases)} riwayat)")


def atomic_write(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return None


def save_state(state):
    atomic_write(STATE_FILE, json.dumps(state, indent=2, ensure_ascii=False))


def render_record(state):
    total = int((state.get("totals") or {}).get("beast_egg", 0) or 0)
    return f"Kaa Invent\nMaink : {total} beast egg\n"


def format_history_line(ev):
    return f"{ev['time']} | Maink | Beast Eggs {ev['before']} -> {ev['after']} ({ev['delta']})"


def rewrite_history_file(decrease_history):
    lines = [format_history_line(ev) for ev in reversed(decrease_history or [])]
    atomic_write(HISTORY_FILE, ("\n".join(lines) + "\n") if lines else "")


def append_history(ev):
    if not ev:
        return
    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(format_history_line(ev) + "\n")


def build_web_data(state):
    cur = state.get("maink_stats_current") or {
        "folder_name": FOLDER_MAINK_NAME,
        "running_accounts": 0,
        "waiting_accounts": 0,
        "active_accounts": 0,
        "beast_eggs": 0,
        "accounts_with_eggs": 0,
        "checked_at": state.get("last_check") or "",
    }
    return {
        "record": render_record(state).strip("\n"),
        "last_check": state.get("last_check") or "",
        "beast_egg_total": int((state.get("totals") or {}).get("beast_egg", 0) or 0),
        "maink_stats": cur,
        "decrease_history": list(state.get("decrease_history") or []),
    }


def write_outputs(state):
    atomic_write(RECORD_FILE, render_record(state))
    atomic_write(WEB_DATA_FILE, json.dumps(build_web_data(state), indent=2, ensure_ascii=False))


def check_once(state):
    accounts = paged("accounts", {"folder": FOLDER_MAINK, "limit": 200})
    if not accounts:
        raise RuntimeError("daftar akun kosong, lewati cek ini")

    need_inv = any(
        str((a.get("live") or {}).get("state") or "").strip().lower() in ACTIVE_STATES
        and extract_beast_eggs((a.get("live") or {}).get("stats")) is None
        for a in accounts
    )
    inventory = paged("inventory_accounts", {"folder": FOLDER_MAINK, "game": GAME, "limit": 100}) if need_inv else None

    stats_snap = compute_beast_egg_stats(accounts, inventory)
    ts = now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")

    if state.get("started") is None:
        state["started"] = ts
        state["totals"] = {"beast_egg": 0}
        state["decrease_history"] = []
        state["prev_beast_eggs"] = None
        state["prev_accounts_with_eggs"] = None
        state["logic_version"] = LOGIC_VERSION
        ev = record_stats_change(state, stats_snap, ts)
        log(f"baseline awal v11: Beast Eggs={stats_snap['beast_eggs']} "
            f"(running={stats_snap['running_accounts']}, waiting={stats_snap['waiting_accounts']})")
    else:
        ev = record_stats_change(state, stats_snap, ts)

    state["last_check"] = ts
    state["last_running"] = stats_snap["running_accounts"]
    state["checks"] = state.get("checks", 0) + 1
    append_history(ev)
    save_state(state)
    write_outputs(state)

    msg = (
        f"cek #{state['checks']}: running={stats_snap['running_accounts']}, "
        f"waiting={stats_snap['waiting_accounts']}, Beast Eggs={stats_snap['beast_eggs']}, "
        f"total berkurang={state['totals']['beast_egg']}"
    )
    if ev:
        msg += f" | berkurang: {ev['before']}->{ev['after']} ({ev['delta']})"
    log(msg)
    return ev


def main():
    if "--show" in sys.argv:
        print(open(RECORD_FILE, encoding="utf-8").read() if os.path.exists(RECORD_FILE) else "(belum ada catatan)")
        return
    import fcntl
    lockf = open(LOCK_FILE, "w")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("recorder sudah jalan (lock dipakai), keluar")
        sys.exit(1)
    lockf.write(str(os.getpid()))
    lockf.flush()

    state = load_state() or {"started": None}
    log("mulai pencatat Kaa Invent v11 (Stats Maink Beast Eggs)")

    if state.get("started") is not None and state.get("logic_version") != LOGIC_VERSION:
        migrate_to_v11(state)
        save_state(state)
        write_outputs(state)

    if "--once" in sys.argv:
        check_once(state)
        return

    while True:
        try:
            check_once(state)
        except urllib.error.HTTPError as e:
            log(f"HTTP error {e.code}, coba lagi siklus berikut")
        except Exception as e:
            log(f"error cek: {e}")
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
