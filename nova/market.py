"""Données de marché réelles (Binance public pour la crypto, Yahoo Finance pour les actions)
ou marché synthétique hors-ligne pour la démo."""
import datetime as dt
import math
import random
import statistics
import time

from . import net

DEFAULT_STOCKS = ["SPY", "QQQ", "AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META", "AMD", "PLTR", "COIN", "MSTR"]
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


def metrics_from_closes(closes):
    closes = [c for c in closes if c]
    if len(closes) < 3:
        return None
    last = closes[-1]

    def ch(n):
        ref = closes[-1 - n] if len(closes) > n else closes[0]
        return (last / ref - 1) * 100 if ref else 0.0

    rets = [closes[i] / closes[i - 1] - 1 for i in range(max(1, len(closes) - 24), len(closes)) if closes[i - 1]]
    vol = statistics.pstdev(rets) * 100 if len(rets) > 2 else 0.0
    return {"ch1h": ch(1), "ch24h": ch(24), "ch7d": (last / closes[0] - 1) * 100, "vol": vol,
            "spark": [round(c, 8) for c in closes[-48::4]]}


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
            closes = self._klines(base + "USDT")
            m = metrics_from_closes(closes) if closes else None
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
            closes = [float(x[4]) for x in k]
            self.kline_cache[pair] = (time.time(), closes)
            return closes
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
                closes = [x for x in res["indicators"]["quote"][0]["close"] if x]
                data = {"price": float(res["meta"]["regularMarketPrice"]), "closes": closes}
                self.kline_cache["Y:" + sym] = (time.time(), data)
            except Exception as e:
                if c:
                    data = c[1]
                else:
                    if not quiet:
                        snap["errors"].append(f"Action {sym} indisponible ({str(e)[:80]})")
                    return
        m = metrics_from_closes(data["closes"] + [data["price"]]) or {"ch1h": 0, "ch24h": 0, "ch7d": 0, "vol": 0, "spark": []}
        snap["assets"][sym] = dict(m, type="stock", price_usd=data["price"], price_eur=data["price"] / usd, volume_m=0.0)

    # ---------------------------------------------------------------- démo hors-ligne
    def _offline_snapshot(self, rules, extra):
        if self.offline is None:
            rnd = random.Random(42)
            base = {"BTC": (95000, .006), "ETH": (3400, .009), "SOL": (180, .014), "DOGE": (.38, .02),
                    "PEPE": (.000019, .035), "WIF": (2.6, .04), "BONK": (.000032, .038), "XRP": (2.3, .015),
                    "SUI": (4.2, .025), "FET": (1.4, .028)}
            stocks = {"SPY": (600, .003), "NVDA": (140, .009), "TSLA": (350, .014), "AAPL": (230, .005)}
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
