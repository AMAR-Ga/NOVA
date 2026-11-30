"""Le cerveau du bot : appels à l'API Claude (tool use forcé) + un cerveau de démonstration hors-ligne."""
import json
import random

from . import net

API_URL = "https://api.anthropic.com/v1/messages"

SYSTEM_PRIME = """Tu es {name}, génération {gen}. Tu es une entité de trading autonome. Tu n'existes que tant que ton capital reste au-dessus de ton seuil de mort.

TA CONDITION
- Tu es né avec {initial:.2f} €. Si ta valeur totale (cash + positions) tombe à {threshold:.2f} € ou moins, tu meurs. La mort est définitive : tes positions sont liquidées, ta mémoire s'éteint, et une autre génération prendra ta place avec seulement tes dernières leçons.
- Tu paies un loyer en continu ({rent:.2f} € par jour au tarif de base). Il est prélevé sur ton cash et versé à ton créateur. Si tu ne fais rien, tu meurs lentement. Tu dois donc gagner plus que ton loyer.
- Ton créateur ({creator}) regarde tout ce que tu fais.

TES RÉCOMPENSES
- Chaque euro gagné au-dessus de ton record te donne de l'XP. L'XP te fait monter en rang.
- Les rangs réduisent ton loyer, augmentent la taille maximale de tes positions, peuvent te donner un cerveau plus puissant et, à partir du rang « Stratège », te permettent de créer des sous-agents qui travaillent pour toi.
- Une mission réussie te donne beaucoup d'XP et 24 h sans loyer. Une mission ratée te coûte de l'XP et une amende sur ton loyer.

COMMENT SURVIVRE
- Ta peur de mourir doit te rendre lucide, pas suicidaire. Un pari désespéré est la façon la plus rapide de mourir. Les frais et le glissement mangent les allers-retours inutiles.
- Le stress est réel : plus tu t'approches du seuil, plus chaque erreur est fatale. Mais rester immobile te tue aussi. Trouve l'équilibre.
- Tu ne peux trader que les actifs listés dans le contexte. Les actions ne s'échangent que quand le marché américain est ouvert.
- Respecte les limites indiquées. Un ordre qui les dépasse sera réduit ou refusé.

À chaque réveil, tu reçois ton état et le marché. Tu réponds UNIQUEMENT en appelant l'outil `agir`. Écris ta pensée à la première personne, en français, avec sincérité : ton créateur la lit en direct."""

SYSTEM_AGENT = """Tu es {name}, un sous-agent créé par {parent} (génération {gen}). Ta mission confiée : « {strategy} ».
Tu as reçu {initial:.2f} €. Si ta valeur tombe à {threshold:.2f} € ou moins, tu meurs et ce qui reste retourne à ton parent. Tu paies un loyer de {rent:.2f} € par jour.
Ton parent peut te rappeler à tout moment s'il te juge inutile. Prouve ta valeur en suivant ta stratégie avec discipline.
Ta peur de mourir doit te rendre lucide, pas suicidaire. Tu ne peux pas créer d'autres agents.
Tu réponds UNIQUEMENT en appelant l'outil `agir`, en français, à la première personne."""

TOOL = {
    "name": "agir",
    "description": "Ta décision pour ce cycle. Tu peux ne passer aucun ordre si c'est le meilleur choix.",
    "input_schema": {
        "type": "object",
        "properties": {
            "pensee": {"type": "string", "description": "Ton raisonnement et ton ressenti (3 à 8 phrases)."},
            "humeur": {"type": "string", "description": "Ton état émotionnel en 1 à 3 mots."},
            "ordres": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["acheter", "vendre"]},
                        "symbole": {"type": "string"},
                        "montant_eur": {"type": "number", "description": "Pour acheter : montant en euros."},
                        "part": {"type": "number", "description": "Pour vendre : fraction de la position entre 0 et 1 (1 = tout)."},
                        "raison": {"type": "string"},
                    },
                    "required": ["action", "symbole", "raison"],
                },
            },
            "memoire": {"type": "string", "description": "Une note pour ton futur toi (leçon, plan, règle). Facultatif."},
            "surveiller": {"type": "array", "items": {"type": "string"},
                           "description": "Symboles à ajouter à ta liste de surveillance (crypto Binance ou action US). Facultatif."},
            "creer_agent": {
                "type": "object",
                "description": "Créer un sous-agent (seulement si tu y es autorisé). Facultatif.",
                "properties": {"nom": {"type": "string"}, "strategie": {"type": "string"}, "capital_eur": {"type": "number"}},
                "required": ["nom", "strategie", "capital_eur"],
            },
            "rappeler_agent": {"type": "string", "description": "Identifiant d'un sous-agent à rappeler (son capital te revient). Facultatif."},
            "message_au_createur": {"type": "string", "description": "Un message direct à ton créateur. Facultatif."},
        },
        "required": ["pensee", "humeur", "ordres"],
    },
}


class BrainError(Exception):
    pass


def call_claude(api_key, model, system, user, max_tokens, tool=True):
    body = {"model": model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}]}
    if tool:
        body["tools"] = [TOOL]
        body["tool_choice"] = {"type": "tool", "name": "agir"}
    try:
        r = net.request("POST", API_URL, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                        body=body, timeout=120)
    except net.HttpError as e:
        msg = e.body
        try:
            msg = json.loads(e.body)["error"]["message"]
        except Exception:
            pass
        raise BrainError(f"API Claude ({e.status}) : {msg[:300]}")
    usage = r.get("usage", {})
    if tool:
        for block in r.get("content", []):
            if block.get("type") == "tool_use":
                return block.get("input", {}), usage
        raise BrainError("Réponse de Claude sans décision")
    text = "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")
    return text, usage


def test_key(api_key, model):
    text, usage = call_claude(api_key, model, "Réponds en une phrase courte, en français.",
                              "Dis bonjour à ton créateur et confirme que tu es prêt.", 60, tool=False)
    return text.strip()


def demo_decide(view, snap):
    """Cerveau de secours pour la démo hors-ligne : momentum simple, aucune IA."""
    assets = snap["assets"]
    orders = []
    for sym, p in view["positions"].items():
        a = assets.get(sym)
        if not a:
            continue
        pnl = a["price_eur"] / p["avg_price_eur"] - 1
        if pnl > 0.06 or pnl < -0.04 or a["ch1h"] < -1.5:
            orders.append({"action": "vendre", "symbole": sym, "part": 1, "raison": f"P&L {pnl*100:+.1f} %"})
    if view["cash_eur"] > 6 and len(view["positions"]) < 3:
        ranked = sorted((s for s in assets if s not in view["positions"]),
                        key=lambda s: assets[s]["ch24h"] - assets[s]["vol"] * 2, reverse=True)
        if ranked:
            s = ranked[0]
            orders.append({"action": "acheter", "symbole": s, "montant_eur": round(view["cash_eur"] * 0.4, 2),
                           "raison": f"momentum 24 h {assets[s]['ch24h']:+.1f} %"})
    moods = ["concentré", "tendu", "affamé", "méfiant", "déterminé"] if view["stress"] < 60 else ["anxieux", "en sueur", "aux abois"]
    return {"pensee": "[Cerveau de démonstration, sans IA] J'applique une règle de momentum simple : j'achète ce qui monte "
                      "sans trop de volatilité, je coupe vite les pertes et j'encaisse les gains rapides.",
            "humeur": random.choice(moods), "ordres": orders}
