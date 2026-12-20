"""
tdcore.py — общее ядро скиллов Trading D для XAUUSD и BTCUSD.

Одинаковый файл лежит в каждой папке скилла, чтобы каждый скилл работал сам по себе.
Только стандартная библиотека Python 3.8+, ничего ставить не нужно.

Что здесь:
  * настройки (trader/config.json поверх значений по умолчанию);
  * свечи: CSV из MT5 / Dukascopy / платформы Trading D, онлайн OKX и Bybit, кэш, сборка старших ТФ из младших;
  * сетап №1 «Поглощение + лимитка» по документу сетапа (claude/setup1-dokument.md);
  * модель исполнения лимитки (цены bid, покупка по ask = bid + спред);
  * статистика: винрейт, PF, матожидание в R, просадка, серия убытков, по месяцам, обучающий/проверочный период.

Все свечи: список [t, o, h, l, c], t = время ОТКРЫТИЯ свечи, секунды UTC.
"""
import bisect
import copy
import csv
import datetime as dt
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

UTC = dt.timezone.utc
TF_MIN = {"M1": 1, "M3": 3, "M5": 5, "M15": 15, "M30": 30, "H1": 60, "H4": 240, "D1": 1440}
WORKDIR = os.environ.get("TRADER_DIR", "trader")
UA = "Mozilla/5.0 (compatible; trading-d-skills/1.0)"

# ---------------------------------------------------------------- настройки

DEFAULT_CONFIG = {
    "account": {
        "balance": 10000.0,          # баланс счёта, $
        "risk_pct": 1.0,             # риск на сделку, % (документ сетапа: 1%)
        "max_trades_day": 3,         # ДОПУЩЕНИЕ: максимум сделок в день
        "daily_loss_pct": 3.0,       # ДОПУЩЕНИЕ: дневной лимит убытка, %
        "one_at_a_time": True,       # одна позиция или заявка одновременно (документ, допущение)
        "trade_hours_utc": "00:00-24:00",  # торговые часы UTC (документ: круглосуточно)
        "news_block_min_before": 30, # ДОПУЩЕНИЕ: не входить за 30 мин до важной новости USD
        "news_block_min_after": 30,  # ... и 30 мин после
        "timezone_hours": 5          # часовой пояс для отчётов (Астана, UTC+5)
    },
    "setup": {
        "tf_entry": "M5",            # ТФ входа (M5 или M3)
        "tf_context": "M30",         # ТФ волны
        "wave_bars": 48,             # ДОПУЩЕНИЕ документа: волна = хай/лой 48 закрытых свечей M30
        "fib_min": 0.69,             # откат не меньше 0.69 (документ)
        "fib_max": 1.0,              # и не больше 1.0 (документ)
        "strength": "any",           # any = сильное и слабое поглощение, strong = только сильное
        "rr": 3.0,                   # тейк 1:3
        "stop_offset": 0.0,          # отступ стопа за экстремум, в цене (документ: 0)
        "zones_required": False      # True = сигнал засчитывается только у ручной зоны Doji Bank
    },
    "symbols": {
        "XAUUSD": {
            "contract": 100.0,       # унций в 1 лоте
            "digits": 2,
            "spread": 0.25,          # спред в цене (документ: 0.25)
            "commission_per_lot": 7.0,  # комиссия за круг на 1 лот, $ (документ: 7)
            "min_lot": 0.01, "lot_step": 0.01, "max_lot": 50.0,
            "min_risk": 0.0,         # минимальный стоп в цене (документ: опция $3, по умолчанию выключен)
            "stop_level": 0.0,       # stop level брокера в цене
            "max_spread": 0.0,       # фильтр спреда, 0 = выключен
            "weekend_closed": True,  # спот-золото не торгуется с пятницы 21:00 до воскресенья 22:00 UTC
            "price_offset": 0.0,     # сдвиг онлайн-цены к цене брокера (OKX перпетуал ≠ спот брокера)
            "sources": [["okx", "XAU-USDT-SWAP"], ["bybit", "XAUUSDT"]]
        },
        "BTCUSD": {
            "contract": 1.0,         # 1 лот = 1 BTC (ДОПУЩЕНИЕ, у брокеров бывает иначе)
            "digits": 2,
            "spread": 15.0,          # ДОПУЩЕНИЕ: спред $15, проверьте у своего брокера
            "commission_per_lot": 0.0,
            "min_lot": 0.01, "lot_step": 0.01, "max_lot": 10.0,
            "min_risk": 0.0,
            "stop_level": 0.0,
            "max_spread": 0.0,
            "weekend_closed": False,
            "price_offset": 0.0,
            "sources": [["okx", "BTC-USDT"], ["bybit", "BTCUSDT"], ["coinbase", "BTC-USD"]]
        }
    }
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def path(*parts):
    return os.path.join(WORKDIR, *parts)


def load_json(name, default=None):
    p = name if os.path.isabs(name) or os.sep in name else path(name)
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(name, obj):
    os.makedirs(WORKDIR, exist_ok=True)
    p = path(name)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    return p


def load_config():
    return _merge(DEFAULT_CONFIG, load_json("config.json", {}))


def write_default_config():
    if not os.path.exists(path("config.json")):
        save_json("config.json", DEFAULT_CONFIG)
        return True
    return False


def norm_symbol(s):
    s = (s or "").upper().replace("/", "").replace("-", "")
    s = s.rstrip("+.").replace(".", "")
    if s.startswith("XAU") or s in ("GOLD", "ЗОЛОТО"):
        return "XAUUSD"
    if s.startswith("BTC") or s.startswith("XBT") or s in ("BITCOIN", "БИТКОИН"):
        return "BTCUSD"
    raise SystemExit("Неизвестный инструмент %r. Поддерживаются XAUUSD и BTCUSD." % s)


def spec_of(cfg, symbol):
    return cfg["symbols"][norm_symbol(symbol)]


def rnd(x, digits=2):
    return None if x is None else round(x + 0.0, digits)


def fmt_time(t, tz_hours=0):
    d = dt.datetime.fromtimestamp(t, UTC) + dt.timedelta(hours=tz_hours)
    return d.strftime("%Y-%m-%d %H:%M")


def iso(t):
    return dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(s):
    return int(dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp())


def log(msg):
    print(msg, file=sys.stderr)

# ---------------------------------------------------------------- свечи из файлов

_TIME_FORMATS = [
    "%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%d.%m.%Y %H:%M:%S.%f", "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M", "%Y%m%d %H:%M:%S", "%Y%m%d %H%M%S", "%m/%d/%Y %H:%M", "%Y.%m.%d", "%Y-%m-%d",
]


def parse_time(s):
    s = s.strip().replace("Z", "")
    if "+" in s[10:]:
        s = s[:10] + s[10:].split("+")[0]
    if s.replace(".", "").isdigit() and len(s.split(".")[0]) >= 9:
        v = float(s)
        return int(v / 1000 if v > 1e11 else v)
    for f in _TIME_FORMATS:
        try:
            return int(dt.datetime.strptime(s, f).replace(tzinfo=UTC).timestamp())
        except ValueError:
            pass
    raise ValueError("не разобрать время: %r" % s)


def load_csv(fname, tz_offset_hours=0.0):
    """CSV свечей: экспорт MT5 (<DATE> <TIME> ...), Dukascopy (Gmt time,...), обычный time,open,high,low,close.
    tz_offset_hours — сдвиг времени файла от UTC (MT5 у многих брокеров UTC+2/+3): из времени вычитается."""
    with open(fname, encoding="utf-8-sig", errors="replace") as f:
        head = f.read(4096)
        f.seek(0)
        delim = "\t" if head.count("\t") > head.count(",") else (";" if head.count(";") > head.count(",") else ",")
        rows = list(csv.reader(f, delimiter=delim))
    if not rows:
        return []
    hdr = [h.strip().strip("<>").lower() for h in rows[0]]
    has_hdr = any(h in ("open", "close", "high", "low") for h in hdr)
    body = rows[1:] if has_hdr else rows
    if has_hdr:
        def idx(*names):
            for n in names:
                if n in hdr:
                    return hdr.index(n)
            return None
        i_d, i_t = idx("date", "day"), idx("time")
        i_dt = idx("gmt time", "local time", "datetime", "timestamp", "time (utc)", "date time", "open time")
        i_o, i_h, i_l, i_c = idx("open"), idx("high"), idx("low"), idx("close")
        if i_dt is None and i_d is None:
            i_dt = i_t if i_t is not None else 0
            i_t = None
    else:
        # без заголовка: date,time,o,h,l,c или datetime,o,h,l,c
        try:
            float(body[0][2])
            two = not _looks_number(body[0][1])
        except (IndexError, ValueError):
            two = True
        i_dt, i_d, i_t = (None, 0, 1) if two else (0, None, None)
        b = 2 if two else 1
        i_o, i_h, i_l, i_c = b, b + 1, b + 2, b + 3
    out = []
    shift = int(tz_offset_hours * 3600)
    for r in body:
        try:
            if i_dt is not None:
                ts = parse_time(r[i_dt])
            else:
                ts = parse_time(r[i_d].strip() + ((" " + r[i_t].strip()) if i_t is not None else ""))
            o, h, l, c = float(r[i_o]), float(r[i_h]), float(r[i_l]), float(r[i_c])
        except (ValueError, IndexError):
            continue
        out.append([ts - shift, o, h, l, c])
    out.sort(key=lambda b: b[0])
    return dedupe(out)


def _looks_number(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def dedupe(bars):
    out = []
    for b in bars:
        if out and out[-1][0] == b[0]:
            out[-1] = b
        else:
            out.append(b)
    return out


def detect_tf(bars):
    if len(bars) < 3:
        return None
    diffs = sorted(bars[i + 1][0] - bars[i][0] for i in range(min(len(bars) - 1, 500)))
    m = diffs[len(diffs) // 2] // 60
    for k, v in TF_MIN.items():
        if v == m:
            return k
    return None


def resample(bars, tf):
    """Собирает свечи ТФ tf из более мелких (границы по UTC, как в MT5 при сервере UTC)."""
    sec = TF_MIN[tf] * 60
    out = []
    for t, o, h, l, c in bars:
        k = t - t % sec
        if out and out[-1][0] == k:
            x = out[-1]
            if h > x[2]:
                x[2] = h
            if l < x[3]:
                x[3] = l
            x[4] = c
        else:
            out.append([k, o, h, l, c])
    return out


def drop_weekend(bars):
    """Убирает свечи выходных у спот-золота: пятница 21:00 UTC — воскресенье 22:00 UTC (ДОПУЩЕНИЕ, у брокеров ±1 ч)."""
    out = []
    for b in bars:
        d = dt.datetime.fromtimestamp(b[0], UTC)
        wd, hr = d.weekday(), d.hour
        if wd == 5 or (wd == 4 and hr >= 21) or (wd == 6 and hr < 22):
            continue
        out.append(b)
    return out

# ---------------------------------------------------------------- свечи онлайн

def http_json(url, timeout=30, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = e
            time.sleep(1.0 + i)
    raise RuntimeError("%s: %s" % (url.split("?")[0], last))


_OKX_BAR = {"M1": "1m", "M3": "3m", "M5": "5m", "M15": "15m", "M30": "30m", "H1": "1H", "H4": "4H", "D1": "1Dutc"}
_BYBIT_BAR = {"M1": "1", "M3": "3", "M5": "5", "M15": "15", "M30": "30", "H1": "60", "H4": "240", "D1": "D"}
_CB_GRAN = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "D1": 86400}


def fetch_okx(inst, tf, start, end):
    bars, after = [], int(end * 1000)
    while True:
        url = "https://www.okx.com/api/v5/market/history-candles?" + urllib.parse.urlencode(
            {"instId": inst, "bar": _OKX_BAR[tf], "limit": 100, "after": after})
        js = http_json(url)
        if js.get("code") != "0":
            raise RuntimeError("OKX: %s" % js.get("msg"))
        data = js.get("data") or []
        if not data:
            break
        for r in data:
            t = int(r[0]) // 1000
            if t >= start and (len(r) < 9 or r[8] == "1"):   # r[8] = 1 → свеча закрыта
                bars.append([t, float(r[1]), float(r[2]), float(r[3]), float(r[4])])
        oldest = int(data[-1][0])
        if oldest // 1000 <= start:
            break
        after = oldest
        time.sleep(0.12)
    bars.sort(key=lambda b: b[0])
    return dedupe(bars)


def fetch_bybit(sym, tf, start, end):
    bars, e = [], int(end * 1000)
    while True:
        url = "https://api.bybit.com/v5/market/kline?" + urllib.parse.urlencode(
            {"category": "linear", "symbol": sym, "interval": _BYBIT_BAR[tf], "limit": 1000, "end": e})
        js = http_json(url)
        if js.get("retCode") != 0:
            raise RuntimeError("Bybit: %s" % js.get("retMsg"))
        data = js["result"]["list"]
        if not data:
            break
        for r in data:
            t = int(r[0]) // 1000
            if t >= start:
                bars.append([t, float(r[1]), float(r[2]), float(r[3]), float(r[4])])
        oldest = int(data[-1][0])
        if oldest // 1000 <= start or len(data) < 2:
            break
        e = oldest - 1
        time.sleep(0.12)
    bars.sort(key=lambda b: b[0])
    # последняя свеча Bybit может быть незакрытой
    sec = TF_MIN[tf] * 60
    bars = [b for b in bars if b[0] + sec <= time.time()]
    return dedupe(bars)


def fetch_coinbase(prod, tf, start, end):
    if tf not in _CB_GRAN:
        raise RuntimeError("Coinbase: нет ТФ %s" % tf)
    g = _CB_GRAN[tf]
    bars, e = [], int(end)
    while e > start:
        s = max(start, e - g * 300)
        url = "https://api.exchange.coinbase.com/products/%s/candles?%s" % (prod, urllib.parse.urlencode(
            {"granularity": g, "start": iso(s), "end": iso(e)}))
        data = http_json(url)
        if not data:
            break
        for t, lo, hi, op, cl, _v in data:
            bars.append([int(t), float(op), float(hi), float(lo), float(cl)])
        e = s
        time.sleep(0.2)
    bars.sort(key=lambda b: b[0])
    bars = [b for b in bars if b[0] + g <= time.time()]
    return dedupe(bars)


_FETCHERS = {"okx": fetch_okx, "bybit": fetch_bybit, "coinbase": fetch_coinbase}


def _cache_file(symbol, tf):
    return path("data", "%s_%s.csv" % (symbol, tf))


def _read_cache(symbol, tf):
    p = _cache_file(symbol, tf)
    if not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for r in csv.reader(f):
            try:
                out.append([int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])])
            except (ValueError, IndexError):
                pass
    return out


def _write_cache(symbol, tf, bars):
    os.makedirs(path("data"), exist_ok=True)
    with open(_cache_file(symbol, tf), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        for b in bars:
            w.writerow(b)


def fetch_online(symbol, tf, days, cfg):
    """Онлайн-свечи с кэшем в trader/data. Источники по порядку из config: OKX, Bybit, Coinbase."""
    symbol = norm_symbol(symbol)
    spec = cfg["symbols"][symbol]
    sec = TF_MIN[tf] * 60
    now = int(time.time())
    start = now - int(days * 86400)
    cache = [b for b in _read_cache(symbol, tf) if b[0] >= start - sec]
    if cache and cache[0][0] <= start + sec * 2:
        fetch_from = cache[-1][0] + sec
    else:
        cache, fetch_from = [], start
    errors = []
    new = None
    if fetch_from + sec <= now:
        for src, inst in spec.get("sources", []):
            try:
                new = _FETCHERS[src](inst, tf, fetch_from, now)
                log("данные %s %s: %s %s, %d свечей" % (symbol, tf, src, inst, len(new)))
                break
            except Exception as e:   # noqa: BLE001 — пробуем следующий источник
                errors.append("%s: %s" % (src, e))
        if new is None:
            if cache:
                log("онлайн-источники недоступны (%s), беру кэш" % "; ".join(errors))
                new = []
            else:
                raise SystemExit(
                    "Не удалось скачать свечи %s (%s).\nВыгрузите свечи из MT5 в CSV и передайте --csv ФАЙЛ."
                    % (symbol, "; ".join(errors)))
    bars = dedupe(sorted(cache + (new or []), key=lambda b: b[0]))
    _write_cache(symbol, tf, bars)
    return bars


def get_bars(symbol, tf, days, cfg, csv_path=None, tz_offset=0.0):
    """Свечи инструмента на ТФ tf за days дней. Из CSV (собираются из мелкого ТФ) или онлайн."""
    symbol = norm_symbol(symbol)
    spec = cfg["symbols"][symbol]
    if csv_path:
        raw = load_csv(csv_path, tz_offset)
        if not raw:
            raise SystemExit("В файле %s нет свечей" % csv_path)
        src_tf = detect_tf(raw) or "M1"
        if TF_MIN[src_tf] > TF_MIN[tf]:
            raise SystemExit("В файле свечи %s, а нужен %s. Выгрузите из MT5 ТФ мельче." % (src_tf, tf))
        bars = raw if src_tf == tf else resample(raw, tf)
        if days:
            cut = bars[-1][0] - int(days * 86400)
            bars = [b for b in bars if b[0] >= cut]
        off = 0.0
    else:
        bars = fetch_online(symbol, tf, days, cfg)
        off = float(spec.get("price_offset", 0.0))
    if off:
        bars = [[t, o + off, h + off, l + off, c + off] for t, o, h, l, c in bars]
    if spec.get("weekend_closed"):
        bars = drop_weekend(bars)
    return bars


def load_set(symbol, cfg, days, csv_path=None, tz_offset=0.0, fine_tf=None):
    """Один источник → три ряда: fine (для исполнения), entry (M5/M3), ctx (M30).
    Из CSV берётся самый мелкий ТФ файла (M1 лучше всего). Онлайн по умолчанию fine = ТФ входа,
    fine_tf="M1" — минутки (точнее, но качается дольше)."""
    st = cfg["setup"]
    te, tc = st["tf_entry"], st["tf_context"]
    if csv_path:
        raw = load_csv(csv_path, tz_offset)
        if not raw:
            raise SystemExit("В файле %s нет свечей" % csv_path)
        src_tf = detect_tf(raw) or "M1"
        if TF_MIN[src_tf] > TF_MIN[te]:
            raise SystemExit("В файле свечи %s, а для входа нужен %s или мельче." % (src_tf, te))
        if days:
            cut = raw[-1][0] - int(days * 86400)
            raw = [b for b in raw if b[0] >= cut]
        if cfg["symbols"][norm_symbol(symbol)].get("weekend_closed"):
            raw = drop_weekend(raw)
        fine = raw
    else:
        ft = fine_tf or te
        fine = get_bars(symbol, ft, days, cfg)
    fsec = TF_MIN[detect_tf(fine) or "M1"] * 60
    last_close = fine[-1][0] + fsec
    entry = fine if detect_tf(fine) == te else resample(fine, te)
    esec = TF_MIN[te] * 60
    entry = [b for b in entry if b[0] + esec <= last_close]   # только закрытые свечи входа
    ctx = resample(entry, tc)
    # последняя свеча контекста может быть незакрытой — Context сам берёт только закрытые к моменту сигнала
    return fine, entry, ctx


def add_data_args(ap):
    ap.add_argument("--csv", help="CSV свечей из MT5/Dukascopy (M1 лучше всего); без него — онлайн OKX/Bybit")
    ap.add_argument("--tz-offset", type=float, default=0.0,
                    help="часовой пояс времени в CSV относительно UTC (сервер MT5 часто +2 или +3)")
    ap.add_argument("--days", type=float, default=None, help="сколько дней истории брать")

# ---------------------------------------------------------------- сетап №1

FIB_LEVELS = [(0.5, "50"), (0.69, "69"), (0.79, "N3.1"), (0.89, "N3.2")]


def engulf_kind(prev, cur):
    """Возвращает (направление, сила) или (None, причина). Сила: strong = тело И тени, weak = одно из двух."""
    po, ph, pl, pc = prev[1], prev[2], prev[3], prev[4]
    co, ch, cl, cc = cur[1], cur[2], cur[3], cur[4]
    if cc > co and pc < po:
        side = "buy"
    elif cc < co and pc > po:
        side = "sell"
    else:
        return None, "свечи не противоположного цвета"
    body = max(co, cc) >= max(po, pc) and min(co, cc) <= min(po, pc)
    shadows = ch >= ph and cl <= pl
    if body and shadows:
        return side, "strong"
    if body or shadows:
        return side, "weak"
    return None, "нет перекрытия ни телом, ни тенями"


def fib_label(r):
    lab = "<50"
    for lv, name in FIB_LEVELS:
        if r >= lv - 1e-9:
            lab = name
    return lab


class Context:
    """Свечи контекста (M30) с быстрым поиском последних N закрытых к моменту T."""

    def __init__(self, bars, tf):
        self.bars = bars
        self.sec = TF_MIN[tf] * 60
        self.closes = [b[0] + self.sec for b in bars]

    def wave(self, t_close, n):
        j = bisect.bisect_right(self.closes, t_close)   # свечи, закрытые не позже t_close
        if j < n:
            return None
        seg = self.bars[j - n:j]
        hi_i = max(range(n), key=lambda k: (seg[k][2], -k))
        lo_i = min(range(n), key=lambda k: (seg[k][3], k))
        return {"high": seg[hi_i][2], "low": seg[lo_i][3], "hi_i": hi_i, "lo_i": lo_i,
                "hi_t": seg[hi_i][0], "lo_t": seg[lo_i][0]}


def check_bar(bars, i, ctx, cfg, spec, zones=None):
    """Проверяет свечу i (поглощающую) по правилам сетапа №1.
    Возвращает (сигнал или None, список причин пропуска/входа)."""
    st = cfg["setup"]
    sec = TF_MIN[st["tf_entry"]] * 60
    if i < 1:
        return None, ["мало свечей"]
    prev, cur = bars[i - 1], bars[i]
    if cur[0] - prev[0] != sec:
        return None, ["разрыв в данных между свечами"]
    side, strength = engulf_kind(prev, cur)
    if side is None:
        return None, [strength]
    if st["strength"] == "strong" and strength != "strong":
        return None, ["поглощение слабое, а в настройках только сильное"]
    t_close = cur[0] + sec
    w = ctx.wave(t_close, int(st["wave_bars"]))
    if w is None:
        return None, ["мало свечей %s для волны" % st["tf_context"]]
    rng = w["high"] - w["low"]
    if rng <= 0:
        return None, ["нулевая волна"]
    if side == "buy":
        if not w["lo_i"] < w["hi_i"]:
            return None, ["покупка, но волна вниз (максимум раньше минимума)"]
        retr = (w["high"] - cur[3]) / rng
    else:
        if not w["hi_i"] < w["lo_i"]:
            return None, ["продажа, но волна вверх (минимум раньше максимума)"]
        retr = (cur[2] - w["low"]) / rng
    if not (st["fib_min"] - 1e-9 <= retr <= st["fib_max"] + 1e-9):
        return None, ["откат Фибо %.3f вне диапазона %.2f–%.2f" % (retr, st["fib_min"], st["fib_max"])]
    entry = prev[1]
    off = float(st.get("stop_offset", 0.0))
    stop = cur[3] - off if side == "buy" else cur[2] + off
    risk = (entry - stop) if side == "buy" else (stop - entry)
    if risk <= 0:
        return None, ["нулевой или отрицательный риск"]
    if risk < float(spec.get("min_risk", 0.0)):
        return None, ["стоп %.2f меньше минимального %.2f" % (risk, spec["min_risk"])]
    if float(spec.get("stop_level", 0.0)) and risk < float(spec["stop_level"]):
        return None, ["стоп ближе stop level брокера"]
    if (side == "buy" and entry >= cur[4]) or (side == "sell" and entry <= cur[4]):
        return None, ["лимитка оказалась бы по рынку (вход за ценой закрытия)"]
    rr = float(st["rr"])
    tp = entry + rr * risk if side == "buy" else entry - rr * risk
    d = int(spec.get("digits", 2))
    sig = {
        "time": iso(t_close), "t": t_close, "bar_open": iso(cur[0]), "side": side, "strength": strength,
        "entry": round(entry, d), "stop": round(stop, d), "tp": round(tp, d), "risk": round(risk, d),
        "rr": rr, "retr": round(retr, 3), "fib": fib_label(retr),
        "wave_high": w["high"], "wave_low": w["low"], "wave_high_time": iso(w["hi_t"]),
        "wave_low_time": iso(w["lo_t"]), "engulfed": prev[:], "engulfing": cur[:],
    }
    z = match_zone(sig, cur, zones)
    sig["zone"] = z
    if st.get("zones_required") and not z:
        return None, ["нет ручной зоны Doji Bank у поглощения (zones_required = true)"]
    why = ["поглощение %s (%s)" % ("бычье" if side == "buy" else "медвежье",
                                   "тело и тени" if strength == "strong" else "только тело или тени"),
           "волна %s→%s, откат %.3f (уровень %s)" % (rnd(w["low"]), rnd(w["high"]), retr, sig["fib"]),
           "лимитка %s, стоп %s, тейк %s (риск %s)" % (sig["entry"], sig["stop"], sig["tp"], sig["risk"])]
    if z:
        why.append("зона: %s %s–%s" % (z.get("kind"), z.get("low"), z.get("high")))
    return sig, why


ZONE_RANK = {"3x big power": 1, "2x big power": 2, "1x big power": 3, "big power": 3, "doji bank": 4,
             "3x strong zone": 5, "2x strong zone": 6, "1x strong zone": 7, "strong zone": 7}


def match_zone(sig, cur, zones):
    """Ручные зоны (trader/zones.json): поглощающая свеча должна касаться зоны. Берётся самая сильная."""
    best = None
    for z in zones or []:   # зоны уже отобраны по инструменту в load_zones
        if z.get("side") and z["side"] != sig["side"]:
            continue
        lo, hi = float(z["low"]), float(z["high"])
        if cur[3] <= hi and cur[2] >= lo:
            r = ZONE_RANK.get(str(z.get("kind", "")).lower(), 9)
            if best is None or r < best[0]:
                best = (r, z)
    return best[1] if best else None


def load_zones(symbol):
    zs = load_json("zones.json", []) or []
    now = time.time()
    out = []
    for z in zs:
        if norm_symbol(z.get("symbol", "")) != norm_symbol(symbol):
            continue
        if z.get("expires") and parse_iso(z["expires"]) < now:
            continue
        out.append(z)
    return out


def find_signals(bars, ctx_bars, cfg, spec, zones=None, since=None):
    ctx = Context(ctx_bars, cfg["setup"]["tf_context"])
    out = []
    sec = TF_MIN[cfg["setup"]["tf_entry"]] * 60
    for i in range(1, len(bars)):
        if since and bars[i][0] + sec < since:
            continue
        s, _ = check_bar(bars, i, ctx, cfg, spec, zones)
        if s:
            s["i"] = i
            out.append(s)
    return out

# ---------------------------------------------------------------- исполнение

def simulate(sig, bars, start_idx, spec, max_bars=None):
    """Лимитка по сигналу на свечах bars начиная с start_idx (свечи ПОСЛЕ закрытия поглощающей).
    Цены bid; покупка по ask = bid + спред. Правила документа:
      * до исполнения: цена дошла до тейка → отмена;
      * ДОПУЩЕНИЕ: если на одной свече задеты и вход, и тейк — считаем отмену;
      * на свече входа проверяется только стоп;
      * стоп и тейк на одной свече → стоп."""
    sp = float(spec.get("spread", 0.0))
    side, e, s, tp = sig["side"], sig["entry"], sig["stop"], sig["tp"]
    filled = None
    n = len(bars)
    end = n if max_bars is None else min(n, start_idx + max_bars)
    for k in range(start_idx, end):
        t, o, h, l, c = bars[k]
        if filled is None:
            if side == "buy":
                tp_hit, fill = h >= tp, l + sp <= e
            else:
                tp_hit, fill = l + sp <= tp, h >= e
            if tp_hit:
                return {"status": "cancel", "time": t, "k": k}
            if fill:
                filled = t
                stop_hit = (l <= s) if side == "buy" else (h + sp >= s)
                if stop_hit:
                    return {"status": "sl", "fill": t, "time": t, "k": k}
            continue
        if side == "buy":
            sl_hit, tp_hit = l <= s, h >= tp
        else:
            sl_hit, tp_hit = h + sp >= s, l + sp <= tp
        if sl_hit:
            return {"status": "sl", "fill": filled, "time": t, "k": k}
        if tp_hit:
            return {"status": "tp", "fill": filled, "time": t, "k": k}
    return {"status": "open" if filled is not None else "pending", "fill": filled, "time": None, "k": end}


def r_result(status, sig, spec):
    comm = float(spec.get("commission_per_lot", 0.0))
    comm_r = comm / (sig["risk"] * float(spec["contract"])) if comm else 0.0
    if status == "tp":
        return sig["rr"] - comm_r
    if status == "sl":
        return -1.0 - comm_r
    return None


def backtest(entry_bars, ctx_bars, fine_bars, cfg, spec, zones=None):
    """Все срабатывания сетапа по истории, по одной заявке/позиции за раз (если one_at_a_time)."""
    sigs = find_signals(entry_bars, ctx_bars, cfg, spec, zones)
    ftimes = [b[0] for b in fine_bars]
    one = cfg["account"].get("one_at_a_time", True)
    busy_until = -1
    trades = []
    for sg in sigs:
        if one and sg["t"] < busy_until:
            continue
        k0 = bisect.bisect_left(ftimes, sg["t"])
        res = simulate(sg, fine_bars, k0, spec)
        r = r_result(res["status"], sg, spec)
        trades.append({"time": sg["time"], "side": sg["side"], "strength": sg["strength"], "fib": sg["fib"],
                       "entry": sg["entry"], "stop": sg["stop"], "tp": sg["tp"], "risk": sg["risk"],
                       "status": res["status"], "fill": iso(res["fill"]) if res.get("fill") else None,
                       "exit": iso(res["time"]) if res.get("time") else None, "r": r,
                       "zone": (sg["zone"] or {}).get("kind") if sg.get("zone") else None})
        if res["status"] in ("open", "pending"):
            break
        busy_until = res["time"] + 1
    return sigs, trades

# ---------------------------------------------------------------- статистика

def stats(rs, times=None):
    """rs — результаты сделок в R по порядку; times — ISO-время для разбивки по месяцам."""
    n = len(rs)
    if not n:
        return {"trades": 0}
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gp, gl = sum(wins), -sum(losses)
    eq = peak = dd = 0.0
    streak = mstreak = 0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
        streak = streak + 1 if r <= 0 else 0
        mstreak = max(mstreak, streak)
    out = {"trades": n, "wins": len(wins), "winrate": round(100.0 * len(wins) / n, 1),
           "profit_factor": round(gp / gl, 2) if gl > 0 else None,
           "expectancy_r": round(sum(rs) / n, 3), "total_r": round(sum(rs), 2),
           "max_dd_r": round(dd, 2), "max_loss_streak": mstreak}
    if times:
        m = {}
        for r, t in zip(rs, times):
            k = t[:7]
            m.setdefault(k, [0, 0.0])
            m[k][0] += 1
            m[k][1] += r
        out["by_month"] = {k: {"trades": v[0], "r": round(v[1], 2)} for k, v in sorted(m.items())}
    return out


def split_stats(rs, times, frac=0.7):
    cut = int(len(rs) * frac)
    return {"train": stats(rs[:cut], times[:cut] if times else None),
            "test": stats(rs[cut:], times[cut:] if times else None), "split": frac}


def warnings_for(st):
    w = []
    n = st.get("trades", 0)
    if n < 30:
        w.append("сделок меньше 30: статистика почти ничего не говорит")
    elif n < 100:
        w.append("сделок меньше 100: выводы предварительные")
    return w


def print_stats(title, st, out=sys.stdout):
    print("%s: сделок %d" % (title, st.get("trades", 0)), file=out)
    if st.get("trades"):
        pf = st["profit_factor"]
        print("  винрейт %.1f%% | PF %s | матож. %.3f R | итог %.2f R | макс. просадка %.2f R | серия убытков %d"
              % (st["winrate"], "∞" if pf is None else pf, st["expectancy_r"], st["total_r"],
                 st["max_dd_r"], st["max_loss_streak"]), file=out)
