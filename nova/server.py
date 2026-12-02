"""Serveur local de NOVA : interface web + API JSON. Écoute uniquement sur 127.0.0.1."""
import hashlib
import hmac
import json
import mimetypes
import socket
import os
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import brain as brainmod
from .brokers import BROKER_LABELS, LIVE_BROKERS, PAPER_BROKERS, make_broker
from .config import DATA_DIR, ROOT, ConfigStore, migrate_legacy_data
from .engine import LIVE_ARM_PHRASE, Engine

WEB = os.path.join(ROOT, "web")


class App:
    def __init__(self):
        if migrate_legacy_data():
            print(f"  Anciennes données copiées vers {DATA_DIR}")
        self.cfg = ConfigStore()
        self.engine = Engine(self.cfg)

    def state(self, mode):
        v = self.engine.view(mode)
        v["config"] = self.cfg.masked()
        v["brokers"] = {"labels": BROKER_LABELS, "paper": PAPER_BROKERS, "live": LIVE_BROKERS}
        return v

    def action(self, body):
        mode = body.get("mode", "paper")
        if mode not in ("paper", "live"):
            raise ValueError("Mode inconnu")
        e = self.engine
        act = body.get("action")
        amt = body.get("amount")
        if act == "start":
            e.start(mode)
        elif act == "pause":
            e.pause(mode)
        elif act == "tick":
            e.tick_now(mode)
        elif act == "panic":
            threading.Thread(target=e.panic, args=(mode,), daemon=True).start()
            return "Vente d'urgence lancée, le bot est en pause."
        elif act == "fund":
            e.fund(mode, amt)
        elif act == "reinvest":
            e.vault_reinvest(mode, amt)
        elif act == "withdraw":
            e.vault_withdraw(mode, amt)
        elif act == "newgen":
            e.new_generation(mode, amt, body.get("source", "new"))
        elif act == "reset":
            e.reset(mode)
        elif act == "arm":
            if (body.get("phrase") or "").strip().upper() != LIVE_ARM_PHRASE:
                raise ValueError(f"Tape exactement : {LIVE_ARM_PHRASE}")
            self.cfg.set_armed(True)
            return "Mode réel armé."
        elif act == "disarm":
            self.cfg.set_armed(False)
            e.pause("live", "Mode réel désarmé.")
            return "Mode réel désarmé."
        else:
            raise ValueError("Action inconnue")
        return "OK"

    def test(self, body):
        cfg = self.cfg.get()
        target = body.get("target")
        if target == "claude":
            if not cfg["claude"]["api_key"]:
                raise ValueError("Aucune clé API Claude enregistrée.")
            return "Claude répond : " + brainmod.test_key(cfg["claude"]["api_key"], cfg["claude"]["models"]["base"])
        if target in BROKER_LABELS:
            ok, msg = make_broker(target, cfg, cfg["worlds"]["paper"]["rules"]).test()
            return msg
        if target == "market":
            snap = self.engine.market.snapshot(cfg["worlds"]["paper"]["rules"], {}, offline=False)
            n = len(snap["assets"])
            return f"{n} actifs reçus (EUR/USD {snap['eurusd']:.4f})." + (" Alertes : " + " | ".join(snap["errors"][:3]) if snap["errors"] else "")
        raise ValueError("Cible de test inconnue")


def lan_ip():
    """Adresse de l'ordinateur sur le réseau local (aucune donnée n'est envoyée)."""
    try:
        so = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        so.connect(("10.255.255.255", 1))
        ip = so.getsockname()[0]
        so.close()
        return ip
    except OSError:
        return "127.0.0.1"


def hash_pin(pin):
    return hashlib.sha256(("nova-pin:" + pin).encode()).hexdigest()


def session_token(pin_hash):
    return hmac.new(pin_hash.encode(), b"nova-session-v1", hashlib.sha256).hexdigest()


LOGIN_PAGE = """<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>NOVA — connexion</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#F5F5F7;font-family:-apple-system,"Segoe UI",Inter,sans-serif;color:#1D1D1F}
@media(prefers-color-scheme:dark){body{background:#000;color:#F5F5F7}.box{background:#1C1C1E!important}input{background:#2C2C2E!important;color:#F5F5F7}}
.box{background:#fff;border-radius:20px;padding:32px 28px;width:min(340px,90vw);text-align:center;box-shadow:0 4px 20px rgba(0,0,0,.06)}
h1{font-size:24px;margin:0 0 6px}p{color:#6E6E73;font-size:14px;margin:0 0 20px}
input{width:100%;box-sizing:border-box;font-size:22px;letter-spacing:.3em;text-align:center;padding:12px;border-radius:12px;border:0;background:#F0F0F2}
button{margin-top:14px;width:100%;border:0;border-radius:980px;padding:13px;font-size:16px;font-weight:600;background:#0071E3;color:#fff}
.err{color:#D70015;margin-top:12px;font-size:14px}</style></head><body>
<form class="box" method="post" action="/login"><h1>NOVA</h1><p>Entre le code PIN choisi dans les réglages.</p>
<input name="pin" type="password" inputmode="numeric" autocomplete="current-password" autofocus aria-label="Code PIN">
<button type="submit">Se connecter</button>{err}</form></body></html>"""

LOCAL_ONLY_ACTIONS = {"arm", "reset"}


def make_handler(app):
    failures = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        # ------------------------------------------------ accès distant
        def _remote(self):
            return self.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def _authed(self):
            if not self._remote():
                return True
            r = app.cfg.get().get("remote", {})
            if not r.get("enabled") or not r.get("pin_hash"):
                return False
            cookie = self.headers.get("Cookie", "")
            tok = next((c.split("=", 1)[1] for c in cookie.split("; ") if c.startswith("nova_session=")), "")
            return hmac.compare_digest(tok, session_token(r["pin_hash"]))

        def _read_only(self):
            return self._remote() and app.cfg.get().get("remote", {}).get("read_only", False)

        def _send(self, code, payload, ctype="application/json; charset=utf-8", headers=None):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _login_page(self, err=""):
            html = LOGIN_PAGE.replace("{err}", f'<div class="err">{err}</div>' if err else "")
            return self._send(200 if not err else 401, html.encode(), "text/html; charset=utf-8")

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if not self._authed():
                r = app.cfg.get().get("remote", {})
                if not r.get("enabled") or not r.get("pin_hash"):
                    return self._send(403, "Accès depuis un autre appareil désactivé. Active-le dans NOVA, sur l'ordinateur : Réglages → Accès depuis le téléphone.".encode(),
                                      "text/plain; charset=utf-8")
                if u.path.startswith("/api/"):
                    return self._send(401, {"error": "Connexion requise"})
                return self._login_page()
            if u.path == "/api/state":
                mode = urllib.parse.parse_qs(u.query).get("mode", ["paper"])[0]
                st = app.state(mode if mode in ("paper", "live") else "paper")
                st["client"] = {"remote": self._remote(), "read_only": self._read_only(), "lan_ip": lan_ip(),
                                "port": self.server.server_address[1], "bound_lan": self.server.server_address[0] != "127.0.0.1"}
                return self._send(200, st)
            if u.path in ("/api/report", "/api/export.zip"):
                q = urllib.parse.parse_qs(u.query)
                mode = q.get("mode", ["paper"])[0]
                mode = mode if mode in ("paper", "live") else "paper"
                gen = q.get("gen", [None])[0]
                gen = int(gen) if gen and gen.isdigit() else None
                try:
                    if u.path == "/api/report":
                        return self._send(200, app.engine.report(mode, gen).encode("utf-8"), "text/html; charset=utf-8")
                    data = app.engine.export(mode, gen)
                    name = f"nova_{mode}_{'gen' + str(gen) if gen else 'toutes_les_vies'}_{time.strftime('%Y%m%d-%H%M')}.zip"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    return self.wfile.write(data)
                except ValueError as e:
                    return self._send(404, {"error": str(e)})
            path = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            full = os.path.normpath(os.path.join(WEB, path))
            if not full.startswith(WEB) or not os.path.isfile(full):
                return self._send(404, {"error": "introuvable"})
            with open(full, "rb") as f:
                self._send(200, f.read(), (mimetypes.guess_type(full)[0] or "text/plain") + "; charset=utf-8")

        def do_POST(self):
            # même origine uniquement (protège contre un site malveillant ouvert dans le navigateur)
            origin = self.headers.get("Origin", "")
            host = self.headers.get("Host", "")
            if origin and urllib.parse.urlparse(origin).netloc != host:
                return self._send(403, {"ok": False, "error": "Origine refusée"})
            if self.path == "/login":
                ip = self.client_address[0]
                recent = [t for t in failures.get(ip, []) if time.time() - t < 600]
                if len(recent) >= 5:
                    return self._login_page("Trop d'essais. Réessaie dans 10 minutes.")
                n = int(self.headers.get("Content-Length") or 0)
                pin = urllib.parse.parse_qs(self.rfile.read(n).decode()).get("pin", [""])[0]
                r = app.cfg.get().get("remote", {})
                if r.get("enabled") and r.get("pin_hash") and hmac.compare_digest(hash_pin(pin), r["pin_hash"]):
                    failures.pop(ip, None)
                    self.send_response(303)
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", f"nova_session={session_token(r['pin_hash'])}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000")
                    self.end_headers()
                    return
                failures[ip] = recent + [time.time()]
                return self._login_page("Code incorrect.")
            if not self._authed():
                return self._send(401, {"ok": False, "error": "Connexion requise"})
            try:
                body = self._body()
                remote = self._remote()
                if remote and self.path in ("/api/config", "/api/test"):
                    raise ValueError("Les réglages et les connexions ne se modifient que sur l'ordinateur.")
                if self._read_only():
                    raise ValueError("Accès en lecture seule depuis ce téléphone.")
                if self.path == "/api/config":
                    rem = body.get("remote")
                    if isinstance(rem, dict):
                        pin = str(rem.pop("pin", "") or "").strip()
                        if pin:
                            if not pin.isdigit() or len(pin) < 6:
                                raise ValueError("Le code PIN doit contenir au moins 6 chiffres.")
                            rem["pin_hash"] = hash_pin(pin)
                        if rem.get("enabled") and not (rem.get("pin_hash") or app.cfg.get()["remote"].get("pin_hash")):
                            raise ValueError("Choisis d'abord un code PIN (6 chiffres ou plus).")
                    app.cfg.update(body)
                    return self._send(200, {"ok": True, "msg": "Réglages enregistrés."})
                if self.path == "/api/action":
                    if remote and body.get("action") in LOCAL_ONLY_ACTIONS:
                        raise ValueError("Cette action n'est possible que sur l'ordinateur.")
                    return self._send(200, {"ok": True, "msg": app.action(body)})
                if self.path == "/api/test":
                    return self._send(200, {"ok": True, "msg": app.test(body)})
                self._send(404, {"ok": False, "error": "Route inconnue"})
            except Exception as e:
                self._send(200, {"ok": False, "error": str(e)})
    return H


def serve(port=8750, open_browser=True):
    app = App()
    remote = app.cfg.get().get("remote", {})
    lan = bool(remote.get("enabled") and remote.get("pin_hash"))
    srv = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", port), make_handler(app))
    url = f"http://127.0.0.1:{port}"
    print(f"\n  NOVA est en ligne → {url}\n  Données : {DATA_DIR}")
    if lan:
        print(f"  Depuis ton téléphone (même Wi-Fi) → http://{lan_ip()}:{port}  (code PIN demandé)")
    print("  Laisse cette fenêtre ouverte : fermer la fenêtre endort le bot.\n")
    if open_browser:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Arrêt de NOVA.")
