"""Mémoire entre les vies (réflexion, sagesse) et rapports / exports de chaque vie.

Idées inspirées de « LLM Trading Arena » (engrali93, licence MIT,
https://github.com/engrali93/llm-trading-arena), réécrites pour NOVA.
"""
import csv
import datetime as dt
import html
import io
import json
import re
import zipfile

from . import brain as brainmod

MAX_WISDOM = 10

# ------------------------------------------------------------------ données d'une vie
def gen_of(agent_id):
    m = re.match(r"G(\d+)", agent_id or "")
    return int(m.group(1)) if m else None


def life_trades(trades, gen):
    return [t for t in trades if gen_of(t.get("agent")) == gen]


def life_thoughts(events, gen, limit=40):
    th = [e for e in events if e.get("kind") == "thought" and gen_of(e.get("agent")) == gen]
    return th[-limit:]


def life_equity(history, born, died=None, max_points=300):
    pts = [(x[0], x[1]) for x in history if x[0] >= born - 1 and (died is None or x[0] <= died + 1)]
    pts = [p for p in pts if p[1] > 0]
    if len(pts) > max_points:
        step = len(pts) / max_points
        pts = [pts[int(i * step)] for i in range(max_points)] + [pts[-1]]
    return [[round(t), round(v, 4)] for t, v in pts]


def life_stats(trades, equity, allocated):
    closed = [t for t in trades if t["side"] == "VENTE" and t.get("pnl") is not None]
    wins = [t for t in closed if t["pnl"] > 0]
    peak, mdd = 0.0, 0.0
    for _, v in equity:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100)
    counts = {}
    for t in trades:
        counts[t["symbol"]] = counts.get(t["symbol"], 0) + 1
    best = max(closed, key=lambda t: t["pnl"], default=None)
    worst = min(closed, key=lambda t: t["pnl"], default=None)
    return {"trades": len(trades), "closed": len(closed), "wins": len(wins), "losses": len(closed) - len(wins),
            "win_rate": round(len(wins) / len(closed) * 100, 1) if closed else None,
            "fees": round(sum(t.get("fee", 0) for t in trades), 2),
            "realized": round(sum(t["pnl"] for t in closed), 2),
            "best": {"symbol": best["symbol"], "pnl": round(best["pnl"], 2), "reason": best.get("reason", "")} if best else None,
            "worst": {"symbol": worst["symbol"], "pnl": round(worst["pnl"], 2), "reason": worst.get("reason", "")} if worst else None,
            "max_drawdown_pct": round(mdd, 1), "peak": round(max([v for _, v in equity] + [allocated]), 2),
            "most_traded": sorted(counts.items(), key=lambda kv: -kv[1])[:5]}


def past_life_line(g):
    days = (g["died"] - g["born"]) / 86400
    return (f"Gén {g['generation']} : a vécu {days:.1f} j, mort à {(g.get('final_value') or 0):.2f} € "
            f"(né avec {g['allocated']:.2f} €, record {g['peak']:.2f} €) — {g['cause']}")


# ------------------------------------------------------------------ réflexion et sagesse
REFLECT_SCHEMA = {"type": "object", "properties": {
    "derniers_mots": {"type": "string", "description": "1 à 2 phrases, à la première personne."},
    "lecons": {"type": "array", "items": {"type": "string"}, "description": "5 à 10 leçons courtes et concrètes."}},
    "required": ["derniers_mots", "lecons"]}

MERGE_SCHEMA = {"type": "object", "properties": {
    "sagesse": {"type": "array", "items": {"type": "object", "properties": {
        "lecon": {"type": "string"}, "generation": {"type": "integer"}}, "required": ["lecon", "generation"]}}},
    "required": ["sagesse"]}


def reflection_prompt(a, gen, cause, stats, trades, days, final_value):
    closed = [t for t in trades if t["side"] == "VENTE" and t.get("pnl") is not None]
    best = sorted(closed, key=lambda t: -t["pnl"])[:5]
    worst = sorted(closed, key=lambda t: t["pnl"])[:5]
    buys = {}
    for t in trades:
        if t["side"] == "ACHAT":
            buys.setdefault(t["symbol"], t.get("reason", ""))
    L = [f"Tu étais {a['name']} (génération {gen}). Tu viens de mourir : {cause}.",
         f"Tu as vécu {days:.1f} jours. Né avec {a['allocated']:.2f} €, record {stats['peak']:.2f} €, fin à {final_value:.2f} €.",
         f"Bilan : {stats['closed']} trades clôturés, {stats['wins']} gagnés, {stats['losses']} perdus, frais {stats['fees']:.2f} €, "
         f"chute maximale {stats['max_drawdown_pct']} %.",
         "Tes 5 meilleurs trades (avec la raison que tu avais donnée) :"]
    L += [f"  {t['symbol']} {t['pnl']:+.2f} € — {t.get('reason', '')[:140]}" for t in best] or ["  aucun"]
    L.append("Tes 5 pires trades :")
    L += [f"  {t['symbol']} {t['pnl']:+.2f} € — {t.get('reason', '')[:140]}" for t in worst] or ["  aucun"]
    if buys:
        L.append("Pourquoi tu avais acheté : " + " | ".join(f"{s} : {r[:80]}" for s, r in list(buys.items())[:8]))
    if a.get("memory"):
        L.append("Tes dernières notes : " + " | ".join(a["memory"][-5:]))
    L.append("Écris tes derniers mots, puis 5 à 10 leçons concrètes et actionnables pour la génération suivante "
             "(pas de généralités : des règles précises tirées de CE que tu as vécu).")
    return "\n".join(L)


def reflect(api_key, model, a, gen, cause, stats, trades, days, final_value):
    text = reflection_prompt(a, gen, cause, stats, trades, days, final_value)
    out, usage = brainmod.call_json(api_key, model, "Tu es une entité de trading autonome qui fait le bilan de sa vie.",
                                    text, "bilan", REFLECT_SCHEMA, 900)
    lessons = [re.sub(r"\s+", " ", str(x)).strip()[:240] for x in (out.get("lecons") or []) if str(x).strip()][:10]
    return str(out.get("derniers_mots", ""))[:400], lessons, usage


def merge_wisdom(api_key, model, core, new_lessons, gen):
    """Fusionne la sagesse actuelle et les nouvelles leçons en 10 règles au plus, sans doublons."""
    if not new_lessons:
        return core, None
    items = [{"lecon": c["text"], "generation": c["gen"]} for c in core] + \
            [{"lecon": x, "generation": gen} for x in new_lessons]
    if api_key:
        try:
            out, usage = brainmod.call_json(
                api_key, model, "Tu tiens la mémoire collective d'une lignée de bots de trading.",
                "Voici les leçons accumulées (avec la génération qui les a apprises) :\n"
                + json.dumps(items, ensure_ascii=False)
                + f"\nFusionne-les en {MAX_WISDOM} leçons au plus : retire les doublons et les quasi-doublons, garde les "
                  "plus utiles et les plus concrètes, reformule si besoin. Garde pour chacune la génération d'origine "
                  "(la plus ancienne en cas de fusion).", "sagesse", MERGE_SCHEMA, 900)
            merged = [{"text": str(x["lecon"])[:240], "gen": int(x.get("generation") or gen)}
                      for x in out.get("sagesse", []) if str(x.get("lecon", "")).strip()][:MAX_WISDOM]
            if merged:
                return merged, usage
        except Exception:
            pass
    # repli sans IA : on retire les doublons exacts et on garde les plus récentes
    seen, merged = set(), []
    for it in reversed(items):
        k = re.sub(r"\W+", " ", it["lecon"].lower()).strip()
        if k not in seen:
            seen.add(k)
            merged.append({"text": it["lecon"], "gen": it["generation"]})
    return list(reversed(merged[:MAX_WISDOM])), None


# ------------------------------------------------------------------ rapports HTML
def _e(x):
    return html.escape(str(x if x is not None else ""))


def _eur(v):
    return f"{v:,.2f} €".replace(",", " ").replace(".", ",") if isinstance(v, (int, float)) else "—"


def _when(ts):
    return dt.datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M") if ts else "—"


def _svg_line(series, threshold=None, w=720, h=220):
    if len(series) < 2:
        return "<p class='muted'>Pas assez de points pour tracer la courbe.</p>"
    xs = [p[0] for p in series]
    data_max = max(p[1] for p in series)
    if threshold and threshold > data_max * 1.5:
        threshold = None
    ys = [p[1] for p in series] + ([threshold] if threshold else [])
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    y0, y1 = y0 - (y1 - y0) * .08 - 1e-9, y1 + (y1 - y0) * .08 + 1e-9
    X = lambda x: 10 + (x - x0) / max(1, x1 - x0) * (w - 70)
    Y = lambda y: 10 + (1 - (y - y0) / (y1 - y0)) * (h - 30)
    pts = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in series)
    out = [f"<svg viewBox='0 0 {w} {h}' width='100%' role='img' aria-label='Courbe du capital'>"]
    for i in range(5):
        v = y0 + (y1 - y0) * i / 4
        out.append(f"<line x1='10' x2='{w - 60}' y1='{Y(v):.1f}' y2='{Y(v):.1f}' stroke='#E5E5EA'/>"
                   f"<text x='{w - 55}' y='{Y(v) + 4:.1f}' font-size='10' fill='#6E6E73'>{v:.{1 if y1 - y0 < 10 else 0}f} €</text>")
    if threshold:
        out.append(f"<line x1='10' x2='{w - 60}' y1='{Y(threshold):.1f}' y2='{Y(threshold):.1f}' stroke='#FF3B30' stroke-dasharray='5 5'/>")
    out.append(f"<polyline points='{pts}' fill='none' stroke='#0071E3' stroke-width='2'/>")
    out.append(f"<text x='10' y='{h - 4}' font-size='10' fill='#6E6E73'>{_when(x0)}</text>"
               f"<text x='{w - 60}' y='{h - 4}' font-size='10' fill='#6E6E73' text-anchor='end'>{_when(x1)}</text></svg>")
    return "".join(out)


CSS = """<style>
body{font-family:-apple-system,"Segoe UI",Inter,Roboto,sans-serif;color:#1D1D1F;max-width:820px;margin:24px auto;padding:0 24px;font-size:13px;line-height:1.5}
h1{font-size:26px;margin:0 0 4px;letter-spacing:-.02em}h2{font-size:17px;margin:28px 0 10px}
.muted{color:#6E6E73}.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
.k{background:#F5F5F7;border-radius:10px;padding:10px 12px}.k b{display:block;font-size:17px}
table{width:100%;border-collapse:collapse;font-size:12px}th,td{text-align:left;padding:6px 6px;border-bottom:1px solid #EEE}
th{color:#6E6E73;font-weight:500}.up{color:#248A3D}.down{color:#D70015}
.btn{display:inline-block;background:#0071E3;color:#fff;border:0;border-radius:980px;padding:8px 16px;font:600 13px inherit;cursor:pointer}
@media print{.noprint{display:none}body{margin:0}}
</style>"""


def report_life_html(life, mode_label):
    st = life["stats"]
    rows = "".join(f"<tr><td>{_when(t.get('real') or t['t'])}</td><td>{_e(t['side'])} {_e(t['symbol'])}</td><td>{_eur(t['eur'])}</td>"
                   f"<td class='{'up' if (t.get('pnl') or 0) > 0 else 'down' if (t.get('pnl') or 0) < 0 else ''}'>"
                   f"{_eur(t['pnl']) if t.get('pnl') is not None else '—'}</td><td>{_e(t.get('reason', ''))[:160]}</td></tr>"
                   for t in life["trades"])
    thoughts = "".join(f"<tr><td>{_when(e.get('real') or e['t'])}</td><td>{_e((e.get('data') or {}).get('mood', ''))}</td>"
                       f"<td>{_e(e['text'])[:400]}</td></tr>" for e in life["thoughts"][-12:])
    lessons = "".join(f"<li>{_e(x)}</li>" for x in life.get("lessons", [])) or "<li class='muted'>Aucune.</li>"
    wisdom = "".join(f"<li>{_e(x['text'])} <span class='muted'>(gén {x['gen']})</span></li>" for x in life.get("wisdom_at_birth", [])) \
        or "<li class='muted'>Aucune (première vie ou mémoire désactivée).</li>"
    holdings = "".join(f"<li>{_e(s)} : {_eur(v)}</li>" for s, v in (life.get("holdings") or {}).items()) or "<li class='muted'>Aucune position.</li>"
    alive = life.get("died") is None
    final = life.get("final_value") or 0
    pnl = final - life["allocated"]
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>Rapport — {_e(life['name'])}</title>{CSS}</head><body>
<p class="noprint"><button class="btn" onclick="print()">Imprimer / enregistrer en PDF</button></p>
<h1>{_e(life['name'])} — génération {life['generation']}</h1>
<div class="muted">Monde {mode_label} · né le {_when(life.get('born_real') or life['born'])} · {'en vie' if alive else 'mort le ' + _when(life.get('died_real') or life['died'])}
 · mémoire {'activée' if life.get('memory_on', True) else 'désactivée'} · cerveau {_e(life.get('model', ''))}</div>
<h2>Résultat</h2>
<div class="grid">
<div class="k">Capital de départ<b>{_eur(life['allocated'])}</b></div>
<div class="k">{'Valeur actuelle' if alive else 'Valeur finale'}<b>{_eur(final)}</b></div>
<div class="k">Résultat<b class="{'up' if pnl >= 0 else 'down'}">{_eur(pnl)}</b></div>
<div class="k">Record<b>{_eur(st['peak'])}</b></div>
<div class="k">Durée de vie<b>{life['days']:.1f} j</b></div>
<div class="k">Trades clôturés<b>{st['closed']} ({st['win_rate'] if st['win_rate'] is not None else '—'} % gagnés)</b></div>
<div class="k">Frais payés<b>{_eur(st['fees'])}</b></div>
<div class="k">Chute maximale<b>{st['max_drawdown_pct']} %</b></div>
</div>
<p>{('Cause de la mort : <b>' + _e(life.get('cause', '')) + '</b>') if not alive else ''}
{(' · Face au marché : <b>' + f"{life.get('vs_market', life.get('vs_btc')):+.1f} pts" + '</b>') if life.get('vs_market', life.get('vs_btc')) is not None else ''}
 · Rang : <b>{_e(life.get('rank', ''))}</b> · Paliers : {_e(life.get('missions', ''))}</p>
{f"<p><i>« {_e(life['last_words'])} »</i></p>" if life.get('last_words') else ''}
<h2>Courbe du capital</h2>{_svg_line(life['equity'], life.get('threshold'))}
<h2>Meilleur et pire trade</h2>
<p>Meilleur : {(_e(st['best']['symbol']) + ' ' + _eur(st['best']['pnl']) + ' — ' + _e(st['best']['reason'])) if st['best'] else '—'}<br>
Pire : {(_e(st['worst']['symbol']) + ' ' + _eur(st['worst']['pnl']) + ' — ' + _e(st['worst']['reason'])) if st['worst'] else '—'}</p>
<h2>Positions {'actuelles' if alive else 'à la fin'}</h2><ul>{holdings}</ul>
<h2>Leçons tirées de cette vie</h2><ul>{lessons}</ul>
<h2>Sagesse reçue à la naissance</h2><ul>{wisdom}</ul>
<h2>Dernières pensées</h2><table><tr><th>Quand</th><th>Humeur</th><th>Pensée</th></tr>{thoughts}</table>
<h2>Tous les ordres ({len(life['trades'])})</h2><table><tr><th>Quand</th><th>Ordre</th><th>Montant</th><th>Résultat</th><th>Raison</th></tr>{rows}</table>
<p class="muted" style="margin-top:24px">Rapport généré par NOVA le {_when(dt.datetime.now().timestamp())}. Simulation et expérience d'apprentissage, pas un conseil financier.</p>
</body></html>"""


def report_all_html(lives, wisdom, history, mode_label):
    if not lives:
        return f"<!DOCTYPE html><html lang='fr'><head><meta charset='utf-8'>{CSS}</head><body><h1>Aucune vie pour l'instant.</h1></body></html>"
    rows = "".join(
        f"<tr><td>{l['generation']}</td><td>{_e(l['name'])}</td><td>{'oui' if l.get('memory_on', True) else 'non'}</td>"
        f"<td>{l['days']:.1f} j</td><td>{_eur(l['allocated'])}</td><td>{_eur(l['stats']['peak'])}</td><td>{_eur(l.get('final_value'))}</td>"
        f"<td>{l['stats']['closed']}</td><td>{l['stats']['win_rate'] if l['stats']['win_rate'] is not None else '—'}</td>"
        f"<td>{_e(l.get('cause') or 'en vie')}</td></tr>" for l in lives)
    def avg(group, key):
        vals = [key(l) for l in group]
        return sum(vals) / len(vals) if vals else None
    done = [l for l in lives if l.get("died") and l.get("final_value") is not None]
    on = [l for l in done if l.get("memory_on", True)]
    off = [l for l in done if not l.get("memory_on", True)]
    def cmp(group):
        if not group:
            return "<td colspan='3' class='muted'>aucune vie terminée</td>"
        return (f"<td>{len(group)}</td><td>{avg(group, lambda l: l['days']):.1f} j</td>"
                f"<td>{avg(group, lambda l: (l['final_value'] / l['allocated'] - 1) * 100):+.1f} %</td>")
    bars = "".join(
        f"<div style='display:flex;align-items:center;gap:8px;margin:3px 0'><span style='width:60px'>Gén {l['generation']}</span>"
        f"<span style='height:12px;border-radius:3px;background:{'#0071E3' if l.get('memory_on', True) else '#AEAEB2'};"
        f"width:{max(2, l['days'] / max(x['days'] for x in lives) * 520):.0f}px'></span><span class='muted'>{l['days']:.1f} j</span></div>"
        for l in lives)
    wis = "".join(f"<li>{_e(x['text'])} <span class='muted'>(gén {x['gen']})</span></li>" for x in wisdom) or "<li class='muted'>Vide.</li>"
    evo = ""
    prev = set()
    for snap in history:
        cur = {x["text"] for x in snap["core"]}
        added, dropped = cur - prev, prev - cur
        evo += (f"<tr><td>Après la gén {snap['gen']}</td><td>{''.join('<div>+ ' + _e(x) + '</div>' for x in added) or '—'}</td>"
                f"<td>{''.join('<div>− ' + _e(x) + '</div>' for x in dropped) or '—'}</td></tr>")
        prev = cur
    scored = [l for l in lives if l.get("final_value") is not None] or lives
    best = max(scored, key=lambda l: (l.get("final_value") or 0) / l["allocated"])
    longest = max(lives, key=lambda l: l["days"])
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"><title>NOVA — toutes les vies</title>{CSS}</head><body>
<p class="noprint"><button class="btn" onclick="print()">Imprimer / enregistrer en PDF</button></p>
<h1>NOVA — toutes les vies</h1><div class="muted">Monde {mode_label} · {len(lives)} vie(s) · {sum(1 for l in lives if l.get('died'))} mort(s)</div>
<h2>En bref</h2>
<div class="grid">
<div class="k">Vies<b>{len(lives)}</b></div>
<div class="k">Trades au total<b>{sum(l['stats']['trades'] for l in lives)}</b></div>
<div class="k">Frais au total<b>{_eur(sum(l['stats']['fees'] for l in lives))}</b></div>
<div class="k">Temps de vie total<b>{sum(l['days'] for l in lives):.1f} j</b></div>
</div>
<p>Meilleure vie : <b>gén {best['generation']}</b> ({((best.get('final_value') or 0) / best['allocated'] - 1) * 100:+.1f} %) · Plus longue : <b>gén {longest['generation']}</b> ({longest['days']:.1f} j)</p>
<h2>Durée de chaque vie</h2><p class="muted">Bleu : mémoire activée · gris : sans mémoire.</p>{bars}
<h2>Mémoire activée ou non (vies terminées)</h2>
<table><tr><th></th><th>Vies</th><th>Durée moyenne</th><th>Résultat moyen</th></tr>
<tr><td>Avec mémoire</td>{cmp(on)}</tr><tr><td>Sans mémoire</td>{cmp(off)}</tr></table>
<h2>Toutes les vies</h2>
<table><tr><th>Gén</th><th>Nom</th><th>Mémoire</th><th>Durée</th><th>Départ</th><th>Record</th><th>Fin</th><th>Trades</th><th>% gagnés</th><th>Fin de vie</th></tr>{rows}</table>
<h2>Sagesse actuelle de la lignée</h2><ul>{wis}</ul>
<h2>Évolution de la sagesse</h2><table><tr><th></th><th>Ajouté</th><th>Retiré</th></tr>{evo or "<tr><td colspan='3' class='muted'>Pas encore de fusion.</td></tr>"}</table>
<p class="muted" style="margin-top:24px">Rapport généré par NOVA le {_when(dt.datetime.now().timestamp())}.</p>
</body></html>"""


# ------------------------------------------------------------------ exports CSV (format Excel français)
def _csv(rows, header):
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(header)
    for r in rows:
        out = []
        for v in r:
            if isinstance(v, float):
                v = f"{v:.6g}".replace(".", ",")
            v = "" if v is None else str(v)
            if v[:1] in ("=", "+", "-", "@") and not re.match(r"^-?\d", v):
                v = "'" + v  # jamais interprété comme une formule
            out.append(v)
        w.writerow(out)
    return "﻿" + buf.getvalue()


def _iso(ts):
    return dt.datetime.fromtimestamp(ts).isoformat(timespec="seconds") if ts else ""


def life_files(life, prefix=""):
    g = life["generation"]
    files = {
        f"{prefix}ordres.csv": _csv([[g, _iso(t.get("real") or t["t"]), t["agent"], t["side"], t["symbol"], t["qty"], t["price_eur"],
                                      t["eur"], t.get("fee", 0.0), t.get("pnl"), t.get("reason", "")] for t in life["trades"]],
                                    ["generation", "quand", "agent", "sens", "actif", "quantite", "prix_eur", "montant_eur", "frais_eur", "resultat_eur", "raison"]),
        f"{prefix}capital.csv": _csv([[g, _iso(t), v] for t, v in life["equity"]], ["generation", "quand", "valeur_eur"]),
        f"{prefix}pensees.csv": _csv([[g, _iso(e.get("real") or e["t"]), (e.get("data") or {}).get("mood", ""),
                                       (e.get("data") or {}).get("stress", ""), (e.get("data") or {}).get("orders", ""), e["text"]]
                                      for e in life["thoughts"]], ["generation", "quand", "humeur", "stress", "decision", "pensee"]),
        f"{prefix}lecons.csv": _csv([[g, x] for x in life.get("lessons", [])], ["generation", "lecon"]),
    }
    return files


def export_zip(lives, wisdom=None, history=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        if len(lives) == 1:
            for name, content in life_files(lives[0]).items():
                z.writestr(name, content.encode("utf-8"))
            summary = {k: v for k, v in lives[0].items() if k not in ("trades", "equity", "thoughts")}
        else:
            merged = {}
            for l in lives:
                for name, content in life_files(l).items():
                    body = content.lstrip("﻿")
                    merged[name] = merged.get(name, "﻿" + body.split("\n", 1)[0] + "\n") + (body.split("\n", 1)[1] if "\n" in body else "")
            for name, content in merged.items():
                z.writestr(name, content.encode("utf-8"))
            z.writestr("vies.csv", _csv([[l["generation"], l["name"], "oui" if l.get("memory_on", True) else "non", round(l["days"], 2),
                                          l["allocated"], l["stats"]["peak"], l.get("final_value"), l["stats"]["closed"],
                                          l["stats"]["win_rate"], l.get("cause", "")] for l in lives],
                                        ["generation", "nom", "memoire", "duree_jours", "depart_eur", "record_eur", "fin_eur",
                                         "trades_clotures", "pct_gagnes", "fin_de_vie"]).encode("utf-8"))
            if history:
                z.writestr("sagesse_historique.csv", _csv([[h["gen"], i + 1, x["text"], x["gen"]] for h in history for i, x in enumerate(h["core"])],
                                                          ["apres_generation", "rang", "lecon", "apprise_par_gen"]).encode("utf-8"))
            summary = {"vies": len(lives), "sagesse": wisdom or []}
        z.writestr("resume.json", json.dumps(summary, ensure_ascii=False, indent=1, default=str).encode("utf-8"))
    return buf.getvalue()
