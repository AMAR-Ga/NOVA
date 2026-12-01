"""Serveur local de NOVA : interface web + API JSON. Écoute uniquement sur 127.0.0.1."""
import json
import mimetypes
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


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, payload, ctype="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path == "/api/state":
                mode = urllib.parse.parse_qs(u.query).get("mode", ["paper"])[0]
                return self._send(200, app.state(mode if mode in ("paper", "live") else "paper"))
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
            # protection basique : uniquement depuis l'interface locale
            origin = self.headers.get("Origin", "")
            if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
                return self._send(403, {"ok": False, "error": "Origine refusée"})
            try:
                body = self._body()
                if self.path == "/api/config":
                    app.cfg.update(body)
                    return self._send(200, {"ok": True, "msg": "Réglages enregistrés."})
                if self.path == "/api/action":
                    return self._send(200, {"ok": True, "msg": app.action(body)})
                if self.path == "/api/test":
                    return self._send(200, {"ok": True, "msg": app.test(body)})
                self._send(404, {"ok": False, "error": "Route inconnue"})
            except Exception as e:
                self._send(200, {"ok": False, "error": str(e)})
    return H


def serve(port=8750, open_browser=True):
    app = App()
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    url = f"http://127.0.0.1:{port}"
    print(f"\n  NOVA est en ligne → {url}\n  Données : {DATA_DIR}\n  Laisse cette fenêtre ouverte : fermer la fenêtre endort le bot.\n")
    if open_browser:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Arrêt de NOVA.")
