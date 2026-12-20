#!/usr/bin/env python3
"""
ticket.py — тикет заявки для MetaTrader 5 простыми словами. Сам ничего НЕ отправляет.

  python3 ticket.py show          # тикеты из trader/orders.json: READY (риск PASS) или BLOCKED
  python3 ticket.py confirm       # пометить READY-тикет как подтверждённый вами (журнал)

Заявку вы ставите сами в MT5 (или её ставит ваш советник TD_Setup1_EngulfLimit на демо/реальном счёте).
Тикет пишется в trader/ticket_mt5.txt.
"""
import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def text(o):
    side_ru = "Buy Limit (покупка лимиткой)" if o["side"] == "buy" else "Sell Limit (продажа лимиткой)"
    return "\n".join([
        "Инструмент: %s (у брокера может называться XAUUSD+, GOLD, BTCUSD.m и т. п.)" % o["symbol"],
        "Тип: %s" % side_ru,
        "Объём: %s лот" % o.get("lots"),
        "Цена: %s" % o["entry"],
        "Stop Loss: %s" % o["stop"],
        "Take Profit: %s" % o["tp"],
        "Истечение: GTC (до отмены) — по времени не снимать",
        "Снять вручную, если цена коснётся %s раньше исполнения." % o["tp"],
        "После входа: без частичных закрытий и без переноса в безубыток.",
        "По стопу: −$%s, по тейку: +$%s" % (o.get("loss_at_stop"), o.get("gain_at_tp")),
        "",
        "Как поставить в MT5: Новый ордер (F9) → Тип: Отложенный ордер → %s → Цена, S/L, T/P, Объём → Истечение: GTC → Поставить."
        % ("Buy Limit" if o["side"] == "buy" else "Sell Limit"),
    ])


def main():
    ap = argparse.ArgumentParser(description="Тикет заявки для MT5")
    ap.add_argument("cmd", choices=["show", "confirm"])
    a = ap.parse_args()
    js = T.load_json("orders.json", {}) or {}
    orders = js.get("orders", [])
    if not orders:
        raise SystemExit("Нет trader/orders.json — trader-budget --write, затем trader-risk.")
    lines = []
    for o in orders:
        rc = o.get("risk_check")
        ready = bool(rc) and rc["verdict"] == "PASS"
        status = "READY" if ready else ("BLOCKED" if rc else "НЕ ПРОВЕРЕН (запустите trader-risk)")
        print("=== %s ===" % status)
        if rc and not ready:
            for r in rc["rules"]:
                if not r["ok"]:
                    print("  причина: %s — %s" % (r["rule"], r["detail"]))
        t = text(o)
        print(t)
        lines.append("=== %s ===\n%s\n" % (status, t))
        if a.cmd == "confirm":
            if not ready:
                print("\nНельзя подтвердить: тикет не READY.")
            else:
                o["confirmed"] = T.iso(time.time())
                print("\nПодтверждено %s. Заявку ставите вы в MT5." % o["confirmed"])
    os.makedirs(T.WORKDIR, exist_ok=True)
    with open(T.path("ticket_mt5.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    T.save_json("orders.json", {"orders": orders})
    print("\nТикет: %s. Этот скилл не отправляет заявки — только вы." % T.path("ticket_mt5.txt"))


if __name__ == "__main__":
    main()
