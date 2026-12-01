"""Données de marché réelles (Binance public pour la crypto, Yahoo Finance pour les actions)
ou marché synthétique hors-ligne pour la démo."""
import datetime as dt
import math
import random
import statistics
import time

from . import net

# Actions et ETF couvrant l'ensemble du marché : indices, secteurs, or, obligations, grandes valeurs
DEFAULT_STOCKS = ["SPY", "QQQ", "IWM", "DIA",                      # indices (S&P 500, Nasdaq, petites capi., Dow Jones)
                  "XLE", "XLF", "XLV", "XLK", "XLI", "XLU",        # secteurs : énergie, finance, santé, tech, industrie, services publics
                  "GLD", "SLV", "TLT", "USO",                      # or, argent, obligations longues, pétrole
                  "AAPL", "NVDA", "MSFT", "AMZN", "META", "GOOGL", "TSLA", "AMD", "PLTR",
                  "JPM", "XOM", "LLY", "WMT", "COIN", "MSTR"]
STOCK_FAMILY = {"SPY": "indices", "QQQ": "indices", "IWM": "indices", "DIA": "indices",
                "XLE": "secteurs", "XLF": "secteurs", "XLV": "secteurs", "XLK": "secteurs", "XLI": "secteurs", "XLU": "secteurs",
                "GLD": "matières premières et obligations", "SLV": "matières premières et obligations",
                "TLT": "matières premières et obligations", "USO": "matières premières et obligations"}
BIG_CRYPTO_COUNT = 8  # les N cryptos les plus échangées forment la famille « grosses cryptos »


def families(snap):
    """Classe chaque actif du radar dans une famille, pour une vue d'ensemble neutre."""
    cryptos = sorted((s for s, a in snap["assets"].items() if a["type"] == "crypto"),
                     key=lambda s: -snap["assets"][s].get("volume_m", 0))
    big = set(cryptos[:BIG_CRYPTO_COUNT])
    out = {}
    for s, a in snap["assets"].items():
        if a["type"] == "crypto":
            out[s] = "grosses cryptos" if s in big else "autres cryptos"
        else:
            out[s] = STOCK_FAMILY.get(s, "actions")
    return out
STABLES = {"USDC", "FDUSD", "TUSD", "DAI", "USDP", "EUR", "BUSD", "USDE", "PYUSD", "XUSD", "AEUR",
           "EURI", "USD1", "RLUSD", "USDS", "BFUSD", "UST", "USTC", "GBP", "TRY", "BRL"}


def _us_dst(now_utc):
    y = now_utc.year
    # 2e dimanche de mars, 1er dimanche de novembre (à 7h UTC ≈ 2h heure de New York)
    march = dt.datetime(y, 3, 8, 7, tzinfo=dt.timezone.utc)
    start = march + dt.timedelta(days=(6 - march.weekday()) % 7)
    nov = dt.datetime(y, 11, 1, 6, tzinfo=dt.timezone.utc)
    end = nov + dt.timedelta(days=(6 - nov.weekday()) % 7)
    return start <= now_utc < end


def us_market_open(now=None):
    now = now or dt.datetime.now(dt.timezone.utc)
    ny = now + dt.timedelta(hours=-4 if _us_dst(now) else -5)
    if ny.weekday() >= 5:
        return False
    minutes = ny.hour * 60 + ny.minute
    return 9 * 60 + 30 <= minutes < 16 * 60


def metrics_from_closes(closes, ts=None):
    """Variations à partir de bougies horaires. Avec les horodatages (ts, en secondes), la variation
    « 24 h » porte sur 24 heures réelles — indispensable pour les actions, qui ne cotent que 6 h 30 par jour."""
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

    # ---------------------------------------------------------------- public
    def snapshot(self, rules, extra=None, offline=False, allowed=None):
        """extra : {symbole: 'crypto'|'stock'|'auto'} pour les actifs détenus ou surveillés.
        allowed : {"crypto": set|None, "stock": set|None} — actifs négociables chez le broker
        (None = pas de filtre). Les positions déjà détenues restent toujours visibles."""
        extra = extra or {}
        allowed = allowed or {}
        held = {s for s, t in extra.items() if t in ("crypto", "stock")}
        if offline:
            return self._offline_snapshot(rules, extra)
        snap = {"ts": time.time(), "assets": {}, "errors": [], "stocks_open": us_market_open(), "offline": False}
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
            for s in syms:
                self._stock(snap, s, usd, quiet=s in autos)
        return snap

    # ---------------------------------------------------------------- crypto
    def _crypto(self, snap, rules, extra_syms, usd, quiet=(), allowed=None, held=()):
        try:
            tickers = net.request("GET", "https://api.binance.com/api/v3/ticker/24hr", timeout=30)
        except Exception as e:
            snap["errors"].append(f"Binance indisponible : {e}")
            return
        rows = {}
        for t in tickers:
            sym = t.get("symbol", "")
            if not sym.endswith("USDT"):
                continue
            base = sym[:-4]
            if base in STABLES or base.endswith(("UP", "DOWN", "BULL", "BEAR")) or float(t.get("lastPrice", 0)) <= 0:
                continue
            rows[base] = t
        if allowed is not None:
            for s in extra_syms:
                if s not in allowed and s not in held and s in rows and s not in quiet:
                    snap["errors"].append(f"{s} n'est pas proposé par ton broker")
            extra_syms = [s for s in extra_syms if s in allowed or s in held]
            rows = {b: t for b, t in rows.items() if b in allowed or b in held}
        top = sorted(rows, key=lambda b: float(rows[b]["quoteVolume"]), reverse=True)[: int(rules.get("universe_size", 25))]
        for base in list(dict.fromkeys(top + [s for s in extra_syms if s in rows])):
            t = rows[base]
            kl = self._klines(base + "USDT")
            m = metrics_from_closes(kl[0], kl[1]) if kl else None
            price_usd = float(t["lastPrice"])
            a = {"type": "crypto", "price_usd": price_usd, "price_eur": price_usd / usd,
                 "volume_m": float(t["quoteVolume"]) / 1e6, "ch24h": float(t["priceChangePercent"]),
                 "ch1h": 0.0, "ch7d": 0.0, "vol": 0.0, "spark": []}
            if m:
                a.update({k: m[k] for k in ("ch1h", "ch7d", "vol", "spark")})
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

    # ---------------------------------------------------------------- actions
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
                pairs = [(t, c) for t, c in zip(tss, raw) if c]
                data = {"price": float(res["meta"]["regularMarketPrice"]),
                        "closes": [c for _, c in pairs], "ts": [t for t, _ in pairs]}
                self.kline_cache["Y:" + sym] = (time.time(), data)
            except Exception as e:
                if c:
                    data = c[1]
                else:
                    if not quiet:
                        snap["errors"].append(f"Action {sym} indisponible ({str(e)[:80]})")
                    return
        ts = data.get("ts")
        m = metrics_from_closes(data["closes"] + [data["price"]], (ts + [time.time()]) if ts else None) or {"ch1h": 0, "ch24h": 0, "ch7d": 0, "vol": 0, "spark": []}
        snap["assets"][sym] = dict(m, type="stock", price_usd=data["price"], price_eur=data["price"] / usd, volume_m=0.0)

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
            self._stock(tmp, sym, 1.0, quiet=True)
            c = self.kline_cache.get("Y:" + sym)
        return c[1]["closes"] if c else None

    def quick_prices(self, held, eurusd):
        """Prix actuels (en €) des seuls actifs détenus — utilisé par les réflexes toutes les minutes."""
        out = {}
        crypto = [s for s, t in held.items() if t == "crypto"]
        if crypto:
            try:
                import json as _json
                r = net.request("GET", "https://api.binance.com/api/v3/ticker/price",
                                params={"symbols": _json.dumps([s + "USDT" for s in crypto], separators=(",", ":"))})
                for x in r:
                    out[x["symbol"][:-4]] = float(x["price"]) / eurusd
            except Exception:
                pass
        for s in [s for s, t in held.items() if t == "stock"]:
            try:
                r = net.request("GET", f"https://query1.finance.yahoo.com/v8/finance/chart/{s}",
                                params={"range": "1d", "interval": "1m"})
                out[s] = float(r["chart"]["result"][0]["meta"]["regularMarketPrice"]) / eurusd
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
                      "GLD": (240, .004), "TLT": (90, .003), "XLE": (95, .006)}
            self.offline = {}
            for s, (p, v) in list(base.items()) + list(stocks.items()):
                hist = [p]
                for _ in range(167):
                    hist.append(hist[-1] * math.exp(rnd.gauss(0, v)))
                self.offline[s] = {"type": "stock" if s in stocks else "crypto", "vol": v, "hist": hist,
                                   "drift": rnd.gauss(0, v / 6)}
        snap = {"ts": time.time(), "assets": {}, "errors": [], "stocks_open": True, "offline": True, "eurusd": 1.08}
        for s, d in self.offline.items():
            if d["type"] == "crypto" and not rules.get("allow_crypto", True):
                continue
            if d["type"] == "stock" and not rules.get("allow_stocks", True):
                continue
            if random.random() < 0.08:  # changement de régime
                d["drift"] = random.gauss(0, d["vol"] / 5)
            d["hist"] = d["hist"][1:] + [d["hist"][-1] * math.exp(d["drift"] + random.gauss(0, d["vol"]))]
            m = metrics_from_closes(d["hist"])
            snap["assets"][s] = dict(m, type=d["type"], price_usd=d["hist"][-1],
                                     price_eur=d["hist"][-1] / 1.08, volume_m=random.uniform(10, 2000))
        return snap
