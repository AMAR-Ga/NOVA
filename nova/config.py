"""Configuration et persistance de NOVA (tout est stocké localement dans data/)."""
import copy
import json
import os
import threading

import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEGACY_DATA_DIR = os.path.join(ROOT, "data")


def _data_dir():
    """Dossier fixe, indépendant du dossier du programme : une mise à jour de NOVA ne perd plus rien.
    Par défaut Documents/NOVA-data (modifiable avec la variable d'environnement NOVA_DATA)."""
    if os.environ.get("NOVA_DATA"):
        return os.path.abspath(os.path.expanduser(os.environ["NOVA_DATA"]))
    home = os.path.expanduser("~")
    docs = os.path.join(home, "Documents")
    return os.path.join(docs if os.path.isdir(docs) else home, "NOVA-data")


DATA_DIR = _data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")


def migrate_legacy_data():
    """Copie l'ancien dossier data/ (à côté du programme) vers le dossier fixe, une seule fois."""
    if os.path.exists(CONFIG_PATH) or not os.path.exists(os.path.join(LEGACY_DATA_DIR, "config.json")):
        return False
    os.makedirs(DATA_DIR, exist_ok=True)
    for name in ("config.json", "state.json"):
        src = os.path.join(LEGACY_DATA_DIR, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(DATA_DIR, name))
    return True

SECRET_FIELDS = ("api_key", "key", "secret", "pin_hash")
MASK = "••••••••"

DEFAULT_RULES = {
    "initial_capital": 50.0,        # € de départ d'une génération
    "death_threshold": 30.0,        # € : en dessous, le bot meurt
    "rent_per_day": 0.50,           # € prélevés chaque jour vers le coffre
    "tick_minutes": 15,             # fréquence de réflexion du bot
    "max_position_pct": 40,         # % max du capital sur un seul actif (avant bonus de rang)
    "max_order_eur": 25.0,          # montant max d'un ordre
    "max_daily_loss_pct": 25,       # perte journalière qui met le bot en pause
    "allow_crypto": True,
    "allow_stocks": True,
    "sim_fee_pct": 0.10,            # frais simulés par ordre
    "sim_slippage_pct": 0.05,       # glissement simulé
    "max_agents": 3,                # sous-agents simultanés max
    "agent_rent_ratio": 0.5,        # loyer d'un sous-agent = loyer × ratio × (capital agent / capital initial)
    "universe_size": 30,            # nb de cryptos les plus échangées montrées au bot (+ les principaux memecoins)
    # --- pressions et ambitions
    "target_exposure_pct": 80,      # part du capital qui doit être investie (sinon : pression « cash dormant »)
    "target_positions": 3,          # nombre de positions visé (sinon : pression « diversification »)
    "target_families": 2,           # familles d'actifs différentes visées (grosses cryptos, autres cryptos, actions, indices…)
    "stock_when_open": True,        # pression pour tenir au moins une action/ETF quand la bourse américaine est ouverte
    "idle_xp_penalty_per_hour": 2,  # XP perdus par heure quand trop de cash dort
    "palier_steps": "5,10,20,35,50,75,100,150,200,300,500,900",  # paliers en % au-dessus du capital de naissance
    # --- réflexes automatiques (sans IA)
    "default_tp_pct": 12,           # prise de profit si le bot n'en donne pas
    "default_sl_pct": 7,            # stop-loss si le bot n'en donne pas
    "reflex_seconds": 60,           # fréquence de vérification des TP/SL
    "route_to_sim": True,           # simulation : ce que le broker de démo ne sait pas trader passe par le simulateur interne
    "broker_stops": True,           # déposer aussi le stop-loss chez le broker (Alpaca) : actif même ordinateur éteint
    # --- réveil choisi par le bot
    "wake_min_minutes": 5,          # le bot ne peut pas se réveiller plus souvent
    "wake_max_minutes": 240,        # ni dormir plus longtemps
    "wake_move_pct": 5,             # réveil forcé si une position bouge de plus de X % depuis sa dernière pensée
    # --- appétit pour le risque : prudent | equilibre | agressif | kamikaze
    "risk_profile": "equilibre",
    # --- mémoire entre les vies
    "memory_enabled": True,         # la prochaine génération hérite de la sagesse de la lignée
    # --- récompenses
    "profit_xp_per_eur": 15,        # XP par euro de bénéfice encaissé (vente gagnante)
    "streak_xp_bonus": 10,          # XP en plus par trade gagnant d'affilée (à partir du 2e)
}

DEFAULT_CONFIG = {
    "claude": {
        "api_key": "",
        "models": {
            "base": "claude-haiku-5-5",
            "upgrade1": "claude-sonnet-5-5",
            "upgrade2": "claude-opus-5-5",
        },
        "brain_upgrade_reward": True,   # récompense : un cerveau plus puissant en montant de rang
        "bot_pays_brain": False,        # le coût de l'API est déduit du capital du bot
        # Prix en $ par million de tokens (entrée, sortie) — à vérifier sur la page tarifs d'Anthropic
        "pricing": {
            "claude-haiku-5-5": [1.0, 5.0],
            "claude-sonnet-5-5": [3.0, 15.0],
            "claude-opus-5-5": [5.0, 25.0],
        },
        "max_tokens": 1500,
    },
    "brokers": {
        "alpaca_paper": {"key": "", "secret": ""},
        "alpaca_live": {"key": "", "secret": ""},
        "binance_testnet": {"key": "", "secret": ""},
        "binance_live": {"key": "", "secret": ""},
    },
    "worlds": {
        "paper": {"broker": "sim", "rules": dict(copy.deepcopy(DEFAULT_RULES), risk_profile="agressif")},
        "live": {"broker": "alpaca_live", "armed": False,
                 "rules": dict(copy.deepcopy(DEFAULT_RULES), max_order_eur=10.0, max_daily_loss_pct=15, risk_profile="prudent")},
    },
    "market": {"offline_demo": False},
    # Accès depuis un autre appareil (téléphone) : désactivé par défaut, protégé par un code PIN
    "remote": {"enabled": False, "pin_hash": "", "read_only": False},
}


def deep_merge(base, override):
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _atomic_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _read(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None


class ConfigStore:
    def __init__(self):
        self.lock = threading.RLock()
        self.data = deep_merge(DEFAULT_CONFIG, _read(CONFIG_PATH) or {})
        self.save()

    def save(self):
        with self.lock:
            _atomic_write(CONFIG_PATH, self.data)

    def get(self):
        with self.lock:
            return copy.deepcopy(self.data)

    def masked(self):
        """Copie de la config pour l'interface : les secrets sont masqués."""
        def walk(d):
            if isinstance(d, dict):
                return {k: (MASK if (k in SECRET_FIELDS and v) else walk(v)) for k, v in d.items()}
            return d
        with self.lock:
            return walk(copy.deepcopy(self.data))

    def update(self, patch):
        """Fusionne un patch venant de l'interface. Un secret masqué ou vide n'écrase pas l'existant."""
        def clean(d):
            if not isinstance(d, dict):
                return d
            out = {}
            for k, v in d.items():
                if k in SECRET_FIELDS and (v == MASK or v is None):
                    continue
                if k in SECRET_FIELDS and isinstance(v, str):
                    v = v.strip()
                out[k] = clean(v)
            return out
        with self.lock:
            # le flag "armed" du réel ne se change que via la procédure d'armement
            patch = clean(patch)
            live = patch.get("worlds", {}).get("live", {})
            live.pop("armed", None)
            self.data = deep_merge(self.data, patch)
            self.save()

    def set_armed(self, value):
        with self.lock:
            self.data["worlds"]["live"]["armed"] = bool(value)
            self.save()


def load_state():
    return _read(STATE_PATH)


def save_state(state):
    _atomic_write(STATE_PATH, state)
