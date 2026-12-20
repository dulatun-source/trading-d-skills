#!/usr/bin/env python3
"""
entry.py — следит за XAUUSD/BTCUSD свеча за свечой и говорит, когда появился вход по сетапу №1.

  python3 entry.py check XAUUSD                 # последняя закрытая свеча M5: triggered / waiting
  python3 entry.py check XAUUSD --explain 6     # почему последние 6 свечей НЕ сигнал
  python3 entry.py check BTCUSD --tf M3
  python3 entry.py watch XAUUSD --every 60 --minutes 120   # ждать сигнал до 2 часов

Работает только по закрытым свечам. При сигнале пишет trader/entry.json (его берёт trader-exit).
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def evaluate(a, cfg, quiet=False):
    sym = T.norm_symbol(a.symbol)
    spec = cfg["symbols"][sym]
    tz = cfg["account"].get("timezone_hours", 5)
    fine, entry, ctx = T.load_set(sym, cfg, a.days or 3, a.csv, a.tz_offset)
    c = T.Context(ctx, cfg["setup"]["tf_context"])
    zones = T.load_zones(sym)
    i = len(entry) - 1
    sig, why = T.check_bar(entry, i, c, cfg, spec, zones)
    if not quiet:
        print("%s %s, свеча %s (UTC+%s) закрыта, close %s" % (sym, cfg["setup"]["tf_entry"],
                                                              T.fmt_time(entry[i][0], tz), tz, entry[i][4]))
        for k in range(max(1, i - a.explain + 1), i):
            _, w = T.check_bar(entry, k, c, cfg, spec, zones)
            print("  %s — %s" % (T.fmt_time(entry[k][0], tz), "; ".join(w)))
        print("  %s — %s" % (T.fmt_time(entry[i][0], tz), "; ".join(why)))
    return sym, sig, entry[i][0], why


def report(sym, sig):
    if sig:
        sig["symbol"] = sym
        T.save_json("entry.json", sig)
        print("\nTRIGGERED: %s %s, лимитка %s, стоп %s, тейк %s. Сохранено в %s"
              % (sym, "BUY LIMIT" if sig["side"] == "buy" else "SELL LIMIT", sig["entry"], sig["stop"], sig["tp"],
                 T.path("entry.json")))
        print("Дальше: trader-exit (план), trader-timemachine (шансы), trader-budget (лот), trader-risk.")
    else:
        print("\nWAITING: на последней закрытой свече сигнала нет.")


def main():
    ap = argparse.ArgumentParser(description="Таймер входа сетапа №1")
    ap.add_argument("cmd", choices=["check", "watch"])
    ap.add_argument("symbol")
    ap.add_argument("--tf", choices=["M3", "M5"])
    ap.add_argument("--strong", action="store_true")
    ap.add_argument("--explain", type=int, default=1, help="показать разбор последних N свечей")
    ap.add_argument("--every", type=float, default=60, help="watch: проверять каждые N секунд")
    ap.add_argument("--minutes", type=float, default=60, help="watch: сколько минут ждать")
    T.add_data_args(ap)
    a = ap.parse_args()
    cfg = T.load_config()
    if a.tf:
        cfg["setup"]["tf_entry"] = a.tf
    if a.strong:
        cfg["setup"]["strength"] = "strong"
    if a.cmd == "check":
        sym, sig, _, _ = evaluate(a, cfg)
        report(sym, sig)
        return
    if a.csv:
        raise SystemExit("watch работает только онлайн (без --csv)")
    end = time.time() + a.minutes * 60
    last_bar = None
    while True:
        sym, sig, bar_t, why = evaluate(a, cfg, quiet=True)
        if bar_t != last_bar:
            print("%s свеча %s: %s" % (sym, T.fmt_time(bar_t, cfg["account"].get("timezone_hours", 5)),
                                       "; ".join(why)), flush=True)
            if sig:
                report(sym, sig)
                return
        last_bar = bar_t
        if time.time() + a.every > end:
            print("\nWAITING: за %g мин сигнала не было." % a.minutes)
            return
        time.sleep(a.every)


if __name__ == "__main__":
    main()
