#!/usr/bin/env python3
"""
exit.py — план сделки по сетапу №1 ДО входа: лимитка, стоп, тейк 1:3, правило отмены.

  python3 exit.py plan --from-entry                 # из trader/entry.json (сигнал trader-entry)
  python3 exit.py plan --from-signal 1              # сигнал №1 из trader/signals.json (trader-scanner)
  python3 exit.py plan --symbol XAUUSD --side sell --entry 3662.40 --stop 3664.90   # вручную
  python3 exit.py show

Правила (документ сетапа №1):
  * лимитка по open поглощённой свечи; стоп за экстремум поглощающей (+ отступ из config);
  * тейк = 3R; без отмены по времени;
  * заявка снимается, только если цена дошла до тейка раньше, чем исполнилась лимитка;
  * без частичных закрытий и без безубытка: выход только по тейку или по стопу.
Пишет trader/plan.json.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def build(sym, side, entry, stop, rr, cfg, src):
    spec = cfg["symbols"][sym]
    d = int(spec.get("digits", 2))
    risk = (entry - stop) if side == "buy" else (stop - entry)
    if risk <= 0:
        raise SystemExit("Стоп не с той стороны: для покупки стоп ниже входа, для продажи выше.")
    tp = entry + rr * risk if side == "buy" else entry - rr * risk
    notes = []
    if spec.get("min_risk") and risk < spec["min_risk"]:
        notes.append("стоп %.2f меньше минимального %.2f из config" % (risk, spec["min_risk"]))
    if spec.get("stop_level") and risk < spec["stop_level"]:
        notes.append("стоп ближе stop level брокера")
    sp = float(spec.get("spread", 0))
    if sp and sp / risk > 0.2:
        notes.append("спред %.2f — это %.0f%% риска: издержки съедают большую часть преимущества"
                     % (sp, 100 * sp / risk))
    plan = {
        "created": T.iso(time.time()), "source": src, "symbol": sym, "side": side,
        "order_type": "BUY LIMIT" if side == "buy" else "SELL LIMIT",
        "entry": round(entry, d), "stop": round(stop, d), "tp": round(tp, d), "risk": round(risk, d), "rr": rr,
        "cancel_rule": "снять заявку, если цена коснётся %s раньше исполнения лимитки" % round(tp, d),
        "time_cancel": None, "partial_close": False, "breakeven": False, "warnings": notes,
    }
    return plan


def main():
    ap = argparse.ArgumentParser(description="План выхода сетапа №1")
    ap.add_argument("cmd", choices=["plan", "show"])
    ap.add_argument("--from-entry", action="store_true")
    ap.add_argument("--from-signal", type=int)
    ap.add_argument("--symbol")
    ap.add_argument("--side", choices=["buy", "sell"])
    ap.add_argument("--entry", type=float)
    ap.add_argument("--stop", type=float)
    ap.add_argument("--rr", type=float)
    a = ap.parse_args()
    cfg = T.load_config()
    if a.cmd == "show":
        p = T.load_json("plan.json")
        if not p:
            raise SystemExit("Плана нет. Сначала: exit.py plan ...")
        show(p)
        return
    rr = a.rr or float(cfg["setup"]["rr"])
    if a.from_entry:
        s = T.load_json("entry.json")
        if not s:
            raise SystemExit("Нет trader/entry.json — сначала trader-entry check.")
        plan = build(T.norm_symbol(s["symbol"]), s["side"], s["entry"], s["stop"], rr, cfg, "entry " + s["time"])
        plan["signal"] = s
    elif a.from_signal:
        js = T.load_json("signals.json", {}) or {}
        sigs = [x for x in js.get("signals", []) if x.get("n") == a.from_signal]
        if not sigs:
            raise SystemExit("Нет сигнала №%d в trader/signals.json" % a.from_signal)
        s = sigs[0]
        if s.get("status_now") not in ("pending", None):
            print("Внимание: у сигнала статус «%s», заявка уже не актуальна." % s["status_now"])
        plan = build(T.norm_symbol(s["symbol"]), s["side"], s["entry"], s["stop"], rr, cfg, "signal %s" % s["time"])
        plan["signal"] = s
    else:
        if not (a.symbol and a.side and a.entry and a.stop):
            raise SystemExit("Нужно --from-entry, --from-signal N или --symbol --side --entry --stop")
        plan = build(T.norm_symbol(a.symbol), a.side, a.entry, a.stop, rr, cfg, "manual")
    T.save_json("plan.json", plan)
    show(plan)
    print("\nСохранено в %s. Дальше: trader-timemachine run, trader-budget." % T.path("plan.json"))


def show(p):
    print("%s %s" % (p["order_type"], p["symbol"]))
    print("  вход (лимитка): %s" % p["entry"])
    print("  стоп:           %s   (риск %s в цене)" % (p["stop"], p["risk"]))
    print("  тейк 1:%g:      %s" % (p["rr"], p["tp"]))
    print("  отмена: %s; по времени не снимать" % p["cancel_rule"])
    print("  без частичных закрытий и без безубытка")
    for w in p.get("warnings", []):
        print("  ! " + w)


if __name__ == "__main__":
    main()
