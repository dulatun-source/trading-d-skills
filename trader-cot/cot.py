#!/usr/bin/env python3
"""
cot.py — позиции крупных игроков по золоту и биткоину: отчёт CFTC Commitments of Traders (COT).

  python3 cot.py                       # золото (COMEX) и биткоин (CME), последние недели
  python3 cot.py --symbols XAUUSD --weeks 8
  python3 cot.py --years 3             # COT-индекс считается за 3 года

Данные: CFTC (publicreporting.cftc.gov), бесплатно, раз в неделю: позиции на вторник, публикация в пятницу.
Спекулянты (non-commercial) — фонды и крупные трейдеры; коммерсанты (commercial) — хеджеры, производители.
COT-индекс: где сейчас чистая позиция спекулянтов между минимумом (0) и максимумом (100) за период.
Это фон для недель и месяцев, не сигнал на M5.
"""
import argparse
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402

MARKETS = {"XAUUSD": ("088691", "Золото, COMEX"), "BTCUSD": ("133741", "Биткоин, CME (BTC)")}
URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json?"


def fetch(code, weeks):
    q = {"$where": "cftc_contract_market_code='%s'" % code, "$order": "report_date_as_yyyy_mm_dd DESC",
         "$limit": str(weeks)}
    rows = T.http_json(URL + urllib.parse.urlencode(q))
    out = []
    for r in rows:
        ncl, ncs = int(r["noncomm_positions_long_all"]), int(r["noncomm_positions_short_all"])
        cl, cs = int(r["comm_positions_long_all"]), int(r["comm_positions_short_all"])
        out.append({"date": r["report_date_as_yyyy_mm_dd"][:10], "oi": int(r["open_interest_all"]),
                    "spec_net": ncl - ncs, "comm_net": cl - cs, "spec_long": ncl, "spec_short": ncs})
    return out


def main():
    ap = argparse.ArgumentParser(description="COT: позиции крупных игроков")
    ap.add_argument("--symbols", default="XAUUSD,BTCUSD")
    ap.add_argument("--weeks", type=int, default=6, help="сколько последних недель показать")
    ap.add_argument("--years", type=float, default=3)
    a = ap.parse_args()
    res = {}
    for s in a.symbols.split(","):
        sym = T.norm_symbol(s)
        code, name = MARKETS[sym]
        try:
            rows = fetch(code, int(a.years * 52) + 1)
        except Exception as e:  # noqa: BLE001
            print("%s: CFTC недоступен (%s)" % (name, e))
            continue
        if not rows:
            print("%s: нет данных" % name)
            continue
        nets = [r["spec_net"] for r in rows]
        lo, hi = min(nets), max(nets)
        idx = 100.0 * (nets[0] - lo) / (hi - lo) if hi > lo else 50.0
        print("\n%s — отчёт на %s (откр. интерес %s контрактов)" % (name, rows[0]["date"], rows[0]["oi"]))
        print("  спекулянты нетто: %+d (лонг %d / шорт %d), %.1f%% открытого интереса"
              % (rows[0]["spec_net"], rows[0]["spec_long"], rows[0]["spec_short"], 100.0 * rows[0]["spec_net"] / rows[0]["oi"]))
        print("  коммерсанты нетто: %+d" % rows[0]["comm_net"])
        print("  COT-индекс спекулянтов за %g г.: %.0f из 100%s" % (a.years, idx,
              " — у верхней границы, толпа уже в лонгах" if idx >= 85 else
              " — у нижней границы, позиций мало" if idx <= 15 else ""))
        print("  по неделям (нетто спекулянтов, изменение):")
        for k in range(min(a.weeks, len(rows))):
            ch = rows[k]["spec_net"] - rows[k + 1]["spec_net"] if k + 1 < len(rows) else 0
            print("    %s  %+8d  (%+d)" % (rows[k]["date"], rows[k]["spec_net"], ch))
        res[sym] = {"latest": rows[0], "cot_index": round(idx, 1), "weeks": rows[:a.weeks]}
    T.save_json("cot.json", {"generated": T.iso(time.time()), "markets": res})
    print("\nСохранено в %s. Позиции на вторник, публикация в пятницу; это недельный фон, не сигнал входа." % T.path("cot.json"))


if __name__ == "__main__":
    main()
