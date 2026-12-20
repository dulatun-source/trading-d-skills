#!/usr/bin/env python3
"""
check.py — риск-менеджер: каждая заявка из trader/orders.json проверяется по лимитам. PASS или BLOCK.

  python3 check.py                         # проверить заявки
  python3 check.py --spread 0.31           # плюс текущий спред с терминала
  python3 check.py record --pnl -48.5      # записать закрытую сегодня сделку ($) в журнал дня
  python3 check.py record --pnl 145 --symbol XAUUSD
  python3 check.py today                   # что уже было сегодня

Проверки: инструмент (только XAUUSD/BTCUSD), лот > 0, убыток по стопу ≤ бюджета риска,
тейк ≥ 1:3 (сетап), стоп ≥ минимального и ≥ stop level, стоп не меньше двух спредов,
сделок за день ≤ лимита, дневной убыток не превышен, торговые часы, окно новостей (trader/news.json),
спред ≤ максимума, одна позиция/заявка одновременно (если в config так).
"""
import argparse
import datetime as dt
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def today_key(tzh):
    return (dt.datetime.now(T.UTC) + dt.timedelta(hours=tzh)).strftime("%Y-%m-%d")


def in_hours(spec_str, now_utc):
    m = now_utc.hour * 60 + now_utc.minute
    for part in spec_str.split(","):
        a, b = part.strip().split("-")
        ma = int(a[:2]) * 60 + int(a[3:5])
        mb = int(b[:2]) * 60 + int(b[3:5])
        if (ma <= m < mb) if ma <= mb else (m >= ma or m < mb):
            return True
    return False


def check(order, cfg, journal, news, spread, open_count):
    acc = cfg["account"]
    res = []

    def rule(name, ok, detail):
        res.append({"rule": name, "ok": bool(ok), "detail": detail})

    try:
        sym = T.norm_symbol(order.get("symbol"))
        spec = cfg["symbols"][sym]
        rule("инструмент", True, sym)
    except SystemExit as e:
        rule("инструмент", False, str(e))
        return res
    rule("лот", order.get("lots", 0) > 0, "лот %s%s" % (order.get("lots"), "" if order.get("size_ok", True)
                                                        else " — " + str(order.get("size_reason"))))
    budget = float(order.get("balance", acc["balance"])) * float(order.get("risk_pct", acc["risk_pct"])) / 100
    rule("риск на сделку", order.get("loss_at_stop", 0) <= budget + 0.01,
         "по стопу −$%s при бюджете $%.2f" % (order.get("loss_at_stop"), budget))
    rr = abs(order["tp"] - order["entry"]) / order["risk"] if order.get("risk") else 0
    need = float(cfg["setup"]["rr"])
    rule("тейк / риск", rr >= need - 0.01, "1:%.2f (нужно 1:%g)" % (rr, need))
    rule("мин. стоп", order["risk"] >= float(spec.get("min_risk", 0)), "стоп %s, минимум %s" % (order["risk"], spec.get("min_risk", 0)))
    rule("stop level", order["risk"] >= float(spec.get("stop_level", 0)), "stop level %s" % spec.get("stop_level", 0))
    sp = spread if spread is not None else float(spec.get("spread", 0))
    rule("стоп и спред", sp == 0 or order["risk"] >= 2 * sp,
         "стоп %s, спред %s (%.0f%% риска)" % (order["risk"], sp, 100 * sp / order["risk"] if order["risk"] else 0))
    if spread is not None and float(spec.get("max_spread", 0)) > 0:
        rule("фильтр спреда", spread <= float(spec["max_spread"]), "спред %s, максимум %s" % (spread, spec["max_spread"]))
    trades = journal.get("trades", [])
    rule("сделок за день", len(trades) < int(acc["max_trades_day"]),
         "уже %d из %d" % (len(trades), int(acc["max_trades_day"])))
    pnl = sum(float(x.get("pnl", 0)) for x in trades)
    lim = -float(acc["balance"]) * float(acc["daily_loss_pct"]) / 100
    worst = pnl - float(order.get("loss_at_stop", 0))
    rule("дневной лимит убытка", worst >= lim - 0.01,
         "сегодня %+.2f$, со стопом этой сделки %+.2f$, лимит %.2f$" % (pnl, worst, lim))
    now = dt.datetime.now(T.UTC)
    rule("торговые часы", in_hours(acc["trade_hours_utc"], now), "UTC %s, разрешено %s" % (now.strftime("%H:%M"), acc["trade_hours_utc"]))
    blocked = None
    for e in (news or {}).get("events", []):
        if T.parse_iso(e["block_from"]) <= time.time() <= T.parse_iso(e["block_to"]):
            blocked = e
    if news is None:
        rule("новости", True, "trader/news.json нет — новости НЕ проверены, запустите trader-news")
    else:
        rule("новости", blocked is None, "окно запрета: %s %s" % (blocked["title"], blocked["time"]) if blocked else "окон запрета сейчас нет")
    if acc.get("one_at_a_time", True):
        rule("одна позиция", open_count == 0, "открыто позиций/заявок: %d" % open_count)
    return res


def main():
    ap = argparse.ArgumentParser(description="Риск-менеджер")
    ap.add_argument("cmd", nargs="?", default="check", choices=["check", "record", "today"])
    ap.add_argument("--spread", type=float, help="текущий спред из терминала")
    ap.add_argument("--open", type=int, default=0, help="сколько позиций/заявок уже открыто")
    ap.add_argument("--pnl", type=float)
    ap.add_argument("--symbol", default="")
    a = ap.parse_args()
    cfg = T.load_config()
    tzh = cfg["account"].get("timezone_hours", 5)
    jall = T.load_json("journal_days.json", {}) or {}
    key = today_key(tzh)
    journal = jall.get(key, {"trades": []})
    if a.cmd == "record":
        if a.pnl is None:
            raise SystemExit("нужно --pnl")
        journal["trades"].append({"pnl": a.pnl, "symbol": a.symbol, "time": T.iso(time.time())})
        jall[key] = journal
        T.save_json("journal_days.json", jall)
        print("Записано. Сегодня сделок %d, итог %+.2f$" % (len(journal["trades"]), sum(x["pnl"] for x in journal["trades"])))
        return
    if a.cmd == "today":
        print("%s: сделок %d, итог %+.2f$" % (key, len(journal["trades"]), sum(x["pnl"] for x in journal["trades"])))
        return
    orders = (T.load_json("orders.json", {}) or {}).get("orders", [])
    if not orders:
        raise SystemExit("Нет trader/orders.json — сначала trader-budget --write.")
    news = T.load_json("news.json")
    if news and time.time() - T.parse_iso(news["generated"]) > 7 * 86400:
        print("! trader/news.json старше недели — обновите trader-news")
    out = []
    for o in orders:
        res = check(o, cfg, journal, news, a.spread, a.open)
        verdict = "PASS" if all(r["ok"] for r in res) else "BLOCK"
        o["risk_check"] = {"verdict": verdict, "rules": res, "checked": T.iso(time.time())}
        out.append(o)
        print("%s %s @ %s, лот %s → %s" % (o["order_type"], o["symbol"], o["entry"], o.get("lots"), verdict))
        for r in res:
            print("  %s %-22s %s" % ("✓" if r["ok"] else "✗", r["rule"], r["detail"]))
    T.save_json("orders.json", {"orders": out})
    print("\nРезультат записан в %s. Дальше: trader-broker show." % T.path("orders.json"))


if __name__ == "__main__":
    main()
