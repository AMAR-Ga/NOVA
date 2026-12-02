"""Données de marché du monde entier : Binance (crypto) et Yahoo Finance (actions, ETF, indices de toutes les bourses),
avec les horaires de chaque bourse et la conversion des devises en euros. Marché synthétique pour la démo hors-ligne."""
import datetime as dt
import json
import math
import random
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import net

# ------------------------------------------------------------------ univers par défaut
# Le bot n'est PAS limité à cette liste : il peut chercher et trader n'importe quel actif (outil `chercher`).
DEFAULT_STOCKS = [
    # États-Unis : indices, secteurs, matières premières, obligations, grandes valeurs
    "SPY", "QQQ", "IWM", "DIA", "XLE", "XLF", "XLV", "XLK", "XLI", "XLU", "GLD", "SLV", "TLT", "USO",
    "AAPL", "NVDA", "MSFT", "AMZN", "META", "GOOGL", "TSLA", "AMD", "PLTR", "JPM", "XOM", "LLY", "WMT", "COIN", "MSTR",
    # Europe : ETF (format européen) et grandes valeurs
    "CW8.PA", "ESE.PA", "CAC.PA", "EXS1.DE",
    "MC.PA", "AIR.PA", "TTE.PA", "BNP.PA", "OR.PA", "SAN.PA", "ASML.AS", "SAP.DE", "SIE.DE", "RHM.DE", "NESN.SW", "AZN.L",
    # Asie
    "7203.T", "9988.HK",
]
ETF_FAMILY = {
    "SPY": "indices", "QQQ": "indices", "IWM": "indices", "DIA": "indices",
    "CW8.PA": "indices", "ESE.PA": "indices", "CAC.PA": "indices", "EXS1.DE": "indices",
    "XLE": "secteurs", "XLF": "secteurs", "XLV": "secteurs", "XLK": "secteurs", "XLI": "secteurs", "XLU": "secteurs",
    "GLD": "matières premières et obligations", "SLV": "matières premières et obligations",
    "TLT": "matières premières et obligations", "USO": "matières premières et obligations",
}
MEMECOINS = {"DOGE", "SHIB", "PEPE", "WIF", "BONK", "FLOKI", "TRUMP", "PENGU", "BOME", "MEME", "NEIRO", "TURBO",
             "POPCAT", "MEW", "BRETT", "FARTCOIN", "PNUT", "ACT", "1000SATS", "PEOPLE", "DOGS", "MOG", "SPX", "BABYDOGE"}
STABLES = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "EUR", "BUSD", "USDE", "PYUSD", "XUSD", "AEUR",
           "EURI", "USD1", "RLUSD", "USDS", "BFUSD", "UST", "USTC", "GBP", "TRY", "BRL"}
BIG_CRYPTO_COUNT = 8

# ------------------------------------------------------------------ bourses et horaires
def _last_sunday(y, m):
    d = dt.date(y, m + 1, 1) - dt.timedelta(days=1) if m < 12 else dt.date(y, 12, 31)
    return d - dt.timedelta(days=(d.weekday() + 1) % 7)


def _eu_dst(now):
    y = now.year
    start = dt.datetime.combine(_last_sunday(y, 3), dt.time(1), tzinfo=dt.timezone.utc)
    end = dt.datetime.combine(_last_sunday(y, 10), dt.time(1), tzinfo=dt.timezone.utc)
    return start <= now < end


def _us_dst(now):
    y = now.year
    march = dt.datetime(y, 3, 8, 7, tzinfo=dt.timezone.utc)
    start = march + dt.timedelta(days=(6 - march.weekday()) % 7)
    nov = dt.datetime(y, 11, 1, 6, tzinfo=dt.timezone.utc)
    end = nov + dt.timedelta(days=(6 - nov.weekday()) % 7)
    return start <= now < end


EXCHANGES = {  # décalage UTC (fonction), ouverture, fermeture, pause déjeuner éventuelle (heures locales)
    "US": {"name": "New York", "off": lambda n: -4 if _us_dst(n) else -5, "open": (9, 30), "close": (16, 0)},
    "EU": {"name": "Europe continentale (Paris, Francfort, Amsterdam, Milan, Madrid, Zurich)",
           "off": lambda n: 2 if _eu_dst(n) else 1, "open": (9, 0), "close": (17, 30)},
    "LSE": {"name": "Londres", "off": lambda n: 1 if _eu_dst(n) else 0, "open": (8, 0), "close": (16, 30)},
    "TSE": {"name": "Tokyo", "off": lambda n: 9, "open": (9, 0), "close": (15, 30), "lunch": ((11, 30), (12, 30))},
    "HKEX": {"name": "Hong Kong", "off": lambda n: 8, "open": (9, 30), "close": (16, 0), "lunch": ((12, 0), (13, 0))},
}
SUFFIX_EXCHANGE = {"PA": "EU", "AS": "EU", "DE": "EU", "MI": "EU", "MC": "EU", "BR": "EU", "SW": "EU", "LS": "EU",
                   "CO": "EU", "ST": "EU", "HE": "EU", "OL": "EU", "VI": "EU", "L": "LSE", "T": "TSE", "HK": "HKEX"}


def exchange_of(sym):
    if "." in sym:
        return SUFFIX_EXCHANGE.get(sym.rsplit(".", 1)[1].upper(), "EU")
    return "US"


def exchange_open(code, now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    e = EXCHANGES[code]
    loc = now + dt.timedelta(hours=e["off"](now))
    if loc.weekday() >= 5:
        return False
    m = loc.hour * 60 + loc.minute
    o, c = e["open"][0] * 60 + e["open"][1], e["close"][0] * 60 + e["close"][1]
    if not (o <= m < c):
        return False
    if "lunch" in e:
        l0, l1 = e["lunch"]
        if l0[0] * 60 + l0[1] <= m < l1[0] * 60 + l1[1]:
            return False
    return True


def exchanges_status(now=None):
    """Statut de chaque bourse, avec ses horaires convertis à l'heure de Paris."""
    now = now or dt.datetime.now(dt.timezone.utc)
    paris = 2 if _eu_dst(now) else 1
    out = {}
    for code, e in EXCHANGES.items():
        shift = paris - e["off"](now)
        def hm(h, m):
            t = (h * 60 + m + shift * 60) % (24 * 60)
            return f"{t // 60:02d}h{t % 60:02d}"
        out[code] = {"name": e["name"], "open": exchange_open(code, now),
                     "hours": f"{hm(*e['open'])}–{hm(*e['close'])} (heure de Paris, en semaine)"}
    return out


def us_market_open(now=None):
    return exchange_open("US", now)


def stock_family(sym):
    if sym in ETF_FAMILY:
        return ETF_FAMILY[sym]
    ex = exchange_of(sym)
    return {"US": "actions US", "EU": "actions Europe", "LSE": "actions Europe"}.get(ex, "actions Asie")


def families(snap):
    """Classe chaque actif du radar dans une famille, pour une vue d'ensemble neutre."""
    cryptos = sorted((s for s, a in snap["assets"].items() if a["type"] == "crypto" and s not in MEMECOINS),
                     key=lambda s: -snap["assets"][s].get("volume_m", 0))
    big = set(cryptos[:BIG_CRYPTO_COUNT])
    out = {}
    for s, a in snap["assets"].items():
        if a["type"] == "crypto":
            out[s] = "memecoins" if s in MEMECOINS else "grosses cryptos" if s in big else "autres cryptos"
        else:
            out[s] = stock_family(s)
    return out


def metrics_from_closes(closes, ts=None):
    """Variations à partir de bougies horaires. Avec les horodatages, la variation « 24 h » porte sur 24 heures réelles."""
    pairs = [(t, c) for t, c in zip(ts or [None] * len(closes), closes) if c]
    if len(pairs) < 3:
        return None
    closes = [c for _, c in pairs]
    last = closes[-1]

    def ref_at(seconds, n_bars):
        if ts:
            target = pairs[-1][0] - seconds
            ref = closes[0]
            for t, c in pairs:
                if t <= target:
                    ref = c
            return ref
        return closes[-1 - n_bars] if len(closes) > n_bars else closes[0]

    def pct(ref):
        return (last / ref - 1) * 100 if ref else 0.0

    rets = [closes[i] / closes[i - 1] - 1 for i in range(max(1, len(closes) - 24), len(closes)) if closes[i - 1]]
    vol = statistics.pstdev(rets) * 100 if len(rets) > 2 else 0.0
    return {"ch1h": pct(ref_at(3600, 1)), "ch24h": pct(ref_at(86400, 24)), "ch7d": (last / closes[0] - 1) * 100,
            "vol": vol, "spark": [round(c, 8) for c in closes[-48::4]]}


class Market:
    def __init__(self):
        self.kline_cache = {}
        self.offline = None
        self.fx = {}            # devise -> (horodatage, combien de cette devise pour 1 €)
        self.tickers = (0, {})  # cache des tickers Binance (pour chercher)
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=8)

    # ---------------------------------------------------------------- devises
    def eur_rate(self, cur, eurusd):
        """Combien d'unités de `cur` vaut 1 €."""
        cur = (cur or "USD").upper()
        if cur == "EUR":
            return 1.0
        if cur == "USD":
            return eurusd
        if cur in ("GBP", "GBX"):
            base = self.eur_rate("GBP_", eurusd)
            return base * (100 if cur == "GBX" else 1)
        key = cur.rstrip("_")
        c = self.fx.get(key)
        if c and time.time() - c[0] < 600:
            return c[1]
        try:
            r = net.request("GET", f"https://query1.finance.yahoo.com/v8/finance/chart/EUR{key}=X", params={"range": "1d", "interval": "1h"})
            rate = float(r["chart"]["result"][0]["meta"]["regularMarketPrice"])
            self.fx[key] = (time.time(), rate)
            return rate
        except Exception:
            return c[1] if c else eurusd

    def to_eur(self, price, currency, eurusd):
        cur = (currency or "USD")
        if cur == "GBp":  # Londres cote souvent en pence
            return price / self.eur_rate("GBX", eurusd)
        return price / self.eur_rate(cur, eurusd)

    # ---------------------------------------------------------------- public
    def snapshot(self, rules, extra=None, offline=False, allowed=None):
        """extra : {symbole: 'crypto'|'stock'|'auto'} pour les actifs détenus ou surveillés.
        allowed : {"crypto": set|None, "stock": set|None, "stock_us_only": bool} — ce que le broker sait trader."""
        extra = extra or {}
        allowed = allowed or {}
        held = {s for s, t in extra.items() if t in ("crypto", "stock")}
        if offline:
            return self._offline_snapshot(rules, extra)
        ex = exchanges_status()
        snap = {"ts": time.time(), "assets": {}, "errors": [], "exchanges": ex, "stocks_open": ex["US"]["open"], "offline": False}
        try:
            eur = net.request("GET", "https://api.binance.com/api/v3/ticker/price", params={"symbol": "EURUSDT"})
            snap["eurusd"] = float(eur["price"])
        except Exception as e:
            snap["eurusd"] = 1.08
            snap["errors"].append(f"Taux EUR/USD indisponible, 1.08 utilisé ({e})")
        usd = snap["eurusd"]
        unresolved = [s for s, t in extra.items() if t == "auto"]
        if rules.get("allow_crypto", True):
            self._crypto(snap, rules, [s for s, t in extra.items() if t in ("crypto", "auto")], usd,
                         quiet=set(unresolved), allowed=allowed.get("crypto"), held=held)
        if rules.get("allow_stocks", True):
            autos = [s for s in unresolved if s not in snap["assets"]]
            syms = list(dict.fromkeys(DEFAULT_STOCKS + [s for s, t in extra.items() if t == "stock"] + autos))
            ok_stocks = allowed.get("stock")
            if ok_stocks is not None:
                syms = [s for s in syms if s in ok_stocks or s in held]
            if allowed.get("stock_us_only"):
                syms = [s for s in syms if exchange_of(s) == "US" or s in held]
            list(self.pool.map(lambda s_: self._stock(snap, s_, usd, quiet=s_ in autos), syms))
        return snap

    # ---------------------------------------------------------------- crypto
    def _binance_tickers(self):
        if time.time() - self.tickers[0] < 60:
            return self.tickers[1]
        tickers = net.request("GET", "https://api.binance.com/api/v3/ticker/24hr", timeout=30)
        rows = {}
        for t in tickers:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT"):
                continue
            base = sym[:-4]
            if base in STABLES or base.endswith(("UP", "DOWN", "BULL", "BEAR")) or float(t.get("lastPrice", 0)) <= 0:
                continue
            rows[base] = t
        self.tickers = (time.time(), rows)
        return rows

    def _crypto(self, snap, rules, extra_syms, usd, quiet=(), allowed=None, held=()):
        try:
            rows = dict(self._binance_tickers())
        except Exception as e:
            snap["errors"].append(f"Binance indisponible : {e}")
            return
        if allowed is not None:
            for s in extra_syms:
                if s not in allowed and s not in held and s in rows and s not in quiet:
                    snap["errors"].append(f"{s} n'est pas proposé par ton broker")
            extra_syms = [s for s in extra_syms if s in allowed or s in held]
            rows = {b: t for b, t in rows.items() if b in allowed or b in held}
        top = sorted(rows, key=lambda b: float(rows[b]["quoteVolume"]), reverse=True)[: int(rules.get("universe_size", 30))]
        memes = sorted((b for b in rows if b in MEMECOINS), key=lambda b: float(rows[b]["quoteVolume"]), reverse=True)[:12]
        wanted = list(dict.fromkeys(top + memes + [s for s in extra_syms if s in rows]))

        def build(base):
            t = rows[base]
            kl = self._klines(base + "USDT")
            m = metrics_from_closes(kl[0], kl[1]) if kl else None
            price_usd = float(t["lastPrice"])
            a = {"type": "crypto", "price_usd": price_usd, "price_eur": price_usd / usd, "currency": "USD",
                 "exchange": "CRYPTO", "open": True,
                 "volume_m": float(t["quoteVolume"]) / 1e6, "ch24h": float(t["priceChangePercent"]),
                 "ch1h": 0.0, "ch7d": 0.0, "vol": 0.0, "spark": []}
            if m:
                a.update({k: m[k] for k in ("ch1h", "ch7d", "vol", "spark")})
            return base, a
        for base, a in self.pool.map(build, wanted):
            snap["assets"][base] = a
        for s in extra_syms:
            if s not in snap["assets"] and s not in quiet:
                snap["errors"].append(f"{s} introuvable sur Binance (paire USDT)")

    def _klines(self, pair):
        c = self.kline_cache.get(pair)
        if c and time.time() - c[0] < 240:
            return c[1]
        try:
            k = net.request("GET", "https://api.binance.com/api/v3/klines",
                            params={"symbol": pair, "interval": "1h", "limit": 168})
            data = ([float(x[4]) for x in k], [x[0] / 1000 for x in k])
            self.kline_cache[pair] = (time.time(), data)
            return data
        except Exception:
            return c[1] if c else None

    # ---------------------------------------------------------------- actions, ETF, indices (toutes bourses)
    def _stock(self, snap, sym, usd, quiet=False):
        c = self.kline_cache.get("Y:" + sym)
        if c and time.time() - c[0] < 240:
            data = c[1]
        else:
            try:
                r = net.request("GET", f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                                params={"range": "7d", "interval": "1h"})
                res = r["chart"]["result"][0]
                raw = res["indicators"]["quote"][0]["close"]
                tss = res.get("timestamp") or []
                pairs = [(t, c_) for t, c_ in zip(tss, raw) if c_]
                meta = res["meta"]
                data = {"price": float(meta["regularMarketPrice"]), "currency": meta.get("currency", "USD"),
                        "name": meta.get("longName") or meta.get("shortName") or sym,
                        "closes": [c_ for _, c_ in pairs], "ts": [t for t, _ in pairs]}
                self.kline_cache["Y:" + sym] = (time.time(), data)
            except Exception as e:
                if c:
                    data = c[1]
                else:
                    if not quiet:
                        snap["errors"].append(f"{sym} indisponible ({str(e)[:80]})")
                    return
        ts = data.get("ts")
        m = metrics_from_closes(data["closes"] + [data["price"]], (ts + [time.time()]) if ts else None) or \
            {"ch1h": 0, "ch24h": 0, "ch7d": 0, "vol": 0, "spark": []}
        cur = data.get("currency", "USD")
        ex = exchange_of(sym)
        snap["assets"][sym] = dict(m, type="stock", price_usd=data["price"], currency=cur, exchange=ex,
                                   name=data.get("name", sym), open=exchange_open(ex),
                                   price_eur=self.to_eur(data["price"], cur, usd), volume_m=0.0)

    def quote(self, sym, eurusd):
        """Fiche d'un actif hors radar (pour l'acheter directement après une recherche)."""
        sym = sym.upper().strip()
        tmp = {"assets": {}, "errors": []}
        try:
            rows = self._binance_tickers()
        except Exception:
            rows = {}
        if sym in rows:
            self._crypto(tmp, {"universe_size": 0}, [sym], eurusd)
        if sym not in tmp["assets"]:
            self._stock(tmp, sym, eurusd, quiet=True)
        return tmp["assets"].get(sym)

    def search(self, query, eurusd, limit=10):
        """Cherche un actif partout : cryptos de Binance et actions / ETF / indices de toutes les bourses (Yahoo)."""
        q = query.strip()
        out = []
        try:
            rows = self._binance_tickers()
            qu = q.upper()
            for base, t in rows.items():
                if qu == base or (len(qu) >= 3 and qu in base):
                    out.append({"symbole": base, "nom": base, "type": "crypto", "bourse": "Binance (24 h/24)",
                                "prix_eur": float(t["lastPrice"]) / eurusd, "ch24h": float(t["priceChangePercent"]),
                                "volume_m": float(t["quoteVolume"]) / 1e6})
            out.sort(key=lambda x: (x["symbole"] != qu, -x["volume_m"]))
            out = out[:4]
        except Exception:
            pass
        try:
            r = net.request("GET", "https://query2.finance.yahoo.com/v1/finance/search",
                            params={"q": q, "quotesCount": limit, "newsCount": 0, "listsCount": 0})
            for x in r.get("quotes", []):
                if x.get("quoteType") not in ("EQUITY", "ETF", "MUTUALFUND", "INDEX"):
                    continue
                sym = x.get("symbol", "")
                if x.get("quoteType") == "INDEX" or sym.startswith("^"):
                    out.append({"symbole": sym, "nom": x.get("shortname") or x.get("longname") or sym, "type": "indice (non négociable : cherche un ETF qui le suit)",
                                "bourse": x.get("exchDisp", "")})
                    continue
                out.append({"symbole": sym, "nom": x.get("shortname") or x.get("longname") or sym,
                            "type": "ETF" if x.get("quoteType") == "ETF" else "action", "bourse": x.get("exchDisp", ""),
                            "ouverte": exchange_open(exchange_of(sym))})
        except Exception as e:
            if not out:
                return f"Recherche indisponible ({str(e)[:80]})."
        return out[:limit]

    def series(self, sym, kind, offline=False):
        """Clôtures horaires récentes (environ 7 jours) d'un actif, pour les outils du bot."""
        if offline:
            d = (self.offline or {}).get(sym)
            return list(d["hist"]) if d else None
        if kind == "crypto":
            kl = self._klines(sym + "USDT")
            return kl[0] if kl else None
        c = self.kline_cache.get("Y:" + sym)
        if not c:
            tmp = {"assets": {}, "errors": []}
            self._stock(tmp, sym, 1.08, quiet=True)
            c = self.kline_cache.get("Y:" + sym)
        return c[1]["closes"] if c else None

    def quick_prices(self, held, eurusd):
        """Prix actuels (en €) des seuls actifs détenus — utilisé par les réflexes toutes les minutes."""
        out = {}
        crypto = [s for s, t in held.items() if t == "crypto"]
        if crypto:
            try:
                r = net.request("GET", "https://api.binance.com/api/v3/ticker/price",
                                params={"symbols": json.dumps([s + "USDT" for s in crypto], separators=(",", ":"))})
                for x in r:
                    out[x["symbol"][:-4]] = float(x["price"]) / eurusd
            except Exception:
                pass
        for s in [s for s, t in held.items() if t == "stock"]:
            try:
                r = net.request("GET", f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                                params={"range": "1d", "interval": "1m"})
                meta = r["chart"]["result"][0]["meta"]
                out[s] = self.to_eur(float(meta["regularMarketPrice"]), meta.get("currency", "USD"), eurusd)
            except Exception:
                pass
        return out

    # ---------------------------------------------------------------- démo hors-ligne
    def _offline_snapshot(self, rules, extra):
        if self.offline is None:
            rnd = random.Random(42)
            base = {"BTC": (95000, .006), "ETH": (3400, .009), "SOL": (180, .014), "DOGE": (.38, .02),
                    "PEPE": (.000019, .035), "WIF": (2.6, .04), "BONK": (.000032, .038), "XRP": (2.3, .015),
                    "SUI": (4.2, .025), "FET": (1.4, .028)}
            stocks = {"SPY": (600, .003), "NVDA": (140, .009), "TSLA": (350, .014), "AAPL": (230, .005),
                      "GLD": (240, .004), "TLT": (90, .003), "XLE": (95, .006),
                      "MC.PA": (650, .007), "ASML.AS": (700, .009), "CW8.PA": (520, .003)}
            self.offline = {}
            for s, (p, v) in list(base.items()) + list(stocks.items()):
                hist = [p]
                for _ in range(167):
                    hist.append(hist[-1] * math.exp(rnd.gauss(0, v)))
                self.offline[s] = {"type": "stock" if s in stocks else "crypto", "vol": v, "hist": hist,
                                   "drift": rnd.gauss(0, v / 6)}
        ex = {k: dict(v, open=True) for k, v in exchanges_status().items()}
        snap = {"ts": time.time(), "assets": {}, "errors": [], "stocks_open": True, "exchanges": ex, "offline": True, "eurusd": 1.08}
        for s, d in self.offline.items():
            if d["type"] == "crypto" and not rules.get("allow_crypto", True):
                continue
            if d["type"] == "stock" and not rules.get("allow_stocks", True):
                continue
            if random.random() < 0.08:  # changement de régime
                d["drift"] = random.gauss(0, d["vol"] / 5)
            d["hist"] = d["hist"][1:] + [d["hist"][-1] * math.exp(d["drift"] + random.gauss(0, d["vol"]))]
            m = metrics_from_closes(d["hist"])
            snap["assets"][s] = dict(m, type=d["type"], price_usd=d["hist"][-1], open=True,
                                     exchange="CRYPTO" if d["type"] == "crypto" else exchange_of(s),
                                     currency="USD" if d["type"] == "crypto" or exchange_of(s) == "US" else "EUR",
                                     price_eur=d["hist"][-1] / 1.08, volume_m=random.uniform(10, 2000))
        return snap
