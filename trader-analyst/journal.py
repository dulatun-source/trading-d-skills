#!/usr/bin/env python3
"""
journal.py — разбор ваших сделок: отчёт MT5 (HTML) или CSV → метрики в R и в $.

  python3 journal.py report.html                    # отчёт MT5: История → правый клик → Отчёт → HTML
  python3 journal.py ReportTester.html              # отчёт тестера стратегий MT5
  python3 journal.py trades.csv                     # CSV: колонка r, или profit (+ price, sl, volume, symbol)
  python3 journal.py trader/history_XAUUSD.csv      # сделки из trader-timemachine history
  python3 journal.py report.html --symbol XAUUSD --from 2026-06-01 --split 0.7

Метрики: сделки, винрейт, профит-фактор, матожидание в R, итог, макс. просадка, серия убытков,
по месяцам, обучающий/проверочный период. R = прибыль / (|цена входа − стоп| × объём × контракт).
"""
import argparse
import csv
import html
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdcore as T  # noqa: E402

KEYS = {
    "time": ["time", "время", "open time", "время открытия"],
    "symbol": ["symbol", "символ", "инструмент"],
    "type": ["type", "тип", "side", "direction"],
    "volume": ["volume", "объем", "объём", "lots", "лот"],
    "price": ["price", "цена", "entry", "open price"],
    "sl": ["s / l", "s/l", "sl", "stop", "стоп"],
    "profit": ["profit", "прибыль", "pnl"],
    "commission": ["commission", "комиссия"],
    "swap": ["swap", "своп"],
    "r": ["r"],
}


def read_bytes(fn):
    raw = open(fn, "rb").read()
    for enc in ("utf-16", "utf-8-sig", "cp1251"):
        if enc == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
            continue
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("utf-8", "replace")


def html_tables(txt):
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, flags=re.S | re.I):
        cells = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.S | re.I)
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).replace("\xa0", " ").strip() for c in cells]
        if cells:
            rows.append(cells)
    return rows


def map_header(hdr):
    low = [h.strip().lower() for h in hdr]
    m = {}
    for k, names in KEYS.items():
        for i, h in enumerate(low):
            if h in names and k not in m:
                m[k] = i
    return m


def num(s):
    s = (s or "").replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def from_rows(rows):
    """Ищет таблицу «Позиции» (MT5) или любую с колонкой прибыли; первая «Цена» — цена входа."""
    trades, m, ncols = [], None, 0
    for r in rows:
        low = [c.lower() for c in r]
        if ("profit" in low or "прибыль" in low or "r" in low) and ("symbol" in low or "символ" in low or "r" in low):
            m, ncols = map_header(r), len(r)
            continue
        if m is None:
            continue
        if len(r) < ncols - 1 or not any(r):
            if trades and len(r) <= 2:
                break   # конец таблицы
            continue
        rec = {k: (r[i] if i < len(r) else "") for k, i in m.items()}
        if "r" not in m and num(rec.get("profit")) is None:
            continue
        typ = (rec.get("type") or "").lower()
        if typ and not any(x in typ for x in ("buy", "sell", "покуп", "прода")):
            continue   # balance, credit и т. п.
        trades.append(rec)
    return trades


def main():
    ap = argparse.ArgumentParser(description="Разбор сделок")
    ap.add_argument("file")
    ap.add_argument("--symbol")
    ap.add_argument("--from", dest="date_from")
    ap.add_argument("--split", type=float, default=0.7)
    a = ap.parse_args()
    cfg = T.load_config()
    txt = read_bytes(a.file)
    if "<tr" in txt.lower():
        rows = html_tables(txt)
    else:
        delim = "\t" if txt.count("\t") > txt.count(",") else (";" if txt.count(";") > txt.count(",") else ",")
        rows = list(csv.reader(txt.splitlines(), delimiter=delim))
    trades = from_rows(rows)
    if not trades:
        raise SystemExit("Не нашёл сделок. Нужен отчёт MT5 (HTML) или CSV с колонкой profit или r.")
    rs, usd, times, no_sl = [], [], [], 0
    for t in trades:
        sym = t.get("symbol", "")
        if a.symbol and sym and not sym.upper().startswith(a.symbol.upper()[:3]):
            continue
        tm = (t.get("time") or "").replace(".", "-")[:16]
        if a.date_from and tm and tm < a.date_from:
            continue
        if t.get("r") not in (None, ""):
            r = num(t["r"])
            if r is None:
                continue
            rs.append(r)
            times.append(tm)
            continue
        p = (num(t.get("profit")) or 0) + (num(t.get("commission")) or 0) + (num(t.get("swap")) or 0)
        usd.append(p)
        price, sl, vol = num(t.get("price")), num(t.get("sl")), num(t.get("volume"))
        try:
            contract = cfg["symbols"][T.norm_symbol(sym)]["contract"] if sym else None
        except SystemExit:
            contract = None
        if price and sl and vol and contract and abs(price - sl) > 0:
            rs.append(p / (abs(price - sl) * vol * contract))
            times.append(tm)
        else:
            no_sl += 1
    print("Файл: %s, сделок найдено: %d" % (a.file, len(trades)))
    if usd:
        wins = [x for x in usd if x > 0]
        loss = [x for x in usd if x <= 0]
        print("В $: итог %+.2f, винрейт %.1f%%, PF %s, средняя прибыль %+.2f, средний убыток %+.2f"
              % (sum(usd), 100.0 * len(wins) / len(usd), round(sum(wins) / -sum(loss), 2) if sum(loss) else "∞",
                 sum(wins) / len(wins) if wins else 0, sum(loss) / len(loss) if loss else 0))
    if no_sl:
        print("! у %d сделок нет стопа или контракта — для них R не посчитать (только $)" % no_sl)
    if rs:
        st = T.stats(rs, times if all(times) else None)
        T.print_stats("В R", st)
        if st.get("by_month"):
            print("  по месяцам: " + ", ".join("%s: %d сд. %+.1fR" % (k, v["trades"], v["r"]) for k, v in st["by_month"].items()))
        if len(rs) >= 10:
            sp = T.split_stats(rs, times, a.split)
            T.print_stats("  обучающий период (первые %d%%)" % int(a.split * 100), sp["train"])
            T.print_stats("  проверочный период", sp["test"])
        for w in T.warnings_for(st):
            print("  ! " + w)
        be = 100.0 / (1 + float(cfg["setup"]["rr"]))
        print("  безубыточный винрейт при 1:%g — %.1f%%" % (cfg["setup"]["rr"], be))
        T.save_json("journal_stats.json", {"file": a.file, "stats": st})


if __name__ == "__main__":
    main()
