#!/usr/bin/env python3
"""
timemachine.py — «Машина времени» для сетапа №1 на XAUUSD и BTCUSD.

  python3 timemachine.py run                         # план из trader/plan.json: 10 000 сценариев + история сетапа
  python3 timemachine.py run --hours 48 --sims 10000 --seed 19
  python3 timemachine.py history XAUUSD --days 60    # все срабатывания сетапа за 60 дней, метрики, по месяцам
  python3 timemachine.py history XAUUSD --csv XAUUSD_M1.csv --tz-offset 2 --split 0.7
  python3 timemachine.py sequence --trades 50        # 10 000 вариантов следующих 50 сделок из истории

run — две части:
  1) 10 000 сценариев: каждая следующая свеча M5 берётся из прошлых дней этого инструмента
     в то же время суток (с учётом гэпа к прошлому закрытию). Заявка живёт по правилам сетапа
     (отмена при касании тейка до входа, стоп раньше тейка на одной свече). Итог: доли тейк / стоп /
     отмена / не исполнилась / открыта к концу горизонта.
  2) История: тот же сетап на реальных свечах за --days дней — сколько раз сработал и чем кончилось.

Сценарии — модель, а не прогноз: они берут движение из прошлого и не знают о новостях.
"""
import argparse
import bisect
import csv
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402


def monte_carlo(plan, bars, spec, sims, steps, seed):
    """bars — M5 история. Бутстрап свечей по слотам времени суток."""
    sec = 300
    per_day = 86400 // sec
    slots = [[] for _ in range(per_day)]
    for k in range(1, len(bars)):
        t, o, h, l, c = bars[k]
        pc = bars[k - 1][4]
        if bars[k][0] - bars[k - 1][0] > 4 * 3600:   # через выходные — гэп не берём
            pc = o
        if o <= 0 or pc <= 0:
            continue
        slots[(t % 86400) // sec].append((o / pc, h / o, l / o, c / o))
    filled_slots = [s for s in slots if s]
    if len(filled_slots) < per_day // 3:
        raise SystemExit("Мало истории для сценариев")
    rng = random.Random(seed)
    side, e, s, tp = plan["side"], plan["entry"], plan["stop"], plan["tp"]
    sp = float(spec.get("spread", 0.0))
    p0 = bars[-1][4]
    slot0 = ((bars[-1][0] + sec) % 86400) // sec
    counts = {"tp": 0, "sl": 0, "cancel": 0, "pending": 0, "open": 0}
    fill_steps = []
    buy = side == "buy"
    for _ in range(sims):
        p = p0
        filled = False
        res = None
        for k in range(steps):
            pool = slots[(slot0 + k) % per_day]
            if not pool:
                continue
            g, hh, ll, cc = pool[rng.randrange(len(pool))]
            o = p * g
            h, l, c = o * hh, o * ll, o * cc
            if not filled:
                if buy:
                    tp_hit, fill = h >= tp, l + sp <= e
                else:
                    tp_hit, fill = l + sp <= tp, h >= e
                if tp_hit:
                    res = "cancel"
                    break
                if fill:
                    filled = True
                    fill_steps.append(k)
                    if (l <= s) if buy else (h + sp >= s):
                        res = "sl"
                        break
            else:
                sl_hit = (l <= s) if buy else (h + sp >= s)
                tp_hit = (h >= tp) if buy else (l + sp <= tp)
                if sl_hit:
                    res = "sl"
                    break
                if tp_hit:
                    res = "tp"
                    break
            p = c
        counts[res or ("open" if filled else "pending")] += 1
    return {k: round(100.0 * v / sims, 1) for k, v in counts.items()}, p0, fill_steps


def history_block(sym, cfg, days, csv_path, tz_off, split, tz, save=True, quiet=False):
    spec = cfg["symbols"][sym]
    fine, entry, ctx = T.load_set(sym, cfg, days, csv_path, tz_off)
    sigs, trades = T.backtest(entry, ctx, fine, cfg, spec, T.load_zones(sym))
    closed = [x for x in trades if x["r"] is not None]
    rs = [x["r"] for x in closed]
    times = [x["time"] for x in closed]
    st = T.stats(rs, times)
    out = {"symbol": sym, "from": T.iso(entry[0][0]), "to": T.iso(entry[-1][0]), "signals": len(sigs),
           "taken": len(trades), "cancelled": sum(1 for x in trades if x["status"] == "cancel"), "stats": st,
           "split": T.split_stats(rs, times, split) if len(rs) >= 10 else None,
           "warnings": T.warnings_for(st)}
    groups = {}
    for x in closed:
        for key in ("strength", "fib", "side"):
            g = groups.setdefault("%s=%s" % (key, x[key]), [])
            g.append(x["r"])
    out["groups"] = {k: T.stats(v) for k, v in sorted(groups.items())}
    if save:
        os.makedirs(T.WORKDIR, exist_ok=True)
        fn = T.path("history_%s.csv" % sym)
        with open(fn, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time", "side", "strength", "fib", "entry", "stop", "tp", "risk", "status", "fill", "exit", "r", "zone"])
            for x in trades:
                w.writerow([x["time"], x["side"], x["strength"], x["fib"], x["entry"], x["stop"], x["tp"], x["risk"],
                            x["status"], x["fill"], x["exit"], "" if x["r"] is None else round(x["r"], 3), x["zone"] or ""])
        out["file"] = fn
    if not quiet:
        print("\nИстория сетапа %s %s, %s — %s: сигналов %d, взято заявок %d, снято (тейк раньше входа) %d"
              % (sym, cfg["setup"]["tf_entry"], T.fmt_time(entry[0][0], tz), T.fmt_time(entry[-1][0], tz),
                 len(sigs), len(trades), out["cancelled"]))
        T.print_stats("  закрытые сделки", st)
        if out["split"]:
            T.print_stats("  обучающий период (первые %d%%)" % int(split * 100), out["split"]["train"])
            T.print_stats("  проверочный период", out["split"]["test"])
        if st.get("by_month"):
            print("  по месяцам: " + ", ".join("%s: %d сд. %+.1fR" % (k, v["trades"], v["r"])
                                               for k, v in st["by_month"].items()))
        for k, v in out["groups"].items():
            if v.get("trades"):
                print("    %-16s сделок %3d, винрейт %5.1f%%, матож. %+.3f R" % (k, v["trades"], v["winrate"], v["expectancy_r"]))
        for w in out["warnings"]:
            print("  ! " + w)
        print("  издержки в R учтены: спред %s, комиссия $%s/лот" % (spec["spread"], spec["commission_per_lot"]))
    return out, rs


def sequence(rs, n, sims, seed):
    rng = random.Random(seed)
    tot, dds, streaks, neg = [], [], [], 0
    for _ in range(sims):
        eq = peak = dd = 0.0
        st = mst = 0
        for _k in range(n):
            r = rs[rng.randrange(len(rs))]
            eq += r
            peak = max(peak, eq)
            dd = max(dd, peak - eq)
            st = st + 1 if r <= 0 else 0
            mst = max(mst, st)
        tot.append(eq)
        dds.append(dd)
        streaks.append(mst)
        neg += eq < 0
    tot.sort()
    dds.sort()
    streaks.sort()
    q = lambda arr, p: arr[min(len(arr) - 1, int(p * len(arr)))]  # noqa: E731
    return {"trades": n, "sims": sims, "p_negative": round(100.0 * neg / sims, 1),
            "total_r_p5": round(q(tot, 0.05), 1), "total_r_median": round(q(tot, 0.5), 1),
            "total_r_p95": round(q(tot, 0.95), 1), "max_dd_r_median": round(q(dds, 0.5), 1),
            "max_dd_r_p95": round(q(dds, 0.95), 1), "loss_streak_median": q(streaks, 0.5),
            "loss_streak_p95": q(streaks, 0.95)}


def print_seq(sq, risk_pct):
    print("\n%d вариантов следующих %d сделок (выборка из истории):" % (sq["sims"], sq["trades"]))
    print("  вероятность уйти в минус: %s%%" % sq["p_negative"])
    print("  итог: 5%% худших хуже %+.1f R, медиана %+.1f R, 5%% лучших лучше %+.1f R"
          % (sq["total_r_p5"], sq["total_r_median"], sq["total_r_p95"]))
    print("  макс. просадка: медиана %.1f R (≈%.0f%% счёта при риске %g%%), в 5%% случаев больше %.1f R"
          % (sq["max_dd_r_median"], sq["max_dd_r_median"] * risk_pct, risk_pct, sq["max_dd_r_p95"]))
    print("  серия убытков подряд: обычно до %d, в 5%% случаев %d и больше" % (sq["loss_streak_median"], sq["loss_streak_p95"]))


def main():
    ap = argparse.ArgumentParser(description="Машина времени сетапа №1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--hours", type=float, default=48, help="горизонт сценариев, ч (лимитка без отмены по времени)")
    r.add_argument("--sims", type=int, default=10000)
    r.add_argument("--seed", type=int, default=19)
    r.add_argument("--days", type=float, default=30, help="сколько дней истории брать")
    r.add_argument("--csv")
    r.add_argument("--tz-offset", type=float, default=0.0)
    h = sub.add_parser("history")
    h.add_argument("symbol")
    h.add_argument("--days", type=float, default=60)
    h.add_argument("--csv")
    h.add_argument("--tz-offset", type=float, default=0.0)
    h.add_argument("--split", type=float, default=0.7, help="доля обучающего периода")
    h.add_argument("--tf", choices=["M3", "M5"])
    h.add_argument("--strong", action="store_true")
    h.add_argument("--min-risk", type=float, help="минимальный стоп в цене (например 3 для золота)")
    h.add_argument("--fib-min", type=float)
    s = sub.add_parser("sequence")
    s.add_argument("--symbol", default="XAUUSD")
    s.add_argument("--trades", type=int, default=50)
    s.add_argument("--sims", type=int, default=10000)
    s.add_argument("--seed", type=int, default=19)
    a = ap.parse_args()
    cfg = T.load_config()
    tz = cfg["account"].get("timezone_hours", 5)
    risk_pct = float(cfg["account"]["risk_pct"])

    if a.cmd == "history":
        sym = T.norm_symbol(a.symbol)
        if a.tf:
            cfg["setup"]["tf_entry"] = a.tf
        if a.strong:
            cfg["setup"]["strength"] = "strong"
        if a.min_risk is not None:
            cfg["symbols"][sym]["min_risk"] = a.min_risk
        if a.fib_min is not None:
            cfg["setup"]["fib_min"] = a.fib_min
        out, rs = history_block(sym, cfg, a.days, a.csv, a.tz_offset, a.split, tz)
        if len(rs) >= 10:
            sq = sequence(rs, 50, 10000, 19)
            out["sequence"] = sq
            print_seq(sq, risk_pct)
        T.save_json("history_%s.json" % sym, out)
        print("\nСделки: %s" % out["file"])
        return

    if a.cmd == "sequence":
        sym = T.norm_symbol(a.symbol)
        fn = T.path("history_%s.csv" % sym)
        if not os.path.exists(fn):
            raise SystemExit("Нет %s — сначала timemachine.py history %s" % (fn, sym))
        with open(fn, encoding="utf-8") as f:
            rs = [float(x["r"]) for x in csv.DictReader(f) if x["r"]]
        if len(rs) < 10:
            raise SystemExit("Закрытых сделок меньше 10 — выборка слишком мала.")
        print_seq(sequence(rs, a.trades, a.sims, a.seed), risk_pct)
        return

    plan = T.load_json("plan.json")
    if not plan:
        raise SystemExit("Нет trader/plan.json — сначала trader-exit plan.")
    sym = T.norm_symbol(plan["symbol"])
    spec = cfg["symbols"][sym]
    cfg5 = T.load_config()
    cfg5["setup"]["tf_entry"] = "M5"
    t0 = time.time()
    fine, m5, ctx = T.load_set(sym, cfg5, a.days, a.csv, a.tz_offset)
    steps = int(a.hours * 12)
    pct, p0, fsteps = monte_carlo(plan, m5, spec, a.sims, steps, a.seed)
    print("%s %s: лимитка %s, стоп %s, тейк %s. Цена сейчас %s (свеча %s UTC+%s)"
          % (plan["order_type"], sym, plan["entry"], plan["stop"], plan["tp"], p0, T.fmt_time(m5[-1][0], tz), tz))
    if (plan["side"] == "buy" and p0 <= plan["entry"]) or (plan["side"] == "sell" and p0 >= plan["entry"]):
        print("! цена уже за уровнем лимитки — проверьте, не исполнилась ли заявка")
    print("\n%d сценариев на %g ч вперёд (свечи M5 из %g дней истории, seed %d):"
          % (a.sims, a.hours, a.days, a.seed))
    print("  тейк первым:                 %5.1f%%" % pct["tp"])
    print("  стоп первым:                 %5.1f%%" % pct["sl"])
    print("  снята (тейк раньше входа):   %5.1f%%" % pct["cancel"])
    print("  не исполнилась за горизонт:  %5.1f%%" % pct["pending"])
    print("  открыта к концу горизонта:   %5.1f%%" % pct["open"])
    done = pct["tp"] + pct["sl"]
    if done:
        wr = pct["tp"] / done
        print("  среди закрытых: тейк %.1f%%; безубыточный винрейт при 1:%g — %.1f%%"
              % (100 * wr, plan["rr"], 100.0 / (1 + plan["rr"])))
        ev = wr * plan["rr"] - (1 - wr)
        print("  матож. закрытой сделки по сценариям: %+.2f R (без комиссии)" % ev)
    cfg_h = T.load_config()
    out, rs = history_block(sym, cfg_h, a.days, a.csv, a.tz_offset, 0.7, tz, save=True)
    verdict = "мало данных"
    if done:
        be = 1.0 / (1 + plan["rr"])
        verdict = ("сценарии лучше безубыточного уровня" if wr > be + 0.03 else
                   "сценарии хуже безубыточного уровня" if wr < be - 0.03 else "около безубыточности, монетка")
    res = {"created": T.iso(time.time()), "plan": plan, "price_now": p0, "sims": a.sims, "seed": a.seed,
           "hours": a.hours, "scenarios_pct": pct, "history": out, "verdict": verdict,
           "seconds": round(time.time() - t0, 1)}
    T.save_json("timemachine.json", res)
    print("\nВердикт: %s. Сохранено в %s" % (verdict, T.path("timemachine.json")))
    print("Это модель на прошлых движениях, а не прогноз; новости и зоны она не видит.")


if __name__ == "__main__":
    main()
