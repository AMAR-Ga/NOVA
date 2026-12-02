"""Exécution des ordres : simulateur interne, Alpaca (paper/réel), Binance (testnet/réel).

Chaque broker renvoie un « fill » : {qty, price_eur, fee_eur, ref}. Le registre interne du bot
(cash, positions) reste la source de vérité : le bot ne voit et ne dépense que l'argent qui lui est alloué,
même si le compte du broker contient davantage.
"""
import hashlib
import hmac
import math
import time
import urllib.parse

from . import net

BROKER_LABELS = {
    "sim": "Simulateur interne (prix réels, argent fictif)",
    "alpaca_paper": "Alpaca — Paper trading",
    "binance_testnet": "Binance — Testnet",
    "alpaca_live": "Alpaca — Compte réel",
    "binance_live": "Binance — Compte réel",
}
PAPER_BROKERS = ["sim", "alpaca_paper", "binance_testnet"]
LIVE_BROKERS = ["alpaca_live", "binance_live"]


class BrokerError(Exception):
    pass


_TRADABLE_CACHE = {}  # nom du broker -> (horodatage, {"crypto": set|None, "stock": set|None})
TRADABLE_TTL = 6 * 3600


def cached_tradable(broker):
    """Actifs réellement négociables chez ce broker (mis en cache 6 h).
    None = pas de restriction connue ; set() = aucun actif de ce type."""
    c = _TRADABLE_CACHE.get(broker.name)
    if c and time.time() - c[0] < TRADABLE_TTL:
        return c[1]
    res = broker.tradable()
    _TRADABLE_CACHE[broker.name] = (time.time(), res)
    return res


class SimBroker:
    name = "sim"
    supports = {"crypto", "stock"}

    def __init__(self, rules):
        self.fee = rules.get("sim_fee_pct", 0.1) / 100
        self.slip = rules.get("sim_slippage_pct", 0.05) / 100

    def buy(self, sym, kind, eur, price_eur, eurusd):
        px = price_eur * (1 + self.slip)
        fee = eur * self.fee
        return {"qty": (eur - fee) / px, "price_eur": px, "fee_eur": fee, "ref": "sim"}

    def sell(self, sym, kind, qty, price_eur, eurusd):
        px = price_eur * (1 - self.slip)
        gross = qty * px
        return {"qty": qty, "price_eur": px, "fee_eur": gross * self.fee, "ref": "sim"}

    def tradable(self):
        return {"crypto": None, "stock": None}

    def test(self):
        return True, "Simulateur prêt : prix réels du marché, exécution fictive avec frais et glissement."


class AlpacaBroker:
    supports = {"crypto", "stock"}
    stock_us_only = True  # Alpaca ne donne accès qu'aux bourses américaines

    def __init__(self, key, secret, paper):
        if not key or not secret:
            raise BrokerError("Clés Alpaca manquantes (onglet Connexions).")
        self.name = "alpaca_paper" if paper else "alpaca_live"
        self.base = "https://paper-api.alpaca.markets" if paper else "https://api.alpaca.markets"
        self.h = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}

    def _req(self, method, path, body=None, params=None):
        try:
            return net.request(method, self.base + path, headers=self.h, body=body, params=params)
        except net.HttpError as e:
            raise BrokerError(f"Alpaca : {e}")

    @staticmethod
    def _sym(sym, kind):
        return f"{sym}/USD" if kind == "crypto" else sym

    def _wait(self, oid):
        for _ in range(20):
            o = self._req("GET", f"/v2/orders/{oid}")
            if o.get("status") == "filled":
                return o
            if o.get("status") in ("canceled", "rejected", "expired"):
                raise BrokerError(f"Ordre {o.get('status')} par Alpaca")
            time.sleep(1)
        raise BrokerError("Ordre Alpaca non exécuté après 20 s (vérifie-le sur Alpaca)")

    def buy(self, sym, kind, eur, price_eur, eurusd):
        usd = math.floor(eur * eurusd * 100) / 100
        if usd < 1:
            raise BrokerError("Montant minimum Alpaca : 1 $")
        o = self._req("POST", "/v2/orders", body={
            "symbol": self._sym(sym, kind), "notional": f"{usd:.2f}", "side": "buy", "type": "market",
            "time_in_force": "gtc" if kind == "crypto" else "day"})
        o = self._wait(o["id"])
        qty = float(o["filled_qty"])
        px = float(o["filled_avg_price"]) / eurusd
        return {"qty": qty, "price_eur": px, "fee_eur": max(0.0, eur - qty * px), "ref": o["id"]}

    def sell(self, sym, kind, qty, price_eur, eurusd):
        q = math.floor(qty * 1e9) / 1e9
        o = self._req("POST", "/v2/orders", body={
            "symbol": self._sym(sym, kind), "qty": f"{q:.9f}".rstrip("0").rstrip("."), "side": "sell",
            "type": "market", "time_in_force": "gtc" if kind == "crypto" else "day"})
        o = self._wait(o["id"])
        return {"qty": float(o["filled_qty"]), "price_eur": float(o["filled_avg_price"]) / eurusd,
                "fee_eur": 0.0, "ref": o["id"]}

    def test(self):
        a = self._req("GET", "/v2/account")
        return True, (f"Connecté à {self.name} — statut {a.get('status')}, cash {float(a.get('cash', 0)):.2f} $, "
                      f"valeur totale {float(a.get('equity', 0)):.2f} $")

    def cash_eur(self, eurusd):
        a = self._req("GET", "/v2/account")
        return float(a.get("cash", 0)) / eurusd

    # ---------------- stop-loss gardés chez le broker (actifs même quand NOVA est éteint)
    supports_protect = True

    @staticmethod
    def _px(v, kind):
        if kind == "stock":
            return f"{v:.2f}" if v >= 1 else f"{v:.4f}"
        return f"{v:.2f}" if v >= 100 else f"{v:.4f}" if v >= 1 else f"{v:.8f}".rstrip("0")

    def position_qty(self, sym, kind):
        try:
            p = self._req("GET", f"/v2/positions/{sym + 'USD' if kind == 'crypto' else sym}")
            return float(p.get("qty_available", p.get("qty", 0)))
        except BrokerError:
            return 0.0

    def place_stop(self, sym, kind, qty, stop_usd):
        """Ordre stop de vente déposé chez Alpaca. Crypto : stop-limite GTC (limite 1,5 % sous le stop).
        Actions : stop GTC si quantité entière, sinon stop « day » (les fractions n'acceptent que day :
        NOVA le redépose à chaque séance)."""
        q = math.floor(qty * 1e9) / 1e9
        body = {"symbol": self._sym(sym, kind), "qty": f"{q:.9f}".rstrip("0").rstrip("."), "side": "sell"}
        if kind == "crypto":
            body.update({"type": "stop_limit", "time_in_force": "gtc", "stop_price": self._px(stop_usd, kind),
                         "limit_price": self._px(stop_usd * 0.985, kind)})
        else:
            whole = abs(q - round(q)) < 1e-9
            body.update({"type": "stop", "time_in_force": "gtc" if whole else "day", "stop_price": self._px(stop_usd, kind)})
        o = self._req("POST", "/v2/orders", body=body)
        return o["id"]

    def cancel(self, order_id):
        try:
            self._req("DELETE", f"/v2/orders/{order_id}")
        except BrokerError as e:
            if "404" not in str(e) and "422" not in str(e):
                raise
        for _ in range(10):  # attendre que l'annulation soit effective (sinon la quantité reste réservée)
            o = self.order_status(order_id)
            if o.get("status") in ("canceled", "filled", "expired", "rejected", "done_for_day"):
                return o
            time.sleep(0.5)
        return self.order_status(order_id)

    def order_status(self, order_id):
        o = self._req("GET", f"/v2/orders/{order_id}")
        return {"status": o.get("status"), "filled_qty": float(o.get("filled_qty") or 0),
                "filled_avg_price": float(o.get("filled_avg_price") or 0)}

    def tradable(self):
        assets = self._req("GET", "/v2/assets", params={"asset_class": "crypto", "status": "active"})
        crypto = {a["symbol"].split("/")[0] for a in assets
                  if a.get("tradable") and a.get("symbol", "").endswith("/USD")}
        return {"crypto": crypto, "stock": None, "stock_us_only": True}  # actions US : quasiment toutes négociables


class BinanceBroker:
    supports = {"crypto"}

    def __init__(self, key, secret, testnet):
        if not key or not secret:
            raise BrokerError("Clés Binance manquantes (onglet Connexions).")
        self.name = "binance_testnet" if testnet else "binance_live"
        self.base = "https://testnet.binance.vision" if testnet else "https://api.binance.com"
        self.key, self.secret = key, secret.encode()
        self._filters = {}

    def _signed(self, method, path, params):
        params = dict(params, timestamp=int(time.time() * 1000), recvWindow=10000)
        qs = urllib.parse.urlencode(params)
        sig = hmac.new(self.secret, qs.encode(), hashlib.sha256).hexdigest()
        try:
            return net.request(method, f"{self.base}{path}?{qs}&signature={sig}", headers={"X-MBX-APIKEY": self.key})
        except net.HttpError as e:
            raise BrokerError(f"Binance : {e}")

    def _step(self, pair):
        if pair not in self._filters:
            info = net.request("GET", self.base + "/api/v3/exchangeInfo", params={"symbol": pair})
            f = {x["filterType"]: x for x in info["symbols"][0]["filters"]}
            self._filters[pair] = float(f["LOT_SIZE"]["stepSize"])
        return self._filters[pair]

    @staticmethod
    def _parse(o, base_asset, eurusd):
        qty = float(o.get("executedQty", 0))
        quote = float(o.get("cummulativeQuoteQty", 0))
        if qty <= 0:
            raise BrokerError(f"Ordre Binance non exécuté ({o.get('status')})")
        fee_base = sum(float(f["commission"]) for f in o.get("fills", []) if f.get("commissionAsset") == base_asset)
        fee_quote = sum(float(f["commission"]) for f in o.get("fills", []) if f.get("commissionAsset") == "USDT")
        px = quote / qty / eurusd
        return qty, fee_base, fee_quote / eurusd, px

    def buy(self, sym, kind, eur, price_eur, eurusd):
        if kind != "crypto":
            raise BrokerError("Binance ne gère que la crypto")
        usd = math.floor(eur * eurusd * 100) / 100
        if usd < 5:
            raise BrokerError("Montant minimum Binance : 5 USDT")
        o = self._signed("POST", "/api/v3/order", {"symbol": sym + "USDT", "side": "BUY", "type": "MARKET",
                                                   "quoteOrderQty": f"{usd:.2f}", "newOrderRespType": "FULL"})
        qty, fee_base, fee_q, px = self._parse(o, sym, eurusd)
        return {"qty": qty - fee_base, "price_eur": px, "fee_eur": fee_q + fee_base * px, "ref": str(o.get("orderId"))}

    def sell(self, sym, kind, qty, price_eur, eurusd):
        step = self._step(sym + "USDT")
        dec = max(0, int(round(-math.log10(step)))) if step < 1 else 0
        q = math.floor(qty / step) * step
        if q <= 0:
            raise BrokerError("Quantité trop petite pour Binance")
        o = self._signed("POST", "/api/v3/order", {"symbol": sym + "USDT", "side": "SELL", "type": "MARKET",
                                                   "quantity": f"{q:.{dec}f}", "newOrderRespType": "FULL"})
        qty_f, _, fee_q, px = self._parse(o, sym, eurusd)
        return {"qty": qty_f, "price_eur": px, "fee_eur": fee_q, "ref": str(o.get("orderId"))}

    def test(self):
        a = self._signed("GET", "/api/v3/account", {})
        bal = {b["asset"]: float(b["free"]) for b in a.get("balances", []) if float(b["free"]) > 0}
        return True, f"Connecté à {self.name} — USDT disponible : {bal.get('USDT', 0):.2f}, autorisé à trader : {a.get('canTrade')}"

    def tradable(self):
        try:
            info = net.request("GET", self.base + "/api/v3/exchangeInfo", params={"permissions": "SPOT"}, timeout=40)
        except net.HttpError as e:
            raise BrokerError(f"Binance : {e}")
        crypto = {x["baseAsset"] for x in info.get("symbols", [])
                  if x.get("quoteAsset") == "USDT" and x.get("status") == "TRADING"}
        return {"crypto": crypto, "stock": set()}

    def cash_eur(self, eurusd):
        a = self._signed("GET", "/api/v3/account", {})
        for b in a.get("balances", []):
            if b["asset"] == "USDT":
                return float(b["free"]) / eurusd
        return 0.0


class RoutingBroker:
    """Simulation uniquement : chaque ordre passe par le broker de démo (Alpaca Paper, Binance Testnet) quand il
    sait trader l'actif, sinon par le simulateur interne (vrais prix). Le bot peut ainsi tout trader en démo."""
    supports = {"crypto", "stock"}
    stock_us_only = False

    def __init__(self, primary, sim):
        self.primary, self.sim = primary, sim
        self.name = primary.name
        self.supports_protect = getattr(primary, "supports_protect", False)
        try:
            self._ok = cached_tradable(primary)
        except Exception:
            self._ok = {"crypto": None, "stock": None}

    def venue_for(self, sym, kind):
        if kind not in getattr(self.primary, "supports", set()):
            return "sim"
        if kind == "stock" and getattr(self.primary, "stock_us_only", False) and "." in sym:
            return "sim"
        allowed = self._ok.get(kind)
        if allowed is not None and sym not in allowed:
            return "sim"
        return "primary"

    def _b(self, sym, kind):
        return self.primary if self.venue_for(sym, kind) == "primary" else self.sim

    def buy(self, sym, kind, eur, price_eur, eurusd):
        f = self._b(sym, kind).buy(sym, kind, eur, price_eur, eurusd)
        f["venue"] = self.venue_for(sym, kind)
        return f

    def sell(self, sym, kind, qty, price_eur, eurusd):
        return self._b(sym, kind).sell(sym, kind, qty, price_eur, eurusd)

    def tradable(self):
        return {"crypto": None, "stock": None}

    def test(self):
        return self.primary.test()

    # stops chez le broker : seulement pour les positions tenues chez le broker de démo
    def protects(self, sym, kind):
        return self.supports_protect and self.venue_for(sym, kind) == "primary"

    def position_qty(self, sym, kind):
        return self.primary.position_qty(sym, kind)

    def place_stop(self, *a):
        return self.primary.place_stop(*a)

    def cancel(self, oid):
        return self.primary.cancel(oid)

    def order_status(self, oid):
        return self.primary.order_status(oid)


def make_broker(name, config, rules):
    b = config["brokers"]
    if name == "sim":
        return SimBroker(rules)
    if name in ("alpaca_paper", "alpaca_live"):
        return AlpacaBroker(b[name]["key"], b[name]["secret"], paper=name == "alpaca_paper")
    if name in ("binance_testnet", "binance_live"):
        return BinanceBroker(b[name]["key"], b[name]["secret"], testnet=name == "binance_testnet")
    raise BrokerError(f"Broker inconnu : {name}")
