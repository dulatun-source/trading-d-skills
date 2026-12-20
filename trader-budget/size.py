#!/usr/bin/env python3
"""
size.py — лот для XAUUSD/BTCUSD от % риска и расстояния до стопа.

  python3 size.py                          # из trader/plan.json, баланс и риск из config
  python3 size.py --balance 5000 --risk-pct 0.5
  python3 size.py --write                  # записать заявку в trader/orders.json

Формула: риск $ = баланс × риск %; убыток на 1 лот = |вход − стоп| × контракт + комиссия за лот;
лот = риск $ / убыток на 1 лот, округление ВНИЗ до шага лота. Меньше минимального лота — заявки нет.
Контракт: XAUUSD 100 унций, BTCUSD 1 BTC (проверьте спецификацию своего брокера и поправьте config).
"""
import argparse
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def size(plan, spec, balance, risk_pct):
    risk_usd = balance * risk_pct / 100.0
    contract = float(spec["contract"])
    comm = float(spec.get("commission_per_lot", 0.0))
    per_lot = plan["risk"] * contract + comm
    step, mn, mx = float(spec["lot_step"]), float(spec["min_lot"]), float(spec["max_lot"])
    raw = risk_usd / per_lot
    lots = math.floor(raw / step + 1e-9) * step
    lots = min(lots, mx)
    dec = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    lots = round(lots, dec)
    ok = lots >= mn - 1e-12
    loss = lots * per_lot
    gain = lots * (plan["risk"] * plan["rr"] * contract) - lots * comm
    return {"lots": lots if ok else 0.0, "raw_lots": round(raw, 4), "risk_usd_budget": round(risk_usd, 2),
            "loss_at_stop": round(loss, 2) if ok else 0.0, "gain_at_tp": round(gain, 2) if ok else 0.0,
            "loss_per_lot": round(per_lot, 2), "ok": ok,
            "reason": None if ok else "даже %s лота рискует $%.2f — больше бюджета $%.2f; стоп слишком широкий"
            % (mn, mn * per_lot, risk_usd)}


def main():
    ap = argparse.ArgumentParser(description="Размер позиции")
    ap.add_argument("--balance", type=float)
    ap.add_argument("--risk-pct", type=float)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    cfg = T.load_config()
    plan = T.load_json("plan.json")
    if not plan:
        raise SystemExit("Нет trader/plan.json — сначала trader-exit plan.")
    sym = T.norm_symbol(plan["symbol"])
    spec = cfg["symbols"][sym]
    bal = a.balance or float(cfg["account"]["balance"])
    rp = a.risk_pct or float(cfg["account"]["risk_pct"])
    z = size(plan, spec, bal, rp)
    print("%s %s: вход %s, стоп %s (%s в цене), тейк %s" % (plan["order_type"], sym, plan["entry"], plan["stop"],
                                                            plan["risk"], plan["tp"]))
    print("Баланс $%.2f, риск %g%% = $%.2f; убыток на 1 лот $%.2f (контракт %g, комиссия $%g)"
          % (bal, rp, z["risk_usd_budget"], z["loss_per_lot"], spec["contract"], spec.get("commission_per_lot", 0)))
    if not z["ok"]:
        print("НЕТ ЗАЯВКИ: " + z["reason"])
    else:
        print("Лот: %s  (точно было бы %s, округлено вниз до шага %s)" % (z["lots"], z["raw_lots"], spec["lot_step"]))
        print("По стопу: −$%.2f, по тейку: +$%.2f" % (z["loss_at_stop"], z["gain_at_tp"]))
    if a.write:
        order = dict(plan)
        order.update({"lots": z["lots"], "balance": bal, "risk_pct": rp, "loss_at_stop": z["loss_at_stop"],
                      "gain_at_tp": z["gain_at_tp"], "sized": T.iso(time.time()), "size_ok": z["ok"],
                      "size_reason": z["reason"]})
        T.save_json("orders.json", {"orders": [order]})
        print("Записано в %s. Дальше: trader-risk." % T.path("orders.json"))


if __name__ == "__main__":
    main()
