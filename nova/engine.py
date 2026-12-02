"""Moteur de NOVA : cycle de vie du bot, loyer, coffre, stress, rangs, missions, sous-agents, mort."""
import copy
import datetime as dt
import random
import threading
import time
import traceback

from . import brain as brainmod
from . import skills
from . import lives as livesmod
from .brokers import BrokerError, RoutingBroker, SimBroker, cached_tradable, make_broker, PAPER_BROKERS, LIVE_BROKERS
from .config import load_state, save_state
from .market import Market, families as asset_families, exchange_of, exchange_open

RANKS = [
    {"name": "Larve", "xp": 0, "rent_mult": 1.00, "pos_bonus": -10, "brain": "base", "spawn": False},
    {"name": "Survivant", "xp": 100, "rent_mult": 0.95, "pos_bonus": 0, "brain": "base", "spawn": False},
    {"name": "Trader", "xp": 300, "rent_mult": 0.85, "pos_bonus": 5, "brain": "upgrade1", "spawn": False},
    {"name": "Stratège", "xp": 600, "rent_mult": 0.75, "pos_bonus": 10, "brain": "upgrade1", "spawn": True},
    {"name": "Architecte", "xp": 1200, "rent_mult": 0.60, "pos_bonus": 15, "brain": "upgrade2", "spawn": True},
    {"name": "Légende", "xp": 2500, "rent_mult": 0.40, "pos_bonus": 20, "brain": "upgrade2", "spawn": True},
]
XP_PER_EUR = 20
MISSION_XP_WIN, MISSION_XP_FAIL = 150, 75
DAY = 86400
DEMO_TICK_SECONDS = 8
LIVE_ARM_PHRASE = "JE COMPRENDS LES RISQUES"


def rank_of(xp):
    idx = 0
    for i, r in enumerate(RANKS):
        if xp >= r["xp"]:
            idx = i
    return idx


def fmt_price(p):
    if p >= 100:
        return f"{p:.2f}"
    if p >= 1:
        return f"{p:.4f}"
    return f"{p:.4g}" if p >= 1e-4 else f"{p:.3e}"


def new_world(mode):
    return {"mode": mode, "running": False, "paused_reason": "", "generation": 0, "prime_id": None,
            "agents": {}, "vault": {"balance": 0.0, "withdrawn": 0.0, "history": []},
            "history": [], "events": [], "trades": [], "cemetery": [], "lessons": [], "wisdom": [], "wisdom_history": [],
            "clock": time.time(), "last_tick_real": 0, "tick_count": 0,
            "day": "", "day_start_equity": 0.0,
            "api_usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0},
            "last_errors": []}


class Engine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.tick_locks = {"paper": threading.Lock(), "live": threading.Lock()}
        self.wake = {"paper": threading.Event(), "live": threading.Event()}
        self.market = Market()
        self.snaps = {"paper": None, "live": None}
        self.busy = {"paper": "", "live": ""}
        st = load_state() or {}
        self.state = {"worlds": st.get("worlds", {})}
        for m in ("paper", "live"):
            base = new_world(m)
            w = self.state["worlds"].get(m) or {}
            base.update(w)
            if not base.get("wisdom") and base.get("lessons"):
                base["wisdom"] = [{"text": x.split(" : ", 1)[-1], "gen": livesmod.gen_of(x.split(" : ", 1)[0]) or 0}
                                  for x in base["lessons"][-livesmod.MAX_WISDOM:]]
            self.state["worlds"][m] = base
        for m in ("paper", "live"):
            threading.Thread(target=self._loop, args=(m,), daemon=True).start()
            threading.Thread(target=self._reflex_loop, args=(m,), daemon=True).start()

    def _reflex_loop(self, mode):
        while True:
            try:
                secs = max(15, int(self.cfg.get()["worlds"][mode]["rules"].get("reflex_seconds", 60)))
            except Exception:
                secs = 60
            time.sleep(secs)
            try:
                self.reflex_check(mode)
            except Exception:
                traceback.print_exc()

    # ================================================================ utilitaires
    def save(self):
        with self.lock:
            save_state(self.state)

    def W(self, mode):
        return self.state["worlds"][mode]

    def event(self, w, kind, text, agent=None, data=None):
        e = {"t": w["clock"], "real": time.time(), "kind": kind, "text": text, "agent": agent}
        if data:
            e["data"] = data
        w["events"].append(e)
        if len(w["events"]) > 800:
            del w["events"][:200]

    def prime(self, w):
        a = w["agents"].get(w.get("prime_id") or "")
        return a if a and a["alive"] else None

    def alive_agents(self, w):
        return [a for a in w["agents"].values() if a["alive"]]

    def pos_value(self, a, snap=None):
        total = 0.0
        for s, p in a["positions"].items():
            px = snap["assets"][s]["price_eur"] if snap and s in snap["assets"] else p.get("last_price_eur", p["avg_price_eur"])
            total += p["qty"] * px
        return total

    def equity(self, a, snap=None):
        return a["cash_eur"] + self.pos_value(a, snap)

    def total_equity(self, w):
        return sum(self.equity(a) for a in self.alive_agents(w))

    def rules(self, mode):
        return self.cfg.get()["worlds"][mode]["rules"]

    def rent_rate(self, w, a):
        r = RANKS[a["rank"]]["rent_mult"] if a["kind"] == "prime" else 1.0
        if a.get("fine_until", 0) > w["clock"]:
            r *= a.get("fine_mult", 1.5)
        if a.get("immune_until", 0) > w["clock"]:
            return 0.0
        return a["rent_base"] * r

    PRESSURES = [  # (clé, libellé, poids)
        ("survie", "Mort", 0.25), ("loyer", "Loyer", 0.06), ("palier", "Palier", 0.15),
        ("cash", "Cash dormant", 0.15), ("diversif", "Diversification", 0.12),
        ("marche", "Retard sur le marché", 0.12), ("faim", "Faim de record", 0.10), ("chute", "Chute", 0.05),
        ("audace", "Manque d'audace", 0.12),
    ]

    def exposure_pct(self, a, eq):
        return max(0.0, min(100.0, (eq - max(0.0, a["cash_eur"])) / max(eq, 1e-9) * 100))

    def btc_perf(self, w, a):
        """(perf du bot, perf du MARCHÉ) en % depuis la naissance. Le marché = un panier à parts égales de
        tous les actifs du radar (cryptos, actions, indices, secteurs, or, obligations) : aucun actif n'est la référence."""
        eq = self.equity(a)
        mine = (eq / max(1e-9, a["allocated"]) - 1) * 100
        ref, now = a.get("mkt_ref"), w.get("mkt_index")
        return mine, ((now / ref - 1) * 100 if ref and now else None)

    def _update_market_index(self, w, snap):
        prev = w.get("mkt_prev") or {}
        rets = []
        for sym, x in snap["assets"].items():
            p0 = prev.get(sym)
            if p0 and x["price_eur"] > 0:
                rets.append(max(-0.5, min(0.5, x["price_eur"] / p0 - 1)))
        if rets:
            w["mkt_index"] = w.get("mkt_index", 100.0) * (1 + sum(rets) / len(rets))
        w.setdefault("mkt_index", 100.0)
        w["mkt_prev"] = {sym: x["price_eur"] for sym, x in snap["assets"].items()}

    def _diversity(self, w, a, snap, demo):
        """Familles d'actifs tenues et corrélation moyenne des positions (bougent-elles ensemble ?)."""
        fam = asset_families(snap) if snap else {}
        held = list(a["positions"])
        a["families_held"] = sorted({fam.get(s, "crypto" if a["positions"][s]["type"] == "crypto" else "actions") for s in held})
        a["corr"] = None
        if len(held) >= 2:
            series = {}
            for s_ in held:
                cl = self.market.series(s_, a["positions"][s_]["type"], offline=demo)
                if cl and len(cl) > 30:
                    r = [cl[i] / cl[i - 1] - 1 for i in range(max(1, len(cl) - 72), len(cl)) if cl[i - 1]]
                    series[s_] = r
            keys = list(series)
            vals = []
            for i in range(len(keys)):
                for j in range(i + 1, len(keys)):
                    x, y = series[keys[i]], series[keys[j]]
                    n = min(len(x), len(y))
                    if n > 10:
                        x, y = x[-n:], y[-n:]
                        mx, my = sum(x) / n, sum(y) / n
                        cov = sum((x[k] - mx) * (y[k] - my) for k in range(n))
                        vx = sum((v - mx) ** 2 for v in x) ** .5
                        vy = sum((v - my) ** 2 for v in y) ** .5
                        if vx and vy:
                            vals.append(cov / (vx * vy))
            a["corr"] = round(sum(vals) / len(vals), 2) if vals else None

    def stress(self, w, a, eq, rules=None):
        rules = rules or self.rules(w["mode"])
        margin = eq - a["threshold"]
        span = max(1e-6, a["allocated"] - a["threshold"])
        p = {}
        p["survie"] = min(1, max(0, 1 - margin / span))
        rent = self.rent_rate(w, a) or a["rent_base"]
        runway = margin / rent if rent > 0 else 999
        p["loyer"] = min(1, max(0, 1 - runway / 45))
        p["palier"] = 0.0
        m = a.get("mission")
        if m and m.get("status") == "active":
            frac_t = min(1, max(0, (w["clock"] - m["start"]) / max(1, m["deadline"] - m["start"])))
            prog = min(1, max(0, (eq - m["start_equity"]) / max(1e-6, m["target"] - m["start_equity"])))
            p["palier"] = min(1, 0.35 + 0.65 * frac_t) * (1 - prog)
        target = max(1, rules.get("target_exposure_pct", 80))
        p["cash"] = min(1, max(0, (target - self.exposure_pct(a, eq)) / target))
        tp = max(1, int(rules.get("target_positions", 3)))
        tf = max(1, int(rules.get("target_families", 2)))
        pos_short = max(0, (tp - len(a["positions"])) / tp)
        fam_short = max(0, (tf - len(a.get("families_held") or [])) / tf) if a["positions"] else 1
        corr = a.get("corr")
        corr_p = min(1, max(0, (corr - 0.5) / 0.4)) if corr is not None else 0
        no_stock = (rules.get("stock_when_open", True) and rules.get("allow_stocks", True) and w.get("stocks_open")
                    and not any(x["type"] == "stock" for x in a["positions"].values()))
        p["diversif"] = min(1, 0.35 * pos_short + 0.35 * fam_short + 0.3 * corr_p + (0.3 if no_stock else 0))
        mine, bench = self.btc_perf(w, a)
        p["marche"] = 0.0 if bench is None else min(1, max(0, (bench - mine) / 5))
        target_spec = brainmod.risk_profile(rules)["spec_target"]
        p["audace"] = min(1, max(0, (target_spec - a.get("spec_pct", 0)) / target_spec)) if target_spec else 0.0
        last_gain = max(a.get("last_record", a["born"]), a.get("last_gain", 0))
        p["faim"] = min(1, max(0, (w["clock"] - last_gain) / DAY))
        p["chute"] = min(1, max(0, (a["peak"] - eq) / max(1e-6, a["peak"]) * 4))
        a["pressures"] = {k: round(v, 3) for k, v in p.items()}
        total = sum(p[k] * wgt for k, _, wgt in self.PRESSURES) + (0.35 if margin < span * 0.15 else 0)
        return int(round(100 * min(1, total)))

    @staticmethod
    def trade_stats(w, agent_id=None):
        closed = [t for t in w["trades"] if t["side"] == "VENTE" and t.get("pnl") is not None
                  and (agent_id is None or t["agent"] == agent_id)]
        wins = [t for t in closed if t["pnl"] > 0]
        streak, kind = 0, None
        for t in reversed(closed):
            k = t["pnl"] > 0
            if kind is None:
                kind = k
            if k != kind:
                break
            streak += 1
        best = max(closed, key=lambda t: t["pnl"], default=None)
        worst = min(closed, key=lambda t: t["pnl"], default=None)
        return {"closed": len(closed), "wins": len(wins), "losses": len(closed) - len(wins),
                "win_rate": len(wins) / len(closed) * 100 if closed else None,
                "streak": streak, "streak_win": bool(kind) if kind is not None else None,
                "best": {"symbol": best["symbol"], "pnl": best["pnl"]} if best else None,
                "worst": {"symbol": worst["symbol"], "pnl": worst["pnl"]} if worst else None,
                "pnl": sum(t["pnl"] for t in closed)}

    SPEC_VOL = 1.2  # % de volatilité horaire au-delà duquel un actif est « spéculatif »

    def spec_pct(self, a, snap=None):
        """Part du capital placée sur des actifs très volatils (memecoins ou volatilité horaire forte)."""
        from .market import MEMECOINS
        eq = self.equity(a, snap)
        tot = 0.0
        for s_, p in a["positions"].items():
            x = (snap or {}).get("assets", {}).get(s_, {})
            vol = x.get("vol", p.get("last_vol", 0))
            if s_ in MEMECOINS or vol >= self.SPEC_VOL:
                tot += p["qty"] * x.get("price_eur", p.get("last_price_eur", p["avg_price_eur"]))
        return tot / max(eq, 1e-9) * 100

    def max_pos_pct(self, rules, a):
        bonus = (RANKS[a["rank"]]["pos_bonus"] if a["kind"] == "prime" else 0) + brainmod.risk_profile(rules)["pos_bonus"]
        return max(10, min(90, rules["max_position_pct"] + bonus))

    # ================================================================ cycle de vie
    def new_generation(self, mode, capital, source):
        cfg = self.cfg.get()
        rules = cfg["worlds"][mode]["rules"]
        with self.lock:
            w = self.W(mode)
            if self.prime(w):
                raise ValueError("Le bot est encore en vie.")
            capital = float(capital or rules["initial_capital"])
            if capital <= rules["death_threshold"]:
                raise ValueError(f"Le capital doit dépasser le seuil de mort ({rules['death_threshold']} €).")
            if source == "vault":
                if w["vault"]["balance"] + 1e-9 < capital:
                    raise ValueError("Le coffre ne contient pas assez d'argent.")
                w["vault"]["balance"] -= capital
                w["vault"]["history"].append({"t": w["clock"], "type": "naissance", "amount": -capital})
        if mode == "live":
            self._check_live_funds(mode, capital if source != "vault" else 0)
        with self.lock:
            w = self.W(mode)
            w["generation"] += 1
            g = w["generation"]
            aid = f"G{g}"
            w["agents"] = {k: v for k, v in w["agents"].items() if v["alive"]}  # on garde seulement les vivants
            w["agents"][aid] = self._agent(aid, f"NOVA-{g}", "prime", None, capital, rules["death_threshold"],
                                           rules["rent_per_day"], "", w)
            mem = bool(rules.get("memory_enabled", True))
            w["agents"][aid]["memory_on"] = mem
            w["agents"][aid]["wisdom_at_birth"] = copy.deepcopy(w.get("wisdom", [])) if mem else []
            w["agents"][aid]["born_real"] = time.time()
            w["prime_id"] = aid
            w["running"] = True
            w["paused_reason"] = ""
            w["day"] = ""
            self.event(w, "birth", f"Naissance de NOVA-{g} avec {capital:.2f} €. Seuil de mort : {rules['death_threshold']:.2f} €."
                       + (f" Il hérite de la sagesse de la lignée ({len(w['wisdom'])} leçon(s))." if mem and w.get("wisdom")
                          else " Mémoire des vies passées désactivée." if not mem else ""), aid)
            self.save()
        self.wake[mode].set()

    def _agent(self, aid, name, kind, parent, capital, threshold, rent, strategy, w):
        return {"id": aid, "name": name, "kind": kind, "parent": parent, "strategy": strategy, "alive": True,
                "born": w["clock"], "died": None, "cash_eur": capital, "positions": {}, "allocated": capital,
                "threshold": threshold, "rent_base": rent, "peak": capital, "xp": 0, "rank": 0,
                "mission": None, "missions_won": 0, "missions_lost": 0, "memory": [], "watchlist": [],
                "mood": "naissant", "last_thought": "", "stress": 0, "realized": 0.0, "rent_paid": 0.0,
                "brain_cost_eur": 0.0, "fine_until": 0, "fine_mult": 1.0, "immune_until": 0, "last_order_errors": [],
                "next_child": 1, "pressures": {}, "last_record": w["clock"], "mkt_ref": w.get("mkt_index"),
                "paliers_won": 0, "trophies": [], "idle_xp_lost": 0.0}

    def _check_live_funds(self, mode, extra):
        cfg = self.cfg.get()
        wc = cfg["worlds"][mode]
        if not wc.get("armed"):
            raise ValueError("Le mode réel n'est pas armé (onglet Réglages → Réel).")
        if not extra:
            return
        snap = self.snaps.get(mode) or {}
        eurusd = snap.get("eurusd") or 1.08
        try:
            b = make_broker(wc["broker"], cfg, wc["rules"])
            cash = b.cash_eur(eurusd)
        except Exception as e:
            raise ValueError(f"Impossible de vérifier le solde du broker : {e}")
        with self.lock:
            w = self.W(mode)
            needed = sum(max(0, a["cash_eur"]) for a in self.alive_agents(w)) + w["vault"]["balance"] + extra
        if cash + 0.01 < needed:
            raise ValueError(f"Le broker n'a que {cash:.2f} € disponibles, il en faut {needed:.2f} € "
                             f"(cash du bot + coffre + nouveau versement). Dépose de l'argent sur ton compte d'abord.")

    # ================================================================ actions utilisateur
    def start(self, mode):
        with self.lock:
            w = self.W(mode)
            if not self.prime(w):
                raise ValueError("Aucun bot vivant : lance une nouvelle génération.")
            if mode == "live" and not self.cfg.get()["worlds"]["live"].get("armed"):
                raise ValueError("Le mode réel n'est pas armé.")
            w["running"] = True
            w["paused_reason"] = ""
            w["day"] = ""
            self.event(w, "system", "Le bot est réveillé.")
            self.save()
        self.wake[mode].set()

    def pause(self, mode, reason="Mis en pause par le créateur."):
        with self.lock:
            w = self.W(mode)
            w["running"] = False
            w["paused_reason"] = reason
            self.event(w, "system", f"Pause : {reason}")
            self.save()

    def tick_now(self, mode):
        with self.lock:
            if not self.W(mode)["running"]:
                raise ValueError("Le bot est en pause.")
        self.W(mode)["last_tick_real"] = 0
        self.W(mode)["next_wake_real"] = 0
        self.wake[mode].set()

    def fund(self, mode, amount):
        amount = float(amount)
        if amount <= 0:
            raise ValueError("Montant invalide.")
        if mode == "live":
            self._check_live_funds(mode, amount)
        with self.lock:
            w = self.W(mode)
            a = self.prime(w)
            if not a:
                raise ValueError("Aucun bot vivant.")
            a["cash_eur"] += amount
            a["peak"] += amount
            a["allocated"] += amount
            w["day_start_equity"] += amount
            self.event(w, "vault", f"Le créateur injecte {amount:.2f} € {'fictifs' if mode == 'paper' else 'réels'} dans le bot.", a["id"])
            self.save()

    def vault_reinvest(self, mode, amount):
        amount = float(amount)
        with self.lock:
            w = self.W(mode)
            a = self.prime(w)
            if not a:
                raise ValueError("Aucun bot vivant : utilise le coffre pour lancer une nouvelle génération.")
            if amount <= 0 or amount > w["vault"]["balance"] + 1e-9:
                raise ValueError("Montant invalide ou supérieur au coffre.")
            w["vault"]["balance"] -= amount
            w["vault"]["history"].append({"t": w["clock"], "type": "réinvesti", "amount": -amount})
            a["cash_eur"] += amount
            a["peak"] += amount
            a["allocated"] += amount
            w["day_start_equity"] += amount
            self.event(w, "vault", f"{amount:.2f} € du coffre sont réinvestis dans le bot.", a["id"])
            self.save()

    def vault_withdraw(self, mode, amount):
        amount = float(amount)
        with self.lock:
            w = self.W(mode)
            if amount <= 0 or amount > w["vault"]["balance"] + 1e-9:
                raise ValueError("Montant invalide ou supérieur au coffre.")
            w["vault"]["balance"] -= amount
            w["vault"]["withdrawn"] += amount
            w["vault"]["history"].append({"t": w["clock"], "type": "retiré", "amount": -amount})
            self.event(w, "vault", f"Le créateur récupère {amount:.2f} € du coffre.")
            self.save()

    def reset(self, mode):
        if mode != "paper":
            raise ValueError("Le monde réel ne peut pas être réinitialisé depuis l'application.")
        with self.lock:
            self.state["worlds"]["paper"] = new_world("paper")
            self.save()

    def panic(self, mode):
        """Tout vendre et mettre en pause."""
        self.pause(mode, "Bouton d'urgence : tout est vendu.")
        cfg = self.cfg.get()
        wc = cfg["worlds"][mode]
        with self.tick_locks[mode]:
            broker = self._broker(mode, cfg)
            snap = self.snaps.get(mode)
            w = self.W(mode)
            for a in self.alive_agents(w):
                for sym in list(a["positions"]):
                    self._sell(w, a, sym, 1.0, broker, snap, "Urgence : vente forcée par le créateur", wc["rules"])
            self.save()

    # ================================================================ boucle
    def due_time(self, mode, cfg=None):
        """Heure réelle du prochain réveil : celle choisie par le bot, sinon la fréquence par défaut."""
        cfg = cfg or self.cfg.get()
        w = self.W(mode)
        if mode == "paper" and cfg["market"].get("offline_demo"):
            return w["last_tick_real"] + DEMO_TICK_SECONDS
        if w.get("next_wake_real"):
            return w["next_wake_real"]
        return w["last_tick_real"] + max(1, cfg["worlds"][mode]["rules"]["tick_minutes"]) * 60

    def force_wake(self, mode, within_seconds, reason):
        w = self.W(mode)
        target = time.time() + within_seconds
        if self.due_time(mode) > target:
            with self.lock:
                w["next_wake_real"] = target
                w["wake_reason"] = reason
                self.event(w, "system", f"Réveil anticipé : {reason}")
            self.wake[mode].set()

    def _loop(self, mode):
        while True:
            try:
                cfg = self.cfg.get()
                w = self.W(mode)
                due = self.due_time(mode, cfg)
                if w["running"] and time.time() >= due:
                    self.tick(mode)
                    continue
                wait = max(0.5, min(5, due - time.time())) if w["running"] else 5
                self.wake[mode].wait(wait)
                self.wake[mode].clear()
            except Exception:
                traceback.print_exc()
                time.sleep(5)

    def _broker(self, mode, cfg):
        wc = cfg["worlds"][mode]
        name = wc["broker"]
        allowed = PAPER_BROKERS if mode == "paper" else LIVE_BROKERS
        if name not in allowed:
            raise BrokerError(f"Le broker {name} n'est pas autorisé dans ce mode.")
        if mode == "paper" and cfg["market"].get("offline_demo"):
            return make_broker("sim", cfg, wc["rules"])
        b = make_broker(name, cfg, wc["rules"])
        if mode == "paper" and name != "sim" and wc["rules"].get("route_to_sim", True):
            return RoutingBroker(b, SimBroker(wc["rules"]))
        return b

    # ================================================================ tick
    def tick(self, mode):
        with self.tick_locks[mode]:
            try:
                self._tick(mode)
            except Exception as e:
                traceback.print_exc()
                with self.lock:
                    self.event(self.W(mode), "error", f"Erreur interne du cycle : {e}")
            finally:
                self.busy[mode] = ""
                with self.lock:
                    self.W(mode)["last_tick_real"] = time.time()
                    self.save()

    def _tick(self, mode):
        cfg = self.cfg.get()
        wc = cfg["worlds"][mode]
        rules = wc["rules"]
        demo = mode == "paper" and cfg["market"].get("offline_demo")
        w = self.W(mode)
        if not self.prime(w):
            with self.lock:
                w["running"] = False
            return
        if mode == "live" and not wc.get("armed"):
            self.pause(mode, "Le mode réel a été désarmé.")
            return

        with self.lock:
            w["next_wake_real"] = None
            w["planned_sleep"] = None

        # ---- 1. broker et actifs négociables
        try:
            broker = self._broker(mode, cfg)
        except Exception as e:
            broker = None
            with self.lock:
                self.event(w, "error", f"Broker indisponible, aucun ordre possible : {e}")
        allowed = None
        if broker and not demo:
            try:
                allowed = cached_tradable(broker)
            except Exception as e:
                with self.lock:
                    if w.get("tradable_error") != str(e)[:80]:
                        self.event(w, "error", f"Liste des actifs du broker indisponible, radar non filtré : {e}")
                    w["tradable_error"] = str(e)[:80]

        # ---- 2. marché
        self.busy[mode] = "Lecture du marché…"
        extra = {}
        for a in self.alive_agents(w):
            for s, p in a["positions"].items():
                extra[s] = p["type"]
            for s in a.get("watchlist", []):
                extra.setdefault(s, "auto")
        snap = self.market.snapshot(rules, extra, offline=demo, allowed=allowed)
        snap["us_only"] = bool((allowed or {}).get("stock_us_only"))
        snap["broker"] = broker.name if broker else None
        self.snaps[mode] = snap
        with self.lock:
            if snap["errors"] and snap["errors"] != w.get("last_errors"):
                self.event(w, "error", "Données de marché : " + " | ".join(snap["errors"][:4]))
            w["last_errors"] = snap["errors"]
        if not snap["assets"]:
            return

        # ---- 3. temps, loyer, valorisation, XP, missions
        now_real = time.time()
        with self.lock:
            if demo:
                elapsed = 3600.0
            else:
                last = w["last_tick_real"] or now_real
                planned = max(rules["tick_minutes"] * 60, w.get("planned_sleep") or 0)
                elapsed = min(now_real - last, planned * 2)
            w["clock"] += elapsed
            w["tick_count"] += 1
            self._update_market_index(w, snap)
            w["stocks_open"] = any(x["type"] == "stock" and x.get("open") for x in snap["assets"].values())
            dying = []
            for a in self.alive_agents(w):
                if not a.get("mkt_ref"):
                    a["mkt_ref"] = w["mkt_index"]
                # reliquats négligeables (moins de 0,50 €) : on les retire pour ne pas fausser le nombre de positions
                for sym_ in list(a["positions"]):
                    p_ = a["positions"][sym_]
                    px_ = snap["assets"].get(sym_, {}).get("price_eur", p_.get("last_price_eur", p_["avg_price_eur"]))
                    if p_["qty"] * px_ < 0.5 and not p_.get("sl_order"):
                        a["cash_eur"] += p_["qty"] * px_
                        del a["positions"][sym_]
                a.setdefault("last_record", a["born"])
                for s, p in a["positions"].items():
                    if s in snap["assets"]:
                        p["last_price_eur"] = snap["assets"][s]["price_eur"]
                        p["last_vol"] = snap["assets"][s].get("vol", 0)
                rent = self.rent_rate(w, a) * elapsed / DAY
                if rent > 0:
                    a["cash_eur"] -= rent
                    a["rent_paid"] += rent
                    w["vault"]["balance"] += rent
                eq = self.equity(a)
                if eq <= a["threshold"]:
                    dying.append(a["id"])
                    continue
                if eq > a["peak"]:
                    gain = eq - a["peak"]
                    a["peak"] = eq
                    if gain > 0.005 * eq:
                        a["last_record"] = w["clock"]
                    if a["kind"] == "prime":
                        self._add_xp(w, a, gain * XP_PER_EUR)
                    else:
                        p = w["agents"].get(a["parent"])
                        if p and p["alive"]:
                            self._add_xp(w, p, gain * XP_PER_EUR * 0.25)
                if a["kind"] == "prime":
                    self._missions(w, a, eq, rules)
                    # pression « cash dormant » : l'XP fond tant que l'argent ne travaille pas
                    if self.exposure_pct(a, eq) < rules.get("target_exposure_pct", 80) - 20:
                        lost = rules.get("idle_xp_penalty_per_hour", 2) * elapsed / 3600
                        if lost > 0 and a["xp"] > 0:
                            a["idle_xp_lost"] = a.get("idle_xp_lost", 0) + min(lost, a["xp"])
                            self._add_xp(w, a, -lost)
                self._diversity(w, a, snap, demo)
                a["spec_pct"] = self.spec_pct(a, snap)
                a["stress"] = self.stress(w, a, eq, rules)
            # journée et perte max
            day = dt.datetime.fromtimestamp(w["clock"]).strftime("%Y-%m-%d")
            tot = self.total_equity(w)
            if w["day"] != day:
                w["day"], w["day_start_equity"] = day, tot
        for aid in dying:
            self._die(w, w["agents"][aid], "Capital sous le seuil de mort", broker, snap, cfg)
        if not self.prime(w):
            self._record(w)
            with self.lock:
                w["running"] = False
            return
        with self.lock:
            tot = self.total_equity(w)
            if w["day_start_equity"] > 0 and (w["day_start_equity"] - tot) / w["day_start_equity"] * 100 >= rules["max_daily_loss_pct"]:
                self._record(w)
                self.pause(mode, f"Perte journalière maximale atteinte ({rules['max_daily_loss_pct']} %). Relance-le quand tu veux.")
                return

        # ---- 3. couvrir un cash négatif (loyer) en vendant
        for a in self.alive_agents(w):
            if a["cash_eur"] < 0 and a["positions"] and broker:
                biggest = max(a["positions"], key=lambda s: a["positions"][s]["qty"] * a["positions"][s].get("last_price_eur", 0))
                val = a["positions"][biggest]["qty"] * a["positions"][biggest].get("last_price_eur", 0)
                part = min(1.0, (-a["cash_eur"] * 1.3 + 1) / max(val, 1e-9))
                self._sell(w, a, biggest, part, broker, snap, "Vente forcée : le loyer a vidé mon cash", rules)

        # ---- 4. réflexes TP/SL avec les prix du cycle (après vérification des stops chez le broker)
        self._protect_sync(w, broker, snap, rules)
        if broker:
            prices = {s: x["price_eur"] for s, x in snap["assets"].items()}
            self._reflexes(w, broker, snap, prices, rules)

        # ---- 5. décisions
        for a in list(self.alive_agents(w)):
            if not a["alive"]:
                continue
            self.busy[mode] = f"{a['name']} réfléchit…"
            self._decide(mode, w, a, snap, broker, cfg, demo)

        self._protect_sync(w, broker, snap, rules)
        with self.lock:
            for a in self.alive_agents(w):
                self._diversity(w, a, snap, demo)
                a["spec_pct"] = self.spec_pct(a, snap)
                a["stress"] = self.stress(w, a, self.equity(a, snap), rules)
        self._record(w)

    def _record(self, w):
        with self.lock:
            p = self.prime(w)
            w["history"].append([w["clock"], round(self.total_equity(w), 4), round(self.equity(p), 4) if p else 0,
                                 round(w["vault"]["balance"], 4), p["stress"] if p else 100, time.time()])
            if len(w["history"]) > 4000:
                w["history"] = w["history"][:2000:2] + w["history"][2000:]

    def _add_xp(self, w, a, xp):
        old = a["rank"]
        a["xp"] = max(0, a["xp"] + xp)
        a["rank"] = rank_of(a["xp"])
        if a["rank"] > old:
            r = RANKS[a["rank"]]
            perks = [f"loyer ×{r['rent_mult']}", f"position max {r['pos_bonus']:+d} pts"]
            if r["brain"] != RANKS[old]["brain"]:
                perks.append("cerveau amélioré")
            if r["spawn"] and not RANKS[old]["spawn"]:
                perks.append("peut créer des sous-agents")
            self.event(w, "rank", f"PROMOTION ! {a['name']} devient « {r['name']} » ({', '.join(perks)}).", a["id"])

    @staticmethod
    def palier_steps(rules):
        try:
            steps = [float(x) for x in str(rules.get("palier_steps", "")).split(",") if x.strip()]
        except ValueError:
            steps = []
        return steps or [5, 10, 20, 35, 50, 75, 100, 150, 200, 300, 500, 900]

    def _reward_profit(self, w, a, pnl, sym, rules):
        """Récompense un bénéfice encaissé (pas seulement un nouveau record), avec bonus de série."""
        xp = pnl * rules.get("profit_xp_per_eur", 15)
        from .market import MEMECOINS
        buy = next((t for t in reversed(w["trades"]) if t["agent"] == a["id"] and t["symbol"] == sym and t["side"] == "ACHAT"), None)
        spec = sym in MEMECOINS or bool(buy and buy.get("spec"))
        mult = brainmod.risk_profile(rules)["xp_mult"] if spec else 1.0
        xp *= mult
        st = self.trade_stats(w, a["id"])
        bonus = 0
        if st["streak_win"] and st["streak"] >= 2:
            bonus = min(50, rules.get("streak_xp_bonus", 10) * (st["streak"] - 1))
        a["last_gain"] = w["clock"]
        a["profit_xp"] = a.get("profit_xp", 0) + xp + bonus
        target = a
        if a["kind"] == "agent":
            parent = w["agents"].get(a["parent"] or "")
            target = parent if parent and parent["alive"] else None
            xp, bonus = xp * 0.25, bonus * 0.25
        if target:
            self._add_xp(w, target, xp + bonus)
        self.event(w, "rank", f"Bénéfice encaissé sur {sym} : +{pnl:.2f} € → +{xp + bonus:.0f} XP"
                   + (f" (×{mult:g} : trade spéculatif)" if mult > 1 else "")
                   + (f" (dont {bonus:.0f} de bonus pour {st['streak']} gains d'affilée)" if bonus else "") + ".", a["id"])

    def _missions(self, w, a, eq, rules):
        steps = self.palier_steps(rules)
        m = a.get("mission")
        if m and m["status"] == "active":
            if eq >= m["target"]:
                m["status"] = "won"
                m["ended"] = w["clock"]
                a["missions_won"] += 1
                a["paliers_won"] = a.get("paliers_won", 0) + 1
                a["palier_idx"] = m.get("idx", 0) + 1
                a["immune_until"] = w["clock"] + DAY
                xp = 100 + 50 * m.get("idx", 0)
                self._add_xp(w, a, xp)
                a.setdefault("trophies", []).append({"t": w["clock"], "label": m["label"]})
                self.event(w, "mission", f"PALIER FRANCHI : {m['label']} ! +{xp:.0f} XP, 24 h sans loyer et un trophée.", a["id"])
            elif w["clock"] >= m["deadline"]:
                m["status"] = "lost"
                m["ended"] = w["clock"]
                a["missions_lost"] += 1
                a["fine_until"] = w["clock"] + 2 * DAY
                a["fine_mult"] = 1.5
                self._add_xp(w, a, -MISSION_XP_FAIL)
                self.event(w, "mission", f"PALIER RATÉ : {m['label']}. −{MISSION_XP_FAIL} XP et loyer ×1,5 pendant 48 h. Nouvelle tentative.", a["id"])
        m = a.get("mission")
        if not m or m["status"] != "active":
            idx = a.get("palier_idx", 0)
            while idx < len(steps) - 1 and eq >= a["allocated"] * (1 + steps[idx] / 100):
                idx += 1
            a["palier_idx"] = idx
            pct = steps[min(idx, len(steps) - 1)]
            days = min(10, 2 + idx)
            target = round(a["allocated"] * (1 + pct / 100), 2)
            a["mission"] = {"status": "active", "idx": idx, "pct": pct,
                            "label": f"Palier {idx + 1} : {target:.2f} € (+{pct:g} % sur la naissance) en {days} jours",
                            "target": target, "start": w["clock"], "deadline": w["clock"] + days * DAY,
                            "start_equity": eq}
            self.event(w, "mission", f"Nouvel objectif — {a['mission']['label']}.", a["id"])

    # ================================================================ réflexes (sans IA)
    def _reflexes(self, w, broker, snap, prices, rules):
        """Vend automatiquement les positions qui touchent leur prise de profit ou leur stop-loss."""
        fired = 0
        for a in list(self.alive_agents(w)):
            for sym in list(a["positions"]):
                p = a["positions"].get(sym)
                px = prices.get(sym)
                if not p or not px:
                    continue
                p["last_price_eur"] = px
                chg = (px / p["avg_price_eur"] - 1) * 100
                tp, sl = p.get("tp_pct"), p.get("sl_pct")
                why = None
                if tp and chg >= tp:
                    why = f"Réflexe : prise de profit +{tp:g} % atteinte ({chg:+.1f} %)"
                elif sl and chg <= -sl:
                    why = f"Réflexe : stop-loss −{sl:g} % touché ({chg:+.1f} %)"
                if why:
                    self._sell(w, a, sym, 1.0, broker, snap, why, rules)
                    if sym not in a["positions"]:
                        fired += 1
        return fired

    def reflex_check(self, mode):
        """Appelé toutes les minutes : vérifie les TP/SL avec les prix du moment, sans appeler Claude."""
        cfg = self.cfg.get()
        rules = cfg["worlds"][mode]["rules"]
        w = self.W(mode)
        if not w["running"] or (mode == "paper" and cfg["market"].get("offline_demo")):
            return
        if not self.tick_locks[mode].acquire(blocking=False):
            return
        try:
            held = {s: p["type"] for a in self.alive_agents(w) for s, p in a["positions"].items()}
            if not held:
                return
            snap = self.snaps.get(mode) or {}
            eurusd = snap.get("eurusd") or 1.08
            prices = self.market.quick_prices(held, eurusd)
            if not prices:
                return
            broker = self._broker(mode, cfg)
            snap2 = dict(snap, assets={s: dict(snap.get("assets", {}).get(s, {}), price_eur=px) for s, px in prices.items()},
                         eurusd=eurusd)
            snap2.setdefault("stocks_open", snap.get("stocks_open", True))
            self._protect_sync(w, broker, snap2, rules)
            fired = self._reflexes(w, broker, snap2, prices, rules)
            if fired:
                # du cash vient d'être libéré : le bot se réveille dans les 2 minutes pour le réinvestir
                self.force_wake(mode, 120, "un réflexe a vendu, du cash est à réinvestir")
            else:
                limit = rules.get("wake_move_pct", 5)
                for a in self.alive_agents(w):
                    for sym, p in a["positions"].items():
                        ref, px = p.get("think_price"), prices.get(sym)
                        if ref and px and abs(px / ref - 1) * 100 >= limit:
                            self.force_wake(mode, 60, f"{sym} a bougé de {(px / ref - 1) * 100:+.1f} % depuis sa dernière pensée")
                            p["think_price"] = px
                            break
            self.save()
        except Exception as e:
            with self.lock:
                self.event(w, "error", f"Réflexes : {e}")
        finally:
            self.tick_locks[mode].release()

    # ================================================================ mort
    def _die(self, w, a, cause, broker, snap, cfg, to_parent=True):
        rules = cfg["worlds"][w["mode"]]["rules"]
        if not a["alive"]:
            return
        for sym in list(a["positions"]):
            if broker:
                self._sell(w, a, sym, 1.0, broker, snap, "Liquidation à la mort", rules)
        words, lesson = "", ""
        if a["kind"] == "prime":
            for c in self.alive_agents(w):
                if c["parent"] == a["id"]:
                    self._die(w, c, "La lignée s'éteint avec son parent", broker, snap, cfg, to_parent=False)
            words, life_lessons, final_value = self._reflect_and_learn(w, a, cause, cfg)
            lesson = life_lessons[0] if life_lessons else ""
        with self.lock:
            a["alive"] = False
            a["died"] = w["clock"]
            rest = self.equity(a)  # positions éventuellement non vendues (broker en échec) comptées à leur valeur
            if a["positions"]:
                self.event(w, "error", f"Positions de {a['name']} non liquidées : vends-les manuellement chez ton broker : "
                           + ", ".join(a["positions"]), a["id"])
            parent = w["agents"].get(a["parent"] or "")
            if a["kind"] == "agent" and to_parent and parent and parent["alive"]:
                parent["cash_eur"] += a["cash_eur"]
                dest = f"retournent à {parent['name']}"
            else:
                w["vault"]["balance"] += max(0, a["cash_eur"])
                w["vault"]["history"].append({"t": w["clock"], "type": f"restes de {a['name']}", "amount": max(0, a["cash_eur"])})
                dest = "rejoignent le coffre"
            a["cash_eur"] = 0.0 if not a["positions"] else a["cash_eur"]
            self.event(w, "death", f"† {a['name']} est mort ({cause}). Les {rest:.2f} € restants {dest}."
                       + (f" Derniers mots : « {words} »" if words else ""), a["id"])
            if a["kind"] == "prime":
                life = self.build_life(w, a, cfg)
                life.update({"cause": cause, "last_words": words, "lesson": lesson, "lessons": life_lessons,
                             "final_value": round(final_value, 2), "died_real": time.time()})
                w["cemetery"].append(life)
                # au-delà de 30 vies, on allège les plus anciennes (le résumé reste)
                for old in w["cemetery"][:-30]:
                    old["trades"], old["thoughts"] = old.get("trades", [])[-50:], []
            self.save()

    def build_life(self, w, a, cfg):
        """Toutes les données d'une vie (génération), pour l'archive, les rapports et les exports."""
        gen = livesmod.gen_of(a["id"])
        trades = livesmod.life_trades(w["trades"], gen)
        equity = livesmod.life_equity(w["history"], a["born"], a.get("died"))
        alive = a["alive"]
        final = self.equity(a) if alive else (equity[-1][1] if equity else a["allocated"])
        _, btc = self.btc_perf(w, a)
        mine = (final / max(1e-9, a["allocated"]) - 1) * 100
        return {"id": a["id"], "name": a["name"], "generation": gen, "born": a["born"], "died": None if alive else a.get("died"),
                "born_real": a.get("born_real"), "days": ((w["clock"] if alive else a.get("died") or w["clock"]) - a["born"]) / DAY,
                "allocated": a["allocated"], "threshold": a["threshold"], "peak": a["peak"], "final_value": round(final, 2),
                "rank": RANKS[a["rank"]]["name"], "missions": f"{a['missions_won']} franchis / {a['missions_lost']} ratés",
                "memory_on": a.get("memory_on", True), "wisdom_at_birth": a.get("wisdom_at_birth", []),
                "model": self._model_for(a, cfg), "vs_market": (mine - btc) if btc is not None else None,
                "holdings": {s_: round(p["qty"] * p.get("last_price_eur", p["avg_price_eur"]), 2) for s_, p in a["positions"].items()},
                "stats": livesmod.life_stats(trades, equity, a["allocated"]), "equity": equity,
                "trades": trades[-500:], "thoughts": livesmod.life_thoughts(w["events"], gen)}

    def _reflect_and_learn(self, w, a, cause, cfg):
        """À la mort : bilan complet de la vie (5 meilleurs / 5 pires trades…), 5 à 10 leçons,
        puis fusion dans la sagesse de la lignée (10 leçons au plus) si la mémoire était activée."""
        c = cfg["claude"]
        gen = livesmod.gen_of(a["id"])
        trades = livesmod.life_trades(w["trades"], gen)
        equity = livesmod.life_equity(w["history"], a["born"])
        final_value = self.equity(a)
        stats = livesmod.life_stats(trades, equity, a["allocated"])
        days = (w["clock"] - a["born"]) / DAY
        demo = w["mode"] == "paper" and cfg["market"].get("offline_demo")
        if not c["api_key"] or demo:
            words = "Je n'ai pas été assez prudent."
            lessons = ["Couper les pertes plus tôt.", "Ne jamais tout miser sur une seule idée."]
            if stats["worst"]:
                lessons.append(f"Se méfier des trades comme {stats['worst']['symbol']} ({stats['worst']['pnl']:+.2f} €).")
        else:
            try:
                words, lessons, usage = livesmod.reflect(c["api_key"], c["models"]["base"], a, gen, cause, stats, trades, days, final_value)
                self._charge_usage(w, None, c, c["models"]["base"], usage, 1.08)
            except Exception as e:
                words, lessons = "…", []
                with self.lock:
                    self.event(w, "error", f"Bilan de fin de vie impossible : {e}", a["id"])
        if a.get("memory_on", True) and lessons:
            merged, usage = livesmod.merge_wisdom(None if demo else c["api_key"], c["models"]["base"],
                                                  w.get("wisdom", []), lessons, gen)
            if usage:
                self._charge_usage(w, None, c, c["models"]["base"], usage, 1.08)
            with self.lock:
                w["wisdom"] = merged
                w.setdefault("wisdom_history", []).append({"t": time.time(), "gen": gen, "core": copy.deepcopy(merged)})
                w["wisdom_history"] = w["wisdom_history"][-60:]
                self.event(w, "rank", f"{a['name']} a tiré {len(lessons)} leçon(s) de sa vie. La sagesse de la lignée compte "
                           f"maintenant {len(merged)} leçon(s).", a["id"])
        return words, lessons, final_value

    # ------------------------------------------------------------ rapports et exports
    def _lives(self, mode):
        cfg = self.cfg.get()
        with self.lock:
            w = copy.deepcopy(self.W(mode))
        out = list(w["cemetery"])
        p = self.prime(w)
        if p:
            out.append(self.build_life(w, p, cfg))
        for l in out:  # anciennes archives (avant cette version) : compléter les champs manquants
            if "days" not in l:
                l["days"] = ((l.get("died") or l.get("born", 0)) - l.get("born", 0)) / DAY
            if "equity" not in l:
                l["equity"] = livesmod.life_equity(w["history"], l.get("born", 0), l.get("died"))
            if "trades" not in l:
                l["trades"] = livesmod.life_trades(w["trades"], l.get("generation"))
            if "stats" not in l:
                l["stats"] = livesmod.life_stats(l["trades"], l["equity"], l.get("allocated", 0))
            l.setdefault("thoughts", [])
            if "lessons" not in l:
                l["lessons"] = [l["lesson"]] if l.get("lesson") else []
            if "final_value" not in l:
                l["final_value"] = l["equity"][-1][1] if l["equity"] else None
        return out, w

    def report(self, mode, gen=None):
        lives, w = self._lives(mode)
        label = "Simulation" if mode == "paper" else "Réel"
        if gen is None:
            return livesmod.report_all_html(lives, w.get("wisdom", []), w.get("wisdom_history", []), label)
        life = next((l for l in lives if l.get("generation") == gen), None)
        if not life:
            raise ValueError("Génération introuvable")
        return livesmod.report_life_html(life, label)

    def export(self, mode, gen=None):
        lives, w = self._lives(mode)
        if gen is not None:
            lives = [l for l in lives if l.get("generation") == gen]
            if not lives:
                raise ValueError("Génération introuvable")
        return livesmod.export_zip(lives, w.get("wisdom", []), w.get("wisdom_history", []))

    # ================================================================ décision
    def _context(self, w, a, snap, rules, cfg):
        eq = self.equity(a, snap)
        rent = self.rent_rate(w, a)
        margin = eq - a["threshold"]
        r = RANKS[a["rank"]]
        nxt = RANKS[a["rank"] + 1] if a["rank"] + 1 < len(RANKS) else None
        L = [f"=== ÉTAT — jour {(w['clock'] - a['born']) / DAY:.2f} de ta vie, cycle {w['tick_count']} ===",
             f"Valeur totale : {eq:.2f} € | Cash : {a['cash_eur']:.2f} € | Seuil de mort : {a['threshold']:.2f} € | "
             f"Marge avant la mort : {margin:.2f} € ({margin / max(eq, 1e-9) * 100:.1f} %)",
             f"Stress : {a['stress']}/100 | Loyer actuel : {rent:.2f} €/jour"
             + (f" (survie sans aucun gain : {margin / rent:.1f} jours)" if rent > 0 else " (immunité active)"),
             f"Record : {a['peak']:.2f} € | Gains réalisés : {a['realized']:+.2f} € | Loyer payé : {a['rent_paid']:.2f} €"]
        if margin < (a["allocated"] - a["threshold"]) * 0.25:
            L.append(f"!!! ZONE CRITIQUE : tu es à {margin:.2f} € de la mort. Chaque erreur peut être la dernière. !!!")
        # --- les pressions, chiffrées
        pr = a.get("pressures", {})
        expo = self.exposure_pct(a, eq)
        mine, btc = self.btc_perf(w, a)
        hours_no_record = (w["clock"] - max(a.get("last_record", a["born"]), a.get("last_gain", 0))) / 3600
        L.append("TES PRESSIONS (0 = calme, 100 = insupportable) :")
        labels = {k: lbl for k, lbl, _ in self.PRESSURES}
        details = {
            "survie": f"marge {margin:.2f} €",
            "cash": f"exposition {expo:.0f} % (objectif ≥ {rules.get('target_exposure_pct', 80)} %)"
                    + (f" — tu PERDS {rules.get('idle_xp_penalty_per_hour', 2)} XP/heure" if expo < rules.get('target_exposure_pct', 80) - 20 else ""),
            "diversif": (f"{len(a['positions'])} position(s) (objectif ≥ {rules.get('target_positions', 3)}), "
                         f"famille(s) : {', '.join(a.get('families_held') or []) or 'aucune'} (objectif ≥ {rules.get('target_families', 2)})"
                         + (f", corrélation moyenne {a['corr']:+.2f}" + (" → tes positions bougent ENSEMBLE, diversification illusoire" if a["corr"] > 0.6 else "")
                            if a.get("corr") is not None else "")
                         + (" — une bourse est ouverte et tu ne détiens AUCUNE action/ETF" if w.get("stocks_open") and rules.get("stock_when_open", True)
                            and rules.get("allow_stocks", True) and not any(x["type"] == "stock" for x in a["positions"].values()) else "")),
            "marche": (f"toi {mine:+.2f} % depuis ta naissance vs le marché {btc:+.2f} % (panier à parts égales de tout le radar) → "
                       + ("tu le BATS" if mine >= btc else f"tu as {btc - mine:.2f} points de RETARD")) if btc is not None else "référence en cours de calcul",
            "faim": f"{hours_no_record:.1f} h sans nouveau record ni bénéfice encaissé",
            "palier": "voir objectif ci-dessous", "loyer": f"{rent:.2f} €/jour", "chute": f"{(a['peak'] - eq):.2f} € sous ton record",
            "audace": (f"poche spéculative (memecoins, actifs à plus de {self.SPEC_VOL} % de volatilité horaire) : "
                       f"{a.get('spec_pct', 0):.0f} % de ton capital, objectif ≥ {brainmod.risk_profile(rules)['spec_target']} % "
                       f"(style {brainmod.risk_profile(rules)['label']} ; bénéfices spéculatifs ×{brainmod.risk_profile(rules)['xp_mult']:g} en XP)"),
        }
        for k, lbl, _ in self.PRESSURES:
            if k in pr:
                L.append(f"  {lbl} : {pr[k] * 100:.0f} — {details.get(k, '')}")
        st = self.trade_stats(w, a["id"])
        if st["closed"]:
            L.append(f"TON BILAN : {st['wins']} gagnés / {st['losses']} perdus ({st['win_rate']:.0f} %), "
                     f"série en cours : {st['streak']} {'victoire(s)' if st['streak_win'] else 'défaite(s)'}, "
                     f"meilleur trade {st['best']['symbol']} {st['best']['pnl']:+.2f} €, pire {st['worst']['symbol']} {st['worst']['pnl']:+.2f} €")
        if a["kind"] == "prime":
            L.append(f"Rang : {r['name']} ({a['xp']:.0f} XP)" + (f" — prochain : {nxt['name']} à {nxt['xp']} XP" if nxt else " — rang maximal")
                     + f" | Paliers franchis : {a.get('paliers_won', 0)}")
            m = a.get("mission")
            if m and m["status"] == "active":
                L.append(f"OBJECTIF EN COURS — {m['label']} — reste {(m['deadline'] - w['clock']) / 3600:.1f} h, "
                         f"progression {(eq - m['start_equity']) / max(1e-9, m['target'] - m['start_equity']) * 100:.0f} %")
            kids = [c for c in self.alive_agents(w) if c["parent"] == a["id"]]
            can = r["spawn"] and len(kids) < rules["max_agents"]
            L.append(f"Création de sous-agents : {'AUTORISÉE' if can else 'non'} ({len(kids)}/{rules['max_agents']}). "
                     "Capital d'un agent : entre 10 € et 50 % de ton cash.")
            if kids:
                L.append("SOUS-AGENTS :")
                for c in kids:
                    L.append(f"  [{c['id']}] {c['name']} — « {c['strategy']} » — valeur {self.equity(c, snap):.2f} € "
                             f"(alloué {c['allocated']:.2f} €, seuil {c['threshold']:.2f} €)")
        if a["kind"] == "prime":
            L.append(f"RÉVEIL : tu choisis quand tu te réveilles (prochain_reveil_min, entre {rules.get('wake_min_minutes', 5)} et "
                     f"{rules.get('wake_max_minutes', 240)} min). Chaque réveil coûte un appel à ton cerveau"
                     + (" — que TU paies" if cfg["claude"].get("bot_pays_brain") else "")
                     + f". Tu seras réveillé d'office si un réflexe vend, si une position bouge de plus de {rules.get('wake_move_pct', 5)} %, "
                     "ou 30 min avant la deadline de ton palier.")
            if w.get("wake_minutes"):
                L.append(f"La dernière fois, tu avais choisi de dormir {w['wake_minutes']} min" + (f" (« {w.get('wake_reason')} »)" if w.get("wake_reason") else "") + ".")
        L.append(f"Défaut si tu ne précises rien à l'achat : TP +{rules.get('default_tp_pct', 12)} %, SL −{rules.get('default_sl_pct', 7)} %.")
        L.append(f"LIMITES : position max {self.max_pos_pct(rules, a)} % de ta valeur par actif, ordre max {rules['max_order_eur']:.2f} €, "
                 f"ordre min {'5' if 'binance' in cfg['worlds'][w['mode']]['broker'] and not snap.get('offline') else '1'} €. "
                 "Tu peux trader TOUT actif que ton broker accepte, même absent du radar : utilise l'outil `chercher` pour le trouver.")
        if snap.get("us_only"):
            L.append("ATTENTION : ton broker actuel ne permet de trader que les actions américaines. Les bourses européennes et "
                     "asiatiques sont donc masquées, ce n'est pas un manque de données.")
        exs = snap.get("exchanges") or {}
        if exs:
            L.append("BOURSES : " + " | ".join(f"{e['name'].split(' (')[0]} {'OUVERTE' if e['open'] else 'fermée'} ({e['hours']})"
                                                for e in exs.values()) + " | Crypto : 24 h/24.")
        L.append("POSITIONS :" if a["positions"] else "POSITIONS : aucune")
        for s, p in a["positions"].items():
            px = snap["assets"].get(s, {}).get("price_eur", p.get("last_price_eur", p["avg_price_eur"]))
            L.append(f"  {s} ({p['type']}) qté {p['qty']:.6g} | prix moyen {fmt_price(p['avg_price_eur'])} € | actuel {fmt_price(px)} € | "
                     f"valeur {p['qty'] * px:.2f} € | P&L {(px / p['avg_price_eur'] - 1) * 100:+.2f} %"
                     + (f" | réflexes TP +{p['tp_pct']:g} % / SL −{p['sl_pct']:g} %"
                        + (" (SL aussi déposé chez le broker)" if p.get("sl_order") else "") if p.get("tp_pct")
                        else " | AUCUN réflexe : ajoute-les avec `reflexes`, sans racheter"))
        if a["last_order_errors"]:
            L.append("ORDRES REFUSÉS AU CYCLE PRÉCÉDENT : " + " ; ".join(a["last_order_errors"]))
        if a["memory"]:
            L.append("TA MÉMOIRE (notes récentes) :")
            L += [f"  - {m}" for m in a["memory"][-8:]]
        if a["kind"] == "prime" and a.get("memory_on", True) and (a.get("wisdom_at_birth") or w["cemetery"]):
            deaths = sum(1 for g in w["cemetery"])
            L.append(f"SAGESSE DE TES VIES PASSÉES (ta lignée est morte {deaths} fois) :")
            L += [f"  - {x['text']} (gén {x['gen']})" for x in a.get("wisdom_at_birth", [])]
            L += [f"  · {livesmod.past_life_line(g)}" for g in w["cemetery"][-6:] if g.get("died")]
        mine = [t for t in w["trades"] if t["agent"] == a["id"]][-8:]
        if mine:
            L.append("TES DERNIERS ORDRES :")
            for t in mine:
                L.append(f"  {t['side']} {t['symbol']} {t['eur']:.2f} € @ {fmt_price(t['price_eur'])}"
                         + (f" (résultat {t['pnl']:+.2f} €)" if t.get("pnl") is not None else ""))
        fam = asset_families(snap)
        groups = {}
        for sym_, x in snap["assets"].items():
            groups.setdefault(fam.get(sym_, "autres"), []).append((sym_, x))
        order = ["grosses cryptos", "autres cryptos", "memecoins", "indices", "secteurs", "matières premières et obligations",
                 "actions US", "actions Europe", "actions Asie"]
        L.append("VUE D'ENSEMBLE DU MARCHÉ (toutes familles ; aucun actif n'est privilégié, l'ordre des listes ne veut rien dire) :")
        for g in order + [g for g in groups if g not in order]:
            items = groups.get(g)
            if not items:
                continue
            ch = [x["ch24h"] for _, x in items]
            best = max(items, key=lambda kv: kv[1]["ch24h"])
            worst = min(items, key=lambda kv: kv[1]["ch24h"])
            L.append(f"  {g} ({len(items)}) : moyenne 24 h {sum(ch) / len(ch):+.2f} %, 7 j {sum(x['ch7d'] for _, x in items) / len(items):+.2f} %, "
                     f"{sum(1 for c in ch if c > 0)} en hausse / {sum(1 for c in ch if c <= 0)} en baisse, "
                     f"meilleur {best[0]} {best[1]['ch24h']:+.1f} %, pire {worst[0]} {worst[1]['ch24h']:+.1f} %")
        L.append("DÉTAIL PAR FAMILLE (uniquement des actifs négociables chez ton broker ; prix en €, variations en %, "
                 "volatilité = écart-type horaire sur 24 h) — symbole | prix | 1h | 24h | 7j | volat :")
        for g in order + [g for g in groups if g not in order]:
            items = groups.get(g)
            if not items:
                continue
            L.append(f"  [{g}]")
            for sym_, x in sorted(items):
                L.append(f"    {sym_} | {fmt_price(x['price_eur'])} | {x['ch1h']:+.2f} | {x['ch24h']:+.2f} | {x['ch7d']:+.2f} | {x['vol']:.2f}"
                         + ("" if x.get("open", True) else " | bourse fermée"))
        return "\n".join(L)

    def _model_for(self, a, cfg):
        c = cfg["claude"]
        tier = RANKS[a["rank"]]["brain"] if (a["kind"] == "prime" and c.get("brain_upgrade_reward")) else "base"
        return c["models"].get(tier) or c["models"]["base"]

    def _charge_usage(self, w, a, c, model, usage, eurusd):
        inp, out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        price = c.get("pricing", {}).get(model, [3.0, 15.0])
        cost = inp / 1e6 * price[0] + out / 1e6 * price[1]
        with self.lock:
            u = w["api_usage"]
            u["calls"] += usage.get("calls", 1)
            u["input_tokens"] += inp
            u["output_tokens"] += out
            u["cost_usd"] += cost
            if a is not None and c.get("bot_pays_brain"):
                eur = cost / (eurusd or 1.08)
                a["cash_eur"] -= eur
                a["brain_cost_eur"] += eur
        return cost

    def _skill_handler(self, w, a, snap, rules, cfg, demo):
        """Exécute les outils facultatifs que le bot choisit de consulter."""
        def kind_of(sym):
            if sym in snap["assets"]:
                return snap["assets"][sym]["type"]
            if sym in a["positions"]:
                return a["positions"][sym]["type"]
            return "crypto"

        def handler(name, inp):
            sym = str(inp.get("symbole", "")).upper().strip().replace("/USD", "").replace("USDT", "")
            if name == "simuler":
                try:
                    tp, sl = float(inp.get("tp_pct")), float(inp.get("sl_pct"))
                except (TypeError, ValueError):
                    return "simuler : tp_pct et sl_pct doivent être des nombres."
                tp, sl = min(300, max(0.2, tp)), min(60, max(0.2, sl))
                horizon = inp.get("horizon_h") or 24
                closes = self.market.series(sym, kind_of(sym), offline=demo)
                res = skills.simulate(closes or [], tp, sl, float(horizon), seed=hash((sym, int(time.time() // 3600))))
                fee = rules.get("sim_fee_pct", 0.1) + rules.get("sim_slippage_pct", 0.05)
                return skills.format_sim(sym, res, tp, sl, fee)
            if name == "news":
                if demo:
                    return "News indisponibles en démo hors-ligne (marché synthétique)."
                keys = next((cfg["brokers"][k] for k in ("alpaca_paper", "alpaca_live")
                             if cfg["brokers"][k].get("key") and cfg["brokers"][k].get("secret")), None)
                return skills.fetch_news(sym, kind_of(sym), keys)
            if name == "chercher":
                q = str(inp.get("requete", "")).strip()
                if not q:
                    return "chercher : précise un nom ou un symbole."
                if demo:
                    hits = [s_ for s_ in snap["assets"] if q.upper() in s_.upper()]
                    return "Démo hors-ligne : seuls les actifs du marché synthétique existent. " + (", ".join(hits) or "aucun résultat")
                res = self.market.search(q, snap.get("eurusd") or 1.08)
                if isinstance(res, str):
                    return res
                if not res:
                    return f"Aucun actif trouvé pour « {q} »."
                lines = [f"RÉSULTATS pour « {q} » (achète avec le symbole exact ; s'il n'est pas dans ton radar, il y sera ajouté) :"]
                for r in res:
                    extra_ = ""
                    if "prix_eur" in r:
                        extra_ = f" — {r['prix_eur']:.6g} €, 24 h {r['ch24h']:+.1f} %, volume {r['volume_m']:.0f} M$"
                    if "ouverte" in r:
                        extra_ += " — bourse ouverte" if r["ouverte"] else " — bourse fermée"
                    lines.append(f"  {r['symbole']} | {r['nom']} | {r['type']} | {r['bourse']}{extra_}")
                try:
                    us_only = getattr(self._broker(w["mode"], cfg), "stock_us_only", False)
                except Exception:
                    us_only = False
                if us_only:
                    lines.append("  Attention : ton broker actuel n'accepte que les actions américaines (sans suffixe).")
                return "\n".join(lines)
            if name == "scanner":
                series = {}
                for s_, x in snap["assets"].items():
                    cl = self.market.series(s_, x["type"], offline=demo)
                    if cl:
                        series[s_] = cl
                return skills.scan(series, snap["assets"])
            return f"Outil inconnu : {name}"
        return handler

    def _decide(self, mode, w, a, snap, broker, cfg, demo):
        rules = cfg["worlds"][mode]["rules"]
        c = cfg["claude"]
        view = {"positions": a["positions"], "cash_eur": a["cash_eur"], "stress": a["stress"]}
        model = "démo"
        consulted = []
        try:
            if demo:
                d = brainmod.demo_decide(view, snap)
            elif not c["api_key"]:
                with self.lock:
                    self.event(w, "error", "Aucune clé API Claude : le bot ne peut pas penser. Ajoute-la dans Connexions.", a["id"])
                return
            else:
                model = self._model_for(a, cfg)
                if a["kind"] == "prime":
                    system = brainmod.SYSTEM_PRIME.format(name=a["name"], gen=w["generation"], initial=a["allocated"],
                                                          threshold=a["threshold"], rent=a["rent_base"], creator="ton créateur",
                                                          target_exp=rules.get("target_exposure_pct", 80),
                                                          idle_ok=100 - rules.get("target_exposure_pct", 80),
                                                          target_pos=rules.get("target_positions", 3),
                                                          target_fam=rules.get("target_families", 2),
                                                          risk_text=brainmod.risk_profile(rules)["text"])
                else:
                    parent = w["agents"].get(a["parent"], {})
                    system = brainmod.SYSTEM_AGENT.format(risk_text=brainmod.risk_profile(rules)["text"],
                                                          name=a["name"], parent=parent.get("name", "?"), gen=w["generation"],
                                                          strategy=a["strategy"], initial=a["allocated"],
                                                          threshold=a["threshold"], rent=a["rent_base"])
                d, usage, consulted = brainmod.decide_with_tools(
                    c["api_key"], model, system, self._context(w, a, snap, rules, cfg), int(c.get("max_tokens", 1500)),
                    skills.TOOLS, self._skill_handler(w, a, snap, rules, cfg, demo))
                self._charge_usage(w, a, c, model, usage, snap.get("eurusd"))
        except Exception as e:
            with self.lock:
                self.event(w, "error", f"{a['name']} n'a pas pu penser : {e}", a["id"])
            return

        orders = d.get("ordres") or []
        with self.lock:
            a["mood"] = (d.get("humeur") or "")[:40]
            a["last_thought"] = d.get("pensee") or ""
            summary = ", ".join(f"{o.get('action')} {o.get('symbole')}" for o in orders) or "aucun ordre"
            wk = d.get("prochain_reveil_min")
            self.event(w, "thought", a["last_thought"], a["id"],
                       {"mood": a["mood"], "orders": summary, "model": model, "stress": a["stress"],
                        "wake": wk if (a["kind"] == "prime" and not demo) else None,
                        "wake_reason": (d.get("raison_reveil") or "")[:200], "tools": consulted})
            if d.get("memoire"):
                a["memory"].append(d["memoire"][:300])
                a["memory"] = a["memory"][-30:]
            for s in (d.get("surveiller") or [])[:10]:
                s = str(s).upper().strip().replace("/USD", "").replace("USDT", "")
                if s and s not in a["watchlist"]:
                    a["watchlist"] = (a["watchlist"] + [s])[-15:]
            if d.get("message_au_createur"):
                self.event(w, "message", d["message_au_createur"][:600], a["id"])
            a["last_order_errors"] = []

        if broker:
            sells = [o for o in orders if o.get("action") == "vendre"]
            buys = [o for o in orders if o.get("action") == "acheter"]
            for o in sells:
                sym = str(o.get("symbole", "")).upper().strip()
                if sym not in a["positions"]:
                    a["last_order_errors"].append(f"vendre {sym} : aucune position")
                    continue
                part = o.get("part", 1)
                try:
                    part = min(1.0, max(0.01, float(part if part is not None else 1)))
                except (TypeError, ValueError):
                    part = 1.0
                self._sell(w, a, sym, part, broker, snap, o.get("raison", ""), rules)
            for o in buys:
                self._buy(w, a, o, broker, snap, rules, cfg)

        # modifier les réflexes de positions existantes, sans passer d'ordre
        for r in (d.get("reflexes") or [])[:20]:
            sym = str(r.get("symbole", "")).upper().strip()
            p = a["positions"].get(sym)
            if not p:
                a["last_order_errors"].append(f"réflexes {sym} : aucune position")
                continue
            try:
                if r.get("tp_pct") is not None:
                    p["tp_pct"] = round(min(300, max(1, float(r["tp_pct"]))), 2)
                if r.get("sl_pct") is not None:
                    p["sl_pct"] = round(min(40, max(1, float(r["sl_pct"]))), 2)
            except (TypeError, ValueError):
                a["last_order_errors"].append(f"réflexes {sym} : valeurs invalides")
                continue
            with self.lock:
                self.event(w, "trade", f"Réflexes de {sym} réglés : TP +{p.get('tp_pct', 0):g} %, SL −{p.get('sl_pct', 0):g} %.", a["id"])
        # prix de référence pour détecter un mouvement brutal avant le prochain réveil
        for sym, p in a["positions"].items():
            if sym in snap["assets"]:
                p["think_price"] = snap["assets"][sym]["price_eur"]

        # le bot principal choisit l'heure de son prochain réveil
        if a["kind"] == "prime" and not demo and d.get("prochain_reveil_min") is not None:
            try:
                mins = float(d["prochain_reveil_min"])
            except (TypeError, ValueError):
                mins = rules["tick_minutes"]
            lo, hi = rules.get("wake_min_minutes", 5), rules.get("wake_max_minutes", 240)
            mins = min(hi, max(lo, mins))
            note = ""
            m = a.get("mission")
            if m and m.get("status") == "active":
                left_min = (m["deadline"] - w["clock"]) / 60 - 30
                if left_min < mins:
                    mins = max(lo, left_min)
                    note = " (raccourci : deadline du palier proche)"
            with self.lock:
                w["next_wake_real"] = time.time() + mins * 60
                w["planned_sleep"] = mins * 60
                w["wake_reason"] = (str(d.get("raison_reveil") or "")[:200]) + note
                w["wake_minutes"] = round(mins)

        if a["kind"] == "prime":
            if d.get("rappeler_agent"):
                kid = w["agents"].get(str(d["rappeler_agent"]).strip())
                if kid and kid["alive"] and kid["parent"] == a["id"]:
                    self._die(w, kid, f"Rappelé par {a['name']}", broker, snap, cfg)
            if d.get("creer_agent"):
                self._spawn(w, a, d["creer_agent"], rules)

    def _spawn(self, w, a, spec, rules):
        with self.lock:
            kids = [c for c in self.alive_agents(w) if c["parent"] == a["id"]]
            try:
                cap = float(spec.get("capital_eur", 0))
            except (TypeError, ValueError):
                cap = 0
            if not RANKS[a["rank"]]["spawn"]:
                a["last_order_errors"].append("création d'agent refusée : rang insuffisant")
                return
            if len(kids) >= rules["max_agents"]:
                a["last_order_errors"].append("création d'agent refusée : nombre maximum atteint")
                return
            if cap < 10 or cap > a["cash_eur"] * 0.5:
                a["last_order_errors"].append(f"création d'agent refusée : capital {cap:.2f} € hors limites (10 € à 50 % du cash)")
                return
            aid = f"{a['id']}-A{a['next_child']}"
            a["next_child"] += 1
            name = (str(spec.get("nom") or f"Agent {aid}"))[:30]
            rent = rules["rent_per_day"] * rules["agent_rent_ratio"] * cap / max(1, rules["initial_capital"])
            a["cash_eur"] -= cap
            w["agents"][aid] = self._agent(aid, name, "agent", a["id"], cap, round(cap * 0.6, 2), rent,
                                           str(spec.get("strategie", ""))[:300], w)
            self.event(w, "spawn", f"{a['name']} crée le sous-agent {name} avec {cap:.2f} € — stratégie : « {spec.get('strategie', '')} »", aid)

    # ================================================================ ordres
    def _buy(self, w, a, o, broker, snap, rules, cfg):
        sym = str(o.get("symbole", "")).upper().strip().replace("/USD", "").replace("USDT", "")
        x = snap["assets"].get(sym)
        if not x and not snap.get("offline"):
            try:
                x = self.market.quote(sym, snap["eurusd"])
            except Exception:
                x = None
            if x:
                snap["assets"][sym] = x
                if sym not in a["watchlist"]:
                    a["watchlist"] = (a["watchlist"] + [sym])[-15:]
        err = None
        try:
            amt = float(o.get("montant_eur") or 0)
        except (TypeError, ValueError):
            amt = 0
        if not x:
            err = "actif introuvable (vérifie le symbole avec `chercher`)"
        elif x["type"] == "stock" and not x.get("open", snap.get("stocks_open")):
            err = "sa bourse est fermée en ce moment"
        elif x["type"] == "stock" and getattr(broker, "stock_us_only", False) and exchange_of(sym) != "US":
            err = "ton broker actuel ne trade que les actions américaines (le simulateur interne, lui, accepte tout)"
        elif x["type"] not in getattr(broker, "supports", {"crypto", "stock"}):
            err = f"le broker ne gère pas les actifs de type {x['type']}"
        if not err:
            eq = self.equity(a, snap)
            held = a["positions"].get(sym, {}).get("qty", 0) * x["price_eur"]
            room = eq * self.max_pos_pct(rules, a) / 100 - held
            capped = min(amt, a["cash_eur"] - 0.01, rules["max_order_eur"], room)
            minimum = 5.0 if broker.name.startswith("binance") else 1.0
            if capped < minimum:
                err = f"montant possible {max(0, capped):.2f} € < minimum {minimum:.0f} € (cash, limite de position ou d'ordre)"
            amt_final = capped
        if err:
            a["last_order_errors"].append(f"acheter {sym} : {err}")
            with self.lock:
                self.event(w, "error", f"Ordre refusé — acheter {sym} : {err}", a["id"])
            return
        try:
            f = broker.buy(sym, x["type"], amt_final, x["price_eur"], snap["eurusd"])
        except Exception as e:
            a["last_order_errors"].append(f"acheter {sym} : {e}")
            with self.lock:
                self.event(w, "error", f"Échec d'achat {sym} : {e}", a["id"])
            return
        def pct(v, default, lo, hi):
            try:
                v = float(v)
            except (TypeError, ValueError):
                v = default
            return round(min(hi, max(lo, v)), 2)
        tp = pct(o.get("tp_pct"), rules.get("default_tp_pct", 12), 1, 300)
        sl = pct(o.get("sl_pct"), rules.get("default_sl_pct", 7), 1, 40)
        with self.lock:
            a["cash_eur"] -= amt_final
            p = a["positions"].get(sym)
            if p:
                cost = p["qty"] * p["avg_price_eur"] + amt_final
                p["qty"] += f["qty"]
                p["avg_price_eur"] = cost / p["qty"]
            else:
                a["positions"][sym] = {"qty": f["qty"], "avg_price_eur": amt_final / f["qty"], "type": x["type"],
                                       "opened": w["clock"], "last_price_eur": x["price_eur"]}
            a["positions"][sym]["tp_pct"], a["positions"][sym]["sl_pct"] = tp, sl
            if f.get("venue"):
                a["positions"][sym]["venue"] = f["venue"]
            from .market import MEMECOINS
            t = {"spec": bool(sym in MEMECOINS or x.get("vol", 0) >= self.SPEC_VOL),
                 "t": w["clock"], "real": time.time(), "agent": a["id"], "side": "ACHAT", "symbol": sym, "qty": f["qty"], "price_eur": f["price_eur"],
                 "eur": amt_final, "fee": f["fee_eur"], "pnl": None, "reason": (o.get("raison") or "")[:200], "ref": f["ref"]}
            self._log_trade(w, t)
            self.event(w, "trade", f"ACHAT {sym} — {amt_final:.2f} € à {fmt_price(f['price_eur'])} € (TP +{tp:g} %, SL −{sl:g} %). {t['reason']}", a["id"])

    def _sell(self, w, a, sym, part, broker, snap, reason, rules):
        p = a["positions"].get(sym)
        if not p:
            return
        x = (snap or {}).get("assets", {}).get(sym)
        price = x["price_eur"] if x else p.get("last_price_eur", p["avg_price_eur"])
        if p["type"] == "stock" and not (x.get("open") if x and "open" in x else exchange_open(exchange_of(sym))):
            a["last_order_errors"].append(f"vendre {sym} : sa bourse est fermée")
            return
        if p.get("sl_order") and getattr(broker, "supports_protect", False):
            try:
                st = broker.cancel(p["sl_order"])
            except Exception as e:
                a["last_order_errors"].append(f"vendre {sym} : annulation du stop chez le broker impossible ({e})")
                return
            if st.get("filled_qty", 0) > 0:
                self._reconcile_stop(w, a, sym, st, (snap or {}).get("eurusd", 1.08))
                if sym not in a["positions"]:
                    return
                p = a["positions"][sym]
            p.pop("sl_order", None)
            p.pop("sl_stop_usd", None)
        qty = p["qty"] * part
        try:
            f = broker.sell(sym, p["type"], qty, price, (snap or {}).get("eurusd", 1.08))
        except Exception as e:
            a["last_order_errors"].append(f"vendre {sym} : {e}")
            with self.lock:
                self.event(w, "error", f"Échec de vente {sym} : {e}", a["id"])
            return
        with self.lock:
            sold = min(f["qty"], p["qty"])
            proceeds = sold * f["price_eur"] - f["fee_eur"]
            cost = sold * p["avg_price_eur"]
            pnl = proceeds - cost
            a["cash_eur"] += proceeds
            a["realized"] += pnl
            p["qty"] -= sold
            if part >= 0.999 or p["qty"] * price < 0.01:
                del a["positions"][sym]
            t = {"t": w["clock"], "real": time.time(), "agent": a["id"], "side": "VENTE", "symbol": sym, "qty": sold,
                 "price_eur": f["price_eur"], "eur": proceeds, "fee": f["fee_eur"], "pnl": pnl,
                 "reason": (reason or "")[:200], "ref": f["ref"]}
            self._log_trade(w, t)
            self.event(w, "trade", f"VENTE {sym} — {proceeds:.2f} € ({pnl:+.2f} €). {t['reason']}", a["id"])
            if pnl > 0.005:
                self._reward_profit(w, a, pnl, sym, rules or self.rules(w["mode"]))

    # ------------------------------------------------------------ stops gardés chez le broker
    def _reconcile_stop(self, w, a, sym, st, eurusd):
        """Le stop déposé chez le broker a été exécuté (souvent pendant que NOVA était éteint) : on met le registre à jour."""
        p = a["positions"].get(sym)
        if not p:
            return
        sold = min(p["qty"], st.get("filled_qty", 0))
        if sold <= 0:
            return
        px = (st.get("filled_avg_price") or 0) / (eurusd or 1.08)
        with self.lock:
            proceeds = sold * px
            pnl = proceeds - sold * p["avg_price_eur"]
            a["cash_eur"] += proceeds
            a["realized"] += pnl
            p["qty"] -= sold
            if p["qty"] * px < 0.5 or p["qty"] < (p["qty"] + sold) * 0.02:
                del a["positions"][sym]  # reliquat négligeable (frais prélevés en quantité) : position close
            else:
                p.pop("sl_order", None)
                p.pop("sl_stop_usd", None)
            t = {"t": w["clock"], "real": time.time(), "agent": a["id"], "side": "VENTE", "symbol": sym, "qty": sold,
                 "price_eur": px, "eur": proceeds, "fee": 0.0, "pnl": pnl,
                 "reason": "Stop-loss exécuté chez le broker", "ref": "stop"}
            self._log_trade(w, t)
            self.event(w, "trade", f"STOP CHEZ LE BROKER : {sym} vendu {proceeds:.2f} € ({pnl:+.2f} €). Le filet de sécurité a fonctionné.", a["id"])

    def _protect_sync(self, w, broker, snap, rules):
        """Chaque position avec un stop-loss a aussi un ordre stop déposé chez le broker, au bon prix.
        Vérifie au passage si un de ces stops a été exécuté."""
        if not broker or not getattr(broker, "supports_protect", False) or not rules.get("broker_stops", True):
            return
        eurusd = (snap or {}).get("eurusd") or 1.08
        for a in list(self.alive_agents(w)):
            for sym in list(a["positions"]):
                p = a["positions"].get(sym)
                if not p:
                    continue
                if hasattr(broker, "protects") and not broker.protects(sym, p["type"]):
                    continue
                try:
                    if p.get("sl_order"):
                        st = broker.order_status(p["sl_order"])
                        if st.get("status") == "filled" or (st.get("filled_qty", 0) > 0 and st.get("status") in ("canceled", "expired", "done_for_day")):
                            self._reconcile_stop(w, a, sym, st, eurusd)
                            continue
                        if st.get("status") in ("canceled", "expired", "rejected", "done_for_day"):
                            p.pop("sl_order", None)
                    if not p.get("sl_pct"):
                        continue
                    stop = p["avg_price_eur"] * (1 - p["sl_pct"] / 100) * eurusd
                    if p.get("sl_order") and abs(stop - p.get("sl_stop_usd", 0)) / stop < 0.003:
                        continue  # déjà en place au bon prix
                    if p.get("sl_order"):
                        st = broker.cancel(p["sl_order"])
                        p.pop("sl_order", None)
                        if st.get("filled_qty", 0) > 0:
                            self._reconcile_stop(w, a, sym, st, eurusd)
                            continue
                    qty = min(p["qty"], broker.position_qty(sym, p["type"]))
                    if qty <= 0:
                        continue
                    p["sl_order"] = broker.place_stop(sym, p["type"], qty, stop)
                    p["sl_stop_usd"] = stop
                    p.pop("sl_error", None)
                except Exception as e:
                    msg = str(e)[:160]
                    if p.get("sl_error") != msg:
                        p["sl_error"] = msg
                        with self.lock:
                            self.event(w, "error", f"Stop chez le broker impossible pour {sym} : {msg}", a["id"])

    def _log_trade(self, w, t):
        w["trades"].append(t)
        if len(w["trades"]) > 1000:
            del w["trades"][:200]

    # ================================================================ vue pour l'interface
    def view(self, mode):
        cfg = self.cfg.get()
        rules = cfg["worlds"][mode]["rules"]
        with self.lock:
            w = copy.deepcopy(self.W(mode))
        snap = self.snaps.get(mode)
        agents = []
        for a in w["agents"].values():
            eq = self.equity(a, snap) if a["alive"] else 0
            r = RANKS[a["rank"]]
            nxt = RANKS[a["rank"] + 1] if a["rank"] + 1 < len(RANKS) else None
            rent = self.rent_rate(w, a) if a["alive"] else 0
            pos = []
            for s, p in a["positions"].items():
                px = snap["assets"][s]["price_eur"] if snap and s in snap["assets"] else p.get("last_price_eur", p["avg_price_eur"])
                pos.append({"symbol": s, "type": p["type"], "qty": p["qty"], "avg": p["avg_price_eur"], "price": px,
                        "tp": p.get("tp_pct"), "sl": p.get("sl_pct"), "broker_stop": bool(p.get("sl_order")),
                        "venue": p.get("venue"),
                            "value": p["qty"] * px, "pnl_pct": (px / p["avg_price_eur"] - 1) * 100,
                            "pnl": p["qty"] * (px - p["avg_price_eur"])})
            agents.append({**{k: a[k] for k in ("id", "name", "kind", "parent", "strategy", "alive", "born", "died", "cash_eur",
                                             "allocated", "threshold", "peak", "xp", "mood", "last_thought", "stress",
                                             "realized", "rent_paid", "brain_cost_eur", "mission", "missions_won",
                                             "missions_lost", "memory", "watchlist", "rent_base")},
                          **{"equity": eq, "positions": pos, "rent_now": rent, "rank_name": r["name"], "rank": a["rank"],
                             "next_rank": nxt, "rank_floor": r["xp"],
                             "runway_days": (eq - a["threshold"]) / rent if rent > 0 else None,
                             "immune": a.get("immune_until", 0) > w["clock"], "fined": a.get("fine_until", 0) > w["clock"],
                             "max_pos_pct": self.max_pos_pct(rules, a), "model": self._model_for(a, cfg),
                             "can_spawn": r["spawn"], "pressures": a.get("pressures", {}),
                             "families_held": a.get("families_held", []), "corr": a.get("corr"),
                             "spec_pct": a.get("spec_pct", 0),
                             "exposure": self.exposure_pct(a, eq) if a["alive"] else 0,
                             "btc_perf": self.btc_perf(w, a)[1] if a["alive"] else None,
                             "my_perf": self.btc_perf(w, a)[0] if a["alive"] else None,
                             "stats": self.trade_stats(w, a["id"]), "paliers_won": a.get("paliers_won", 0),
                             "trophies": a.get("trophies", []), "idle_xp_lost": a.get("idle_xp_lost", 0),
                             "last_record": a.get("last_record", a["born"])}})
        demo = mode == "paper" and cfg["market"].get("offline_demo")
        period = DEMO_TICK_SECONDS if demo else rules["tick_minutes"] * 60
        market = []
        if snap:
            for s, x in sorted(snap["assets"].items(), key=lambda kv: -abs(kv[1]["ch24h"]))[:40]:
                market.append({"symbol": s, **{k: x[k] for k in ("type", "price_eur", "ch1h", "ch24h", "ch7d", "vol", "spark")}})
        return {
            "mode": mode, "running": w["running"], "paused_reason": w["paused_reason"], "generation": w["generation"],
            "prime_id": w["prime_id"], "agents": agents, "vault": w["vault"], "history": w["history"][-1500:],
            "events": w["events"][-250:], "trades": w["trades"][-150:], "cemetery": [{k: v for k, v in g.items() if k not in ("trades", "equity", "thoughts", "wisdom_at_birth")} for g in w["cemetery"]],
            "lessons": w["lessons"], "wisdom": w.get("wisdom", []), "wisdom_history_len": len(w.get("wisdom_history", [])),
            "memory_on": (self.prime(w) or {}).get("memory_on", True),
            "clock": w["clock"], "tick_count": w["tick_count"], "api_usage": w["api_usage"],
            "next_tick_in": max(0, self.due_time(mode, cfg) - time.time()) if w["running"] else None,
            "wake_reason": w.get("wake_reason") or "", "wake_minutes": w.get("wake_minutes"),
            "busy": self.busy[mode], "demo": bool(demo), "market": market,
            "stocks_open": snap["stocks_open"] if snap else None, "eurusd": snap["eurusd"] if snap else None,
            "exchanges": snap.get("exchanges") if snap else None,
            "total_equity": sum(a["equity"] for a in agents if a["alive"]), "day_start_equity": w["day_start_equity"],
            "ranks": RANKS, "arm_phrase": LIVE_ARM_PHRASE,
            "pressure_defs": [{"key": k, "label": l, "weight": wt} for k, l, wt in self.PRESSURES],
            "stats": self.trade_stats(w),
        }
