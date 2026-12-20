#!/usr/bin/env python3
"""
alerts.py — ценовые алерты по XAUUSD/BTCUSD и по плану сделки сетапа №1.

  python3 alerts.py add --from-plan                         # вход, стоп, тейк, «тейк раньше входа → снять заявку»
  python3 alerts.py add --symbol XAUUSD --price 3650 --below --note "лой волны"
  python3 alerts.py add --news                              # напомнить за 15 мин до важных новостей (trader/news.json)
  python3 alerts.py check                                   # проверить по свежим M1, каждый алерт звенит один раз
  python3 alerts.py watch --every 60 --minutes 120
  python3 alerts.py list | clear

Алерты проверяются, только пока работает скрипт. Для круглосуточных уведомлений надёжнее алерты MT5
(в терминале: правый клик по уровню → Торговля/Алерт), этот скилл подскажет уровни.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def load():
    return T.load_json("alerts.json", {"alerts": [], "plan_state": None}) or {"alerts": [], "plan_state": None}


def cmd_add(a, st):
    now = T.iso(time.time())
    if a.from_plan:
        p = T.load_json("plan.json")
        if not p:
            raise SystemExit("Нет trader/plan.json")
        st["plan_state"] = {"symbol": p["symbol"], "side": p["side"], "entry": p["entry"], "stop": p["stop"],
                            "tp": p["tp"], "state": "pending", "since": now, "rung": []}
        print("План на контроле: %s %s, вход %s, стоп %s, тейк %s" % (p["order_type"], p["symbol"], p["entry"], p["stop"], p["tp"]))
        print("Уровни для алертов MT5: %s (вход), %s (стоп), %s (тейк)" % (p["entry"], p["stop"], p["tp"]))
    if a.news:
        js = T.load_json("news.json")
        if not js:
            raise SystemExit("Нет trader/news.json — сначала trader-news")
        k = 0
        for e in js["events"]:
            if e["t"] > time.time():
                st["alerts"].append({"kind": "time", "at": e["t"] - a.lead * 60,
                                     "note": "через %d мин: %s %s" % (a.lead, e["currency"], e["title"]), "done": False})
                k += 1
        print("Добавлено напоминаний о новостях: %d" % k)
    if a.price is not None:
        if not a.symbol or not (a.above or a.below):
            raise SystemExit("нужно --symbol и --above или --below")
        st["alerts"].append({"kind": "price", "symbol": T.norm_symbol(a.symbol), "price": a.price,
                             "dir": "above" if a.above else "below", "note": a.note or "", "since": now, "done": False})
        print("Алерт: %s %s %s" % (T.norm_symbol(a.symbol), "≥" if a.above else "≤", a.price))
    T.save_json("alerts.json", st)


def cmd_check(st, cfg):
    tz = cfg["account"].get("timezone_hours", 5)
    rang = []
    cache = {}

    def bars(sym, since):
        if sym not in cache:
            cache[sym] = T.get_bars(sym, "M1", 2, cfg)
        t0 = T.parse_iso(since)
        return [b for b in cache[sym] if b[0] >= t0 - 60]

    now = time.time()
    for al in st["alerts"]:
        if al["done"]:
            continue
        if al["kind"] == "time" and now >= al["at"]:
            al["done"] = True
            rang.append(al["note"])
        elif al["kind"] == "price":
            for b in bars(al["symbol"], al["since"]):
                if (al["dir"] == "above" and b[2] >= al["price"]) or (al["dir"] == "below" and b[3] <= al["price"]):
                    al["done"] = True
                    rang.append("%s %s %s в %s %s" % (al["symbol"], "достиг" if al["dir"] == "above" else "опустился до",
                                                      al["price"], T.fmt_time(b[0], tz), al["note"]))
                    break
    ps = st.get("plan_state")
    if ps and ps["state"] in ("pending", "open"):
        spec = cfg["symbols"][T.norm_symbol(ps["symbol"])]
        sp = float(spec.get("spread", 0))
        buy = ps["side"] == "buy"
        for b in bars(T.norm_symbol(ps["symbol"]), ps["since"]):
            t, o, h, l, c = b
            if ps["state"] == "pending":
                tp_hit = h >= ps["tp"] if buy else l + sp <= ps["tp"]
                fill = l + sp <= ps["entry"] if buy else h >= ps["entry"]
                if tp_hit:
                    ps["state"] = "cancel"
                    rang.append("СНЯТЬ ЗАЯВКУ: цена коснулась тейка %s раньше входа (%s)" % (ps["tp"], T.fmt_time(t, tz)))
                    break
                if fill:
                    ps["state"] = "open"
                    rang.append("ЛИМИТКА ИСПОЛНЕНА: вход %s (%s)" % (ps["entry"], T.fmt_time(t, tz)))
                    if (l <= ps["stop"]) if buy else (h + sp >= ps["stop"]):
                        ps["state"] = "sl"
                        rang.append("СТОП %s (%s)" % (ps["stop"], T.fmt_time(t, tz)))
                        break
                    continue
            if ps["state"] == "open":
                sl = (l <= ps["stop"]) if buy else (h + sp >= ps["stop"])
                tp = (h >= ps["tp"]) if buy else (l + sp <= ps["tp"])
                if sl:
                    ps["state"] = "sl"
                    rang.append("СТОП %s (%s)" % (ps["stop"], T.fmt_time(t, tz)))
                    break
                if tp:
                    ps["state"] = "tp"
                    rang.append("ТЕЙК %s (%s)" % (ps["tp"], T.fmt_time(t, tz)))
                    break
        ps["since"] = T.iso(now - 120)
    T.save_json("alerts.json", st)
    return rang


def main():
    ap = argparse.ArgumentParser(description="Алерты")
    ap.add_argument("cmd", choices=["add", "check", "watch", "list", "clear"])
    ap.add_argument("--from-plan", action="store_true")
    ap.add_argument("--news", action="store_true")
    ap.add_argument("--lead", type=int, default=15)
    ap.add_argument("--symbol")
    ap.add_argument("--price", type=float)
    ap.add_argument("--above", action="store_true")
    ap.add_argument("--below", action="store_true")
    ap.add_argument("--note")
    ap.add_argument("--every", type=float, default=60)
    ap.add_argument("--minutes", type=float, default=60)
    a = ap.parse_args()
    cfg = T.load_config()
    st = load()
    if a.cmd == "add":
        cmd_add(a, st)
    elif a.cmd == "clear":
        T.save_json("alerts.json", {"alerts": [], "plan_state": None})
        print("Алерты очищены")
    elif a.cmd == "list":
        ps = st.get("plan_state")
        if ps:
            print("План: %s %s вход %s стоп %s тейк %s — состояние %s" % (ps["symbol"], ps["side"], ps["entry"], ps["stop"], ps["tp"], ps["state"]))
        for al in st["alerts"]:
            print("%s %s" % ("✓" if al["done"] else "•", al.get("note") or "%s %s %s" % (al.get("symbol"), al.get("dir"), al.get("price"))))
    elif a.cmd == "check":
        r = cmd_check(st, cfg)
        print("\n".join("🔔 " + x for x in r) if r else "Ничего не сработало")
    else:
        end = time.time() + a.minutes * 60
        while time.time() < end:
            for x in cmd_check(st, cfg):
                print("🔔 " + x, flush=True)
            time.sleep(a.every)
        print("Наблюдение закончено")


if __name__ == "__main__":
    main()
