#!/usr/bin/env python3
"""
news.py — важные новости для XAUUSD и BTCUSD: экономический календарь (ForexFactory, бесплатно).

Золото и биткоин сильнее всего двигают новости по доллару США: ФРС (FOMC), CPI, NFP, PCE, GDP, ISM.

  python3 news.py                       # важные (High) новости USD на этой неделе
  python3 news.py --impact Medium       # плюс средние
  python3 news.py --currencies USD,EUR,CNY     # другие валюты
  python3 news.py --hours 12            # только ближайшие 12 часов

Пишет trader/news.json — окна запрета входа (по умолчанию 30 мин до и после, из config),
их читает риск-менеджер (trader-risk).
"""
import argparse
import datetime as dt
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402

URLS = {"this": "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
        "next": "https://nfs.faireconomy.media/ff_calendar_nextweek.json"}
RANK = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}
GOLD_HINT = ("FOMC", "Federal Funds", "CPI", "Non-Farm", "PCE", "GDP", "Powell", "Unemployment", "ISM",
             "Retail Sales", "PPI", "JOLTS", "Interest Rate")


def parse(ev):
    s = ev["date"]   # 2026-12-13T16:30:00-05:00
    d = dt.datetime.fromisoformat(s)
    return int(d.timestamp())


def main():
    ap = argparse.ArgumentParser(description="Календарь важных новостей для XAUUSD/BTCUSD")
    ap.add_argument("--currencies", default="USD")
    ap.add_argument("--impact", default="High", choices=["High", "Medium", "Low"])
    ap.add_argument("--this-only", action="store_true", help="только текущая неделя (по умолчанию + следующая, если опубликована)")
    ap.add_argument("--hours", type=float, help="показать только ближайшие N часов")
    a = ap.parse_args()
    cfg = T.load_config()
    acc = cfg["account"]
    tz = acc.get("timezone_hours", 5)
    before, after = acc.get("news_block_min_before", 30), acc.get("news_block_min_after", 30)
    curs = {c.strip().upper() for c in a.currencies.split(",")}
    events = []
    for k in (["this"] if a.this_only else ["this", "next"]):
        try:
            events += T.http_json(URLS[k], tries=1 if k == "next" else 3)
        except Exception as e:  # noqa: BLE001
            if k == "this":
                print("Календарь недоступен: %s" % e)
    now = time.time()
    out = []
    for ev in events:
        if ev.get("country", "").upper() not in curs or RANK.get(ev.get("impact"), 0) < RANK[a.impact]:
            continue
        try:
            t = parse(ev)
        except (ValueError, KeyError):
            continue
        out.append({"time": T.iso(t), "t": t, "currency": ev["country"], "impact": ev["impact"], "title": ev["title"],
                    "forecast": ev.get("forecast", ""), "previous": ev.get("previous", ""),
                    "block_from": T.iso(t - before * 60), "block_to": T.iso(t + after * 60),
                    "key_for_gold": any(h.lower() in ev["title"].lower() for h in GOLD_HINT)})
    out.sort(key=lambda e: e["t"])
    T.save_json("news.json", {"generated": T.iso(now), "block_min_before": before, "block_min_after": after,
                              "events": out})
    shown = [e for e in out if e["t"] + after * 60 >= now and (a.hours is None or e["t"] <= now + a.hours * 3600)]
    print("Новости %s, важность от %s, время UTC+%s:" % (",".join(sorted(curs)), a.impact, tz))
    if not shown:
        print("  впереди ничего нет")
        if out and out[-1]["t"] < now:
            print("  (календарь этой недели уже прошёл, а на следующую неделю ForexFactory ещё не опубликовал — "
                  "запустите снова в понедельник; окна запрета сейчас не действуют)")
    for e in shown:
        mark = "★" if e["key_for_gold"] else " "
        state = ""
        if e["t"] - before * 60 <= now <= e["t"] + after * 60:
            state = "  ← СЕЙЧАС ОКНО ЗАПРЕТА ВХОДА"
        print(" %s %s  %s %-6s %s  (прогноз %s, было %s)%s" % (mark, T.fmt_time(e["t"], tz), e["currency"],
                                                             e["impact"], e["title"], e["forecast"] or "—",
                                                             e["previous"] or "—", state))
    print("\n★ — новости, которые обычно сильнее всего двигают золото и биткоин.")
    print("Окна запрета: %d мин до и %d мин после. Сохранено в %s" % (before, after, T.path("news.json")))


if __name__ == "__main__":
    main()
