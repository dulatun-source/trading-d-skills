#!/usr/bin/env python3
"""
scan.py — сканер сетапа №1 «Поглощение + лимитка» по XAUUSD и BTCUSD.

  python3 scan.py init                                   # создать trader/config.json с настройками
  python3 scan.py scan                                   # сигналы за 24 ч по XAUUSD и BTCUSD (онлайн)
  python3 scan.py scan --symbols XAUUSD --hours 72 --tf M3
  python3 scan.py scan --symbols XAUUSD --csv XAUUSD_M1.csv --tz-offset 2
  python3 scan.py zones add --symbol XAUUSD --low 3655 --high 3660 --kind "3x Big Power" --side buy
  python3 scan.py zones list | zones clear [--symbol XAUUSD]

Результат: trader/signals.json — сигналы и их состояние сейчас:
  pending — лимитка ещё не исполнена и не отменена (можно ставить);
  open    — лимитка исполнилась бы, сделка открыта;
  tp / sl — уже закрылась бы по тейку / стопу;
  cancel  — цена дошла до тейка раньше лимитки, заявка снята.
"""
import argparse
import bisect
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402

STATUS_RU = {"pending": "ждёт исполнения", "open": "открыта", "tp": "тейк", "sl": "стоп", "cancel": "снята (тейк раньше входа)"}


def cmd_scan(a):
    cfg = T.load_config()
    if a.tf:
        cfg["setup"]["tf_entry"] = a.tf
    if a.strong:
        cfg["setup"]["strength"] = "strong"
    syms = [T.norm_symbol(s) for s in a.symbols.split(",")]
    if a.csv and len(syms) != 1:
        raise SystemExit("--csv можно только с одним инструментом (--symbols XAUUSD)")
    tz = cfg["account"].get("timezone_hours", 5)
    days = a.days or max(3.0, a.hours / 24.0 + 2.0)   # +2 дня на волну M30
    allsig = []
    for sym in syms:
        spec = cfg["symbols"][sym]
        fine, entry, ctx = T.load_set(sym, cfg, days, a.csv, a.tz_offset)
        if not entry:
            print("%s: нет свечей" % sym)
            continue
        zones = T.load_zones(sym)
        since = entry[-1][0] - int(a.hours * 3600)
        sigs = T.find_signals(entry, ctx, cfg, spec, zones, since=since)
        ftimes = [b[0] for b in fine]
        last_price = fine[-1][4]
        print("\n%s %s — последняя закрытая свеча %s (UTC+%s), цена %s, зон в zones.json: %d"
              % (sym, cfg["setup"]["tf_entry"], T.fmt_time(entry[-1][0], tz), tz, last_price, len(zones)))
        if not sigs:
            print("  сигналов за %g ч нет" % a.hours)
        for s in sigs:
            res = T.simulate(s, fine, bisect.bisect_left(ftimes, s["t"]), spec)
            s["symbol"] = sym
            s["status_now"] = res["status"]
            s["last_price"] = last_price
            s.pop("i", None)
            allsig.append(s)
            print("  %s  %-4s %-6s Фибо %-4s (%.3f)  лимитка %-9s стоп %-9s тейк %-9s  %s%s"
                  % (T.fmt_time(s["t"], tz), "BUY" if s["side"] == "buy" else "SELL",
                     "сильн." if s["strength"] == "strong" else "слаб.", s["fib"], s["retr"],
                     s["entry"], s["stop"], s["tp"], STATUS_RU[res["status"]],
                     ("  [зона %s]" % s["zone"]["kind"]) if s.get("zone") else ""))
    allsig.sort(key=lambda s: s["t"], reverse=True)
    for k, s in enumerate(allsig):
        s["n"] = k + 1
    T.save_json("signals.json", {"generated": T.iso(time.time()), "setup": cfg["setup"], "signals": allsig})
    act = [s for s in allsig if s["status_now"] == "pending"]
    print("\nВсего сигналов: %d, ждут исполнения: %d. Сохранено в %s" % (len(allsig), len(act), T.path("signals.json")))
    if not any(T.load_zones(s) for s in syms):
        print("Внимание: зон Doji Bank нет. Без зон автоматический сетап на истории в минусе — "
              "отмечайте зоны (zones add) и проверяйте сигнал глазами.")


def cmd_zones(a):
    zs = T.load_json("zones.json", []) or []
    if a.action == "add":
        if a.low is None or a.high is None or not a.symbol:
            raise SystemExit("нужно --symbol --low --high")
        lo, hi = sorted([a.low, a.high])
        z = {"symbol": T.norm_symbol(a.symbol), "low": lo, "high": hi, "kind": a.kind, "tf": a.zone_tf,
             "added": T.iso(time.time())}
        if a.side:
            z["side"] = a.side
        if a.expires_hours:
            z["expires"] = T.iso(time.time() + a.expires_hours * 3600)
        zs.append(z)
        T.save_json("zones.json", zs)
        print("Зона добавлена: %s" % z)
    elif a.action == "clear":
        keep = [z for z in zs if a.symbol and T.norm_symbol(z["symbol"]) != T.norm_symbol(a.symbol)]
        T.save_json("zones.json", keep)
        print("Удалено зон: %d" % (len(zs) - len(keep)))
    else:
        if not zs:
            print("Зон нет")
        for i, z in enumerate(zs, 1):
            print("%d. %s %s–%s %s %s %s" % (i, z["symbol"], z["low"], z["high"], z.get("kind"),
                                             z.get("side", ""), ("до " + z["expires"]) if z.get("expires") else ""))


def main():
    ap = argparse.ArgumentParser(description="Сканер сетапа №1 (XAUUSD, BTCUSD)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="создать trader/config.json")
    s = sub.add_parser("scan")
    s.add_argument("--symbols", default="XAUUSD,BTCUSD")
    s.add_argument("--hours", type=float, default=24.0, help="за сколько часов показывать сигналы")
    s.add_argument("--tf", choices=["M3", "M5"], help="ТФ входа (по умолчанию из config: M5)")
    s.add_argument("--strong", action="store_true", help="только сильное поглощение")
    T.add_data_args(s)
    z = sub.add_parser("zones", help="ручные зоны Doji Bank")
    z.add_argument("action", choices=["add", "list", "clear"])
    z.add_argument("--symbol")
    z.add_argument("--low", type=float)
    z.add_argument("--high", type=float)
    z.add_argument("--kind", default="Doji Bank",
                   help='"3x Big Power", "2x Big Power", "Doji Bank", "3x Strong Zone", ...')
    z.add_argument("--side", choices=["buy", "sell"], help="только для покупок или только для продаж")
    z.add_argument("--zone-tf", default="M30")
    z.add_argument("--expires-hours", type=float)
    a = ap.parse_args()
    if a.cmd == "init":
        print("Создан trader/config.json" if T.write_default_config() else "trader/config.json уже есть")
    elif a.cmd == "scan":
        cmd_scan(a)
    else:
        cmd_zones(a)


if __name__ == "__main__":
    main()
