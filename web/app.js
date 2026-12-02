/* NOVA — interface */
const S = { mode: localStorage.getItem("nova.mode") || "paper", tab: "dash", d: null, filter: "all", range: "all", formKey: "" };
const $ = (q, el = document) => el.querySelector(q);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = (n, d = 2) => (n ?? 0).toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const eur = (n, d = 2) => nf(n, d) + " €";
const sgn = (n, d = 2, suf = " %") => (n >= 0 ? "+" : "") + nf(n, d) + suf;
const cls = n => (n >= 0 ? "up" : "down");
const tfmt = t => new Date(t * 1000).toLocaleString("fr-FR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const price = p => p >= 100 ? nf(p, 2) : p >= 1 ? nf(p, 4) : p >= 1e-4 ? p.toPrecision(4) : p.toExponential(3);
const dur = s => { s = Math.max(0, Math.round(s)); const m = Math.floor(s / 60); return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m}:${String(s % 60).padStart(2, "0")}`; };

/* ------------------------------------------------------------------ API */
async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  return r.json();
}
function toast(msg, kind = "ok") {
  const t = document.createElement("div"); t.className = "toast " + kind; t.textContent = msg;
  $("#toast").appendChild(t); setTimeout(() => t.remove(), kind === "err" ? 7000 : 3500);
}
async function act(action, extra = {}) {
  const r = await api("/api/action", { mode: S.mode, action, ...extra });
  r.ok ? toast(r.msg === "OK" ? "C'est fait." : r.msg) : toast(r.error, "err");
  await poll(); return r.ok;
}
function ask({ title, text = "", label = "Montant (€)", value = "", confirm = "Valider", danger = false, input = true, extra = "" }) {
  return new Promise(res => {
    $("#modal-box").innerHTML = `<h3>${esc(title)}</h3><p class="muted small">${text}</p>${extra}
      ${input ? `<div class="field"><label>${esc(label)}</label><input id="ask-in" value="${esc(value)}" ${label.includes("€") ? 'type="number" step="0.01" min="0"' : ""}></div>` : ""}
      <div class="row" style="margin-top:16px;justify-content:flex-end"><button class="btn ghost" id="ask-no">Annuler</button>
      <button class="btn ${danger ? "danger" : "primary"}" id="ask-ok">${esc(confirm)}</button></div>`;
    $("#modal").classList.remove("hidden");
    const inp = $("#ask-in"); inp && inp.focus();
    const done = v => { $("#modal").classList.add("hidden"); res(v); };
    $("#ask-no").onclick = () => done(null);
    $("#ask-ok").onclick = () => done(inp ? inp.value : true);
    inp && inp.addEventListener("keydown", e => e.key === "Enter" && done(inp.value));
  });
}

/* ------------------------------------------------------------------ boucle */
async function poll() {
  try { S.d = await api("/api/state?mode=" + S.mode); render(); }
  catch (e) { $("#status").innerHTML = `<span class="pill dead">Serveur injoignable — relance NOVA</span>`; }
}
setInterval(poll, 2500);
setInterval(() => { const el = $("#cd"); if (el && S.d && S.d.next_tick_in != null) { S.d.next_tick_in = Math.max(0, S.d.next_tick_in - 1); el.textContent = dur(S.d.next_tick_in); } }, 1000);

const prime = () => S.d && S.d.agents.find(a => a.id === S.d.prime_id && a.alive);

function render() {
  const d = S.d; if (!d) return;
  const cl = d.client || {};
  document.body.classList.toggle("ro", !!cl.read_only);
  document.body.classList.toggle("remote", !!cl.remote);
  if (cl.remote && (S.tab === "connect" || S.tab === "settings")) S.tab = "dash";
  document.querySelectorAll(".mode").forEach(b => b.classList.toggle("on", b.dataset.mode === S.mode));
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === S.tab));
  const p = prime();
  let st = "";
  if (d.demo) st += `<span class="pill demo">Démo hors-ligne</span>`;
  if (S.mode === "live") st += `<span class="pill ${d.config.worlds.live.armed ? "dead" : "paused"}">${d.config.worlds.live.armed ? "Argent réel armé" : "Réel désarmé"}</span>`;
  st += p ? (d.running ? `<span class="pill alive">En vie</span>` : `<span class="pill paused">En pause</span>`) : `<span class="pill dead">${d.generation ? "Mort" : "Pas encore né"}</span>`;
  if (d.busy) st += `<span class="busy">${esc(d.busy)}</span>`;
  else if (d.running && d.next_tick_in != null) st += `<span>Réveil dans <b id="cd">${dur(d.next_tick_in)}</b></span>`;
  $("#status").innerHTML = st;
  const views = { dash: vDash, agents: vAgents, journal: vJournal, vault: vVault, grave: vGrave, connect: vConnect, settings: vSettings };
  if (S.tab === "connect" || S.tab === "settings") {
    const key = S.tab + S.mode;
    if (S.formKey !== key) { $("#main").innerHTML = views[S.tab](); S.formKey = key; bindForms(); }
    return;
  }
  S.formKey = "";
  const sc = window.scrollY, inner = [...document.querySelectorAll("#main .scroll, #main .feed")].map(e => e.scrollTop);
  $("#main").innerHTML = views[S.tab]();
  window.scrollTo(0, sc);
  document.querySelectorAll("#main .scroll, #main .feed").forEach((e, i) => { if (inner[i]) e.scrollTop = inner[i]; });
  const cv = $("#chart"); if (cv) drawChart(cv);
}

/* ------------------------------------------------------------------ thème */
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
function applyTheme(t) {
  try { localStorage.setItem("nova.theme", t); } catch (e) {}
  const dark = t === "dark" || (t === "auto" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const cv = $("#chart"); if (cv) drawChart(cv);
}
function themePref() { try { return localStorage.getItem("nova.theme") || "light"; } catch (e) { return "light"; } }
if (window.matchMedia) matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", () => { if (themePref() === "auto") applyTheme("auto"); });

/* ------------------------------------------------------------------ tableau de bord */
function ring(frac, color, label, value) {
  const r = 36, c = 2 * Math.PI * r, off = c * (1 - Math.max(0, Math.min(1, frac)));
  return `<div><svg width="86" height="86" viewBox="0 0 86 86" aria-hidden="true"><circle cx="43" cy="43" r="${r}" fill="none" stroke="var(--fill)" stroke-width="10"/>
    <circle cx="43" cy="43" r="${r}" fill="none" stroke="${color}" stroke-width="10" stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}" transform="rotate(-90 43 43)"/></svg>
    <div class="lbl">${label}</div><div class="val">${value}</div></div>`;
}
function vDash() {
  const d = S.d, p = prime();
  const liveWarn = S.mode === "live" && !d.config.worlds.live.armed
    ? `<div class="notice red" style="margin-bottom:20px"><b>Mode réel désarmé.</b> Ici, le bot utilise de l'argent réel. Pour l'activer : connecte un broker réel dans Connexions, puis arme le mode dans Réglages. Commence par faire tes preuves en simulation.</div>` : "";
  if (!p) return liveWarn + vBirth() + `<div style="margin-top:16px">${panelChart()}</div>`;
  const eq = p.equity, gain = eq - p.allocated, ch = (eq / p.allocated - 1) * 100;
  const lifeFrac = Math.max(0, Math.min(1, (eq - p.threshold) / Math.max(1e-6, Math.max(p.peak, p.allocated) - p.threshold)));
  const nxt = p.next_rank, xpFrac = nxt ? (p.xp - p.rank_floor) / (nxt.xp - p.rank_floor) : 1;
  const m = p.mission;
  let missionHtml = `<div class="subcard small muted">Aucun objectif pour l'instant.</div>`;
  if (m) {
    const prog = Math.max(0, Math.min(1, (eq - m.start_equity) / Math.max(1e-6, m.target - m.start_equity)));
    const left = m.deadline - d.clock;
    missionHtml = `<div class="subcard"><div class="small muted">${esc(m.label.split(" : ")[0] || "Palier")} · ${m.status === "active" ? (left > 0 ? "reste " + dur(left) : "délai écoulé") : m.status === "won" ? "franchi" : "raté"}</div>
      <div style="font-weight:600;margin-top:4px">Atteindre ${eur(m.target)}</div>
      <div class="bar" style="margin-top:10px"><i style="width:${prog * 100}%"></i></div>
      ${p.paliers_won ? `<div class="small muted" style="margin-top:8px">🏆 ${p.paliers_won} palier(s) franchi(s)</div>` : ""}</div>`;
  }
  const last = [...d.events].reverse().find(e => e.kind === "thought" && e.agent === p.id);
  const msg = [...d.events].reverse().find(e => e.kind === "message");
  const kids = d.agents.filter(a => a.alive && a.kind === "agent");
  const vs = p.btc_perf == null ? null : p.my_perf - p.btc_perf;
  const st = p.stats || {};
  return liveWarn + `
  <section class="hero">
    <div>
      <div class="hero-sub">${esc(p.name)} · Génération ${d.generation} · ${esc(p.rank_name)}${p.mood ? " · " + esc(p.mood) : ""}</div>
      <div class="hero-eq">${eur(d.total_equity)}</div>
      <div class="hero-ch"><span class="${cls(gain)}" style="font-weight:600">${sgn(gain, 2, " €")}  (${sgn(ch)})</span><span class="muted"> depuis la naissance${kids.length ? ` · dont ${kids.length} sous-agent(s)` : ""}</span></div>
    </div>
    <div class="row">
      ${d.running ? `<button class="btn primary" data-act="tick">Réfléchir maintenant</button><button class="btn" data-act="pause">Pause</button>` : `<button class="btn primary" data-act="start">Réveiller</button>`}
      <button class="btn" data-act="fund">${S.mode === "paper" ? "Ajouter des fonds" : "Allouer de l'argent"}</button>
      <button class="btn danger" data-act="panic">Tout vendre</button>
    </div>
  </section>
  ${d.paused_reason && !d.running ? `<div class="notice" style="margin-bottom:20px">${esc(d.paused_reason)}</div>` : ""}
  <section class="kpis">
    <div class="kpi"><div class="k">Cash disponible</div><div class="v">${eur(p.cash_eur)}</div><div class="s">${nf(p.exposure, 0)} % investi · ${p.positions.length} position(s)</div></div>
    <div class="kpi"><div class="k">Taux de réussite</div><div class="v">${st.win_rate == null ? "—" : nf(st.win_rate, 0) + " %"}</div><div class="s">${st.wins || 0} gagnés · ${st.losses || 0} perdus${st.streak && st.streak_win ? ` · série de ${st.streak}` : ""}</div></div>
    <div class="kpi"><div class="k">Face au marché</div><div class="v ${vs == null ? "" : cls(vs)}">${vs == null ? "—" : sgn(vs, 1, " pt")}</div><div class="s">${vs == null ? "référence en attente" : vs >= 0 ? "en avance sur tout le radar" : "en retard sur tout le radar"}</div></div>
    <div class="kpi"><div class="k">Coffre</div><div class="v">${eur(d.vault.balance)}</div><div class="s">loyers encaissés</div></div>
  </section>
  <section class="row2" style="margin-top:16px">
    <div class="wide">${panelChart()}</div>
    <div class="side panel" style="display:flex;flex-direction:column;gap:18px">
      <h3 style="margin:0">État vital</h3>
      <div class="rings">
        ${ring(lifeFrac, "var(--green)", "Vie", eur(eq - p.threshold, 0))}
        ${ring(p.stress / 100, p.stress >= 65 ? "var(--red)" : "var(--orange)", "Stress", p.stress)}
        ${ring(xpFrac, "var(--blue)", "XP", nxt ? `${nf(p.xp, 0)}/${nxt.xp}` : nf(p.xp, 0))}
      </div>
      ${missionHtml}
      <div class="row small muted"><span class="chip">Seuil ${eur(p.threshold, 0)}</span><span class="chip ${p.immune ? "g" : p.fined ? "b" : ""}">Loyer ${eur(p.rent_now)}/j${p.immune ? " · immunité" : p.fined ? " · amende" : ""}</span><span class="chip">${p.runway_days == null ? "survie ∞" : "survie " + nf(p.runway_days, 0) + " j"}</span></div>
    </div>
  </section>
  <section class="row2" style="margin-top:16px">
    <div class="wide panel">
      <h3>Ce que pense ${esc(p.name)} <span class="r">${last ? `${tfmt(last.real || last.t)} · ${esc(last.data?.model || "")}` : ""}</span></h3>
      ${last ? `<p class="thought">« ${esc(last.text)} »</p><p class="small muted" style="margin:10px 0 0">Décision : ${esc(last.data?.orders || "")}${last.data?.tools?.length ? ` · a consulté : ${esc(last.data.tools.join(", "))}` : ""}</p>` : `<div class="empty">Pas encore de pensée. ${d.running ? "Premier réveil imminent." : "Réveille-le."}</div>`}
      ${d.running && d.wake_minutes ? `<p class="small muted" style="margin:6px 0 0">Prochain réveil choisi : dans ${dur(d.next_tick_in || 0)}${d.wake_reason ? ` · « ${esc(d.wake_reason)} »` : ""}</p>` : ""}
      ${msg ? `<div class="notice blue" style="margin-top:14px"><b>Message pour toi :</b> ${esc(msg.text)}</div>` : ""}
      <div style="margin-top:18px">${positionsTable(p.positions)}</div>
    </div>
    <div class="side panel"><h3>Pressions</h3>${pressuresHtml(p)}</div>
  </section>
  <section class="row2" style="margin-top:16px">
    <div class="wide panel"><h3>Derniers évènements</h3><div class="feed scroll">${feed(d.events.slice(-25).reverse())}</div></div>
    <div class="side panel"><h3>Marché <span class="r">${d.exchanges ? Object.values(d.exchanges).filter(e => e.open).map(e => esc(e.name.split(" (")[0])).join(", ") || "bourses fermées" : ""}${d.exchanges ? " · crypto 24 h/24" : ""}</span></h3>${marketTable()}</div>
  </section>`;
}
function vBirth() {
  const d = S.d, r = d.config.worlds[S.mode].rules, g = d.cemetery[d.cemetery.length - 1];
  return `<div class="panel birth">
    <h2>${d.generation ? "La lignée attend" : "Donne-lui la vie"}</h2>
    <p class="muted" style="max-width:560px;margin:0 auto">${d.generation ? `${esc(g?.name || "")} est mort. ${g?.last_words ? `Ses derniers mots : « ${esc(g.last_words)} »` : ""}` : "Un nouvel être va naître avec un capital, un seuil de mort et un loyer à payer. Il devra gagner de l'argent pour survivre."}</p>
    <p class="small muted">Seuil de mort ${eur(r.death_threshold)} · loyer ${eur(r.rent_per_day)}/jour · réflexion toutes les ${r.tick_minutes} min${d.lessons.length ? ` · ${Math.min(8, d.lessons.length)} leçon(s) héritée(s)` : ""}</p>
    <div class="row" style="justify-content:center;margin-top:22px">
      <button class="btn primary" data-act="newgen" data-src="new">${S.mode === "paper" ? `Naissance avec ${eur(r.initial_capital, 0)} fictifs` : "Naissance avec de l'argent réel"}</button>
      ${d.vault.balance > r.death_threshold ? `<button class="btn" data-act="newgen" data-src="vault">Financer avec le coffre (${eur(d.vault.balance)})</button>` : ""}
    </div>
    ${S.mode === "paper" && !d.config.claude.api_key && !d.demo ? `<p class="small" style="color:var(--orange);margin-top:16px">Aucune clé Claude : ajoute-la dans Connexions, ou active la démo hors-ligne dans Réglages.</p>` : ""}
  </div>`;
}
function positionsTable(pos) {
  if (!pos.length) return `<div class="empty">Aucune position : tout est en cash.</div>`;
  return `<table><tr><th>Actif</th><th>Quantité</th><th>Prix moyen</th><th>Prix actuel</th><th>Valeur</th><th>P&L</th><th>Réflexes</th></tr>
  ${pos.map(x => `<tr><td><b>${esc(x.symbol)}</b> <span class="muted">${x.type === "stock" ? "action" : "crypto"}${x.venue === "sim" ? " · simulée" : x.venue === "primary" ? " · broker" : ""}</span></td><td>${x.qty.toPrecision(5)}</td>
  <td>${price(x.avg)}</td><td>${price(x.price)}</td><td>${eur(x.value)}</td><td class="${cls(x.pnl)}">${sgn(x.pnl_pct)} (${eur(x.pnl)})</td>
  <td>${x.tp ? reflexBar(x) : `<span class="muted">aucun</span>`}</td></tr>`).join("")}</table>`;
}
function reflexBar(x) {
  const lo = -x.sl, hi = x.tp, f = Math.max(0, Math.min(1, (x.pnl_pct - lo) / (hi - lo)));
  return `<div style="min-width:120px"><div class="bar life" style="height:6px"><i style="width:${f * 100}%"></i></div>
    <div class="spread small mono" style="margin-top:3px;font-size:10px"><span class="down">SL −${x.sl}%${x.broker_stop ? " · broker" : ""}</span><span class="up">TP +${x.tp}%</span></div></div>`;
}
function pressuresHtml(p) {
  const defs = S.d.pressure_defs || [], pr = p.pressures || {};
  const det = {
    survie: eur(p.equity - p.threshold) + " de marge",
    cash: `${nf(p.exposure, 0)} % investi`,
    diversif: `${p.positions.length} position(s) · ${(p.families_held || []).length} famille(s)${p.corr != null ? ` · corrélation ${nf(p.corr, 2)}` : ""}`,
    marche: p.btc_perf == null ? "—" : `toi ${sgn(p.my_perf, 1)} · marché ${sgn(p.btc_perf, 1)}`,
    faim: `${nf((S.d.clock - p.last_record) / 3600, 1)} h sans record`,
    palier: p.mission ? `objectif ${eur(p.mission.target)}` : "",
    loyer: eur(p.rent_now) + "/j", chute: eur(Math.max(0, p.peak - p.equity)) + " sous le record",
    audace: `${nf(p.spec_pct || 0, 0)} % en actifs spéculatifs`,
  };
  return defs.map(d => { const v = Math.round((pr[d.key] || 0) * 100); return `<div class="meter" style="margin-top:10px"><div class="lbl"><span>${esc(d.label)} <span style="opacity:.7">· ${esc(det[d.key] || "")}</span></span><b style="color:${v >= 70 ? "var(--red-t)" : v >= 35 ? "var(--orange)" : "var(--txt)"}">${v}</b></div><div class="bar ${v >= 70 ? "hot" : v >= 35 ? "stress" : "calm"}"><i style="width:${v}%"></i></div></div>`; }).join("")
    + (p.idle_xp_lost > 0.5 ? `<p class="small" style="color:var(--orange);margin:10px 0 0">XP perdus à cause du cash dormant : ${nf(p.idle_xp_lost, 0)}</p>` : "");
}
function statsKpis(p) {
  const st = p.stats || {};
  const vs = p.btc_perf == null ? null : p.my_perf - p.btc_perf;
  return `<div class="kpi"><div class="k">Taux de réussite</div><div class="v">${st.win_rate == null ? "—" : nf(st.win_rate, 0) + " %"}</div><div class="s">${st.wins || 0} gagnés · ${st.losses || 0} perdus</div></div>
    <div class="kpi"><div class="k">Série en cours</div><div class="v" style="color:${st.streak_win ? "var(--green-t)" : st.streak_win === false ? "var(--red-t)" : "var(--txt)"}">${st.streak ? (st.streak_win ? "🔥 " : "") + st.streak + (st.streak_win ? " gagnés" : " perdus") : "—"}</div><div class="s">trades clôturés d'affilée</div></div>
    <div class="kpi"><div class="k">Meilleur trade</div><div class="v up">${st.best ? sgn(st.best.pnl, 2, " €") : "—"}</div><div class="s">${st.best ? esc(st.best.symbol) : "aucun trade clôturé"}</div></div>
    <div class="kpi"><div class="k">Face au marché</div><div class="v ${vs == null ? "" : cls(vs)}">${vs == null ? "—" : sgn(vs, 1, " pts")}</div><div class="s">${vs == null ? "référence en attente" : vs >= 0 ? "il bat le marché" : "en retard sur le marché"}</div></div>`;
}
function sparkSvg(v) {
  if (!v || v.length < 2) return "";
  const mn = Math.min(...v), mx = Math.max(...v), r = mx - mn || 1;
  const pts = v.map((y, i) => `${(i / (v.length - 1) * 80).toFixed(1)},${(22 - (y - mn) / r * 20).toFixed(1)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 80 24"><polyline points="${pts}" fill="none" stroke="${v[v.length - 1] >= v[0] ? "var(--green)" : "var(--red)"}" stroke-width="1.5"/></svg>`;
}
function marketTable() {
  const m = S.d.market; if (!m.length) return `<div class="empty">Pas encore de données de marché.</div>`;
  return `<div class="scroll"><table><tr><th>Actif</th><th>Prix €</th><th>24 h</th><th>Tendance</th></tr>
  ${m.slice(0, 25).map(x => `<tr><td><b>${esc(x.symbol)}</b></td><td>${price(x.price_eur)}</td><td class="${cls(x.ch24h)}">${sgn(x.ch24h, 1)}</td><td>${sparkSvg(x.spark)}</td></tr>`).join("")}</table></div>`;
}
const agentName = id => (S.d.agents.find(a => a.id === id) || {}).name || id || "";
function feed(evs) {
  if (!evs.length) return `<div class="empty">Rien pour l'instant.</div>`;
  return evs.map(e => `<div class="ev ${e.kind}"><div class="tm">${tfmt(e.real || e.t)}</div><div>${e.agent && e.kind !== "thought" ? `<b>${esc(agentName(e.agent))}</b> · ` : ""}<span class="tx">${esc(e.kind === "thought" ? `${agentName(e.agent)} pense : ${e.text.slice(0, 260)}${e.text.length > 260 ? "…" : ""}` : e.text)}</span></div></div>`).join("");
}

/* ------------------------------------------------------------------ graphique */
function panelChart() {
  const p = prime();
  return `<div class="panel"><h3>Capital
    <span class="seg">${[["24h", "24 h"], ["7j", "7 j"], ["all", "Tout"]].map(([r, l]) => `<button class="${S.range === r ? "on" : ""}" data-range="${r}">${l}</button>`).join("")}</span></h3>
    ${S.d.history.length ? `<div class="chart-wrap"><canvas id="chart"></canvas><div class="tip" id="tip"></div></div>
    <div class="legend" style="margin-top:10px"><span><i style="background:var(--blue)"></i>Capital</span><span><i style="background:var(--red)"></i>Seuil de mort</span></div>`
    : `<div class="empty">La courbe apparaîtra après le premier réveil${p ? "" : " d'un bot"}.</div>`}</div>`;
}
function drawChart(cv) {
  let h = S.d.history.map(x => [x[5] || x[0], x[1], x[2], x[3], x[4]]); if (!h.length) return;
  const span = { "24h": 86400, "7j": 7 * 86400 }[S.range];
  if (span) { const t0 = h[h.length - 1][0] - span; h = h.filter(x => x[0] >= t0); if (h.length < 2) h = S.d.history.slice(-2).map(x => [x[5] || x[0], x[1], x[2], x[3], x[4]]); }
  const p = prime(), thr = p ? p.threshold : S.d.config.worlds[S.mode].rules.death_threshold;
  const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr;
  const c = cv.getContext("2d"); c.scale(dpr, dpr);
  const blue = css("--blue"), red = css("--red"), dim = css("--dim2"), grid = css("--fill2");
  const pad = { l: 8, r: 56, t: 10, b: 26 };
  const vals = h.map(x => x[1]).concat([thr]);
  let mn = Math.min(...vals), mx = Math.max(...vals); const rg = (mx - mn) || 1; mn -= rg * .08; mx += rg * .08;
  const t0 = h[0][0], t1 = h[h.length - 1][0] || t0 + 1;
  const X = t => pad.l + (t - t0) / Math.max(1, t1 - t0) * (W - pad.l - pad.r);
  const Y = v => pad.t + (1 - (v - mn) / (mx - mn)) * (H - pad.t - pad.b);
  c.font = "11px " + css("--sans"); c.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const v = mn + (mx - mn) * i / 4, y = Y(v);
    c.strokeStyle = grid; c.beginPath(); c.moveTo(pad.l, y); c.lineTo(W - pad.r, y); c.stroke();
    c.fillStyle = dim; c.fillText(nf(v, 0) + " €", W - pad.r + 8, y + 4);
  }
  c.setLineDash([5, 5]); c.strokeStyle = red; c.lineWidth = 1.5; c.beginPath(); c.moveTo(pad.l, Y(thr)); c.lineTo(W - pad.r, Y(thr)); c.stroke(); c.setLineDash([]);
  const g = c.createLinearGradient(0, pad.t, 0, H - pad.b);
  g.addColorStop(0, blue + "33"); g.addColorStop(1, blue + "00");
  c.beginPath(); h.forEach((x, i) => i ? c.lineTo(X(x[0]), Y(x[1])) : c.moveTo(X(x[0]), Y(x[1])));
  c.lineTo(X(t1), H - pad.b); c.lineTo(X(t0), H - pad.b); c.closePath(); c.fillStyle = g; c.fill();
  c.strokeStyle = blue; c.lineWidth = 2.5; c.lineJoin = "round"; c.beginPath();
  h.forEach((x, i) => i ? c.lineTo(X(x[0]), Y(x[1])) : c.moveTo(X(x[0]), Y(x[1]))); c.stroke();
  const lx = X(h[h.length - 1][0]), ly = Y(h[h.length - 1][1]);
  c.fillStyle = blue; c.beginPath(); c.arc(lx, ly, 4, 0, Math.PI * 2); c.fill();
  c.fillStyle = dim; c.fillText(tfmt(t0), pad.l, H - 6); const lt = tfmt(t1); c.fillText(lt, W - pad.r - c.measureText(lt).width, H - 6);
  const tip = $("#tip");
  cv.onmousemove = e => {
    const r = cv.getBoundingClientRect(), mxp = e.clientX - r.left;
    let best = h[0]; for (const x of h) if (Math.abs(X(x[0]) - mxp) < Math.abs(X(best[0]) - mxp)) best = x;
    tip.style.display = "block"; tip.style.left = Math.min(W - 170, Math.max(0, X(best[0]) + 10)) + "px"; tip.style.top = "10px";
    tip.innerHTML = `<span class="muted">${tfmt(best[0])}</span><br><b>${eur(best[1])}</b><br><span class="muted">stress ${best[4]}</span>`;
  };
  cv.onmouseleave = () => tip.style.display = "none";
}

/* ------------------------------------------------------------------ agents */
function vAgents() {
  const d = S.d, ag = d.agents.filter(a => a.alive || a.kind === "agent");
  const ranks = d.ranks.map((r, i) => `<tr><td><b>${esc(r.name)}</b></td><td>${r.xp}</td><td>×${r.rent_mult}</td><td>${r.pos_bonus >= 0 ? "+" : ""}${r.pos_bonus} pts</td><td>${{ base: "base", upgrade1: "amélioré", upgrade2: "supérieur" }[r.brain]}</td><td>${r.spawn ? "oui" : "—"}</td></tr>`).join("");
  return `<div class="grid g2">${ag.length ? ag.map(agentCard).join("") : `<div class="panel"><div class="empty">Aucun agent vivant.</div></div>`}</div>
  <div class="panel" style="margin-top:16px"><h3>Échelle des récompenses</h3>
   <table><tr><th>Rang</th><th>XP</th><th>Loyer</th><th>Position max</th><th>Cerveau</th><th>Sous-agents</th></tr>${ranks}</table>
   <p class="small muted">XP : +15 par euro de bénéfice encaissé (bonus pour les gains d'affilée), +20 par euro gagné au-dessus du record, +100 à +600 par palier franchi, −75 par palier raté, et des XP perdus chaque heure où trop de cash dort. Un sous-agent rapporte 25 % de ses gains en XP à son parent.</p></div>`;
}
function agentCard(a) {
  return `<div class="agent ${a.alive ? "" : "dead"}">
    <div class="spread"><div><b style="font-size:16px">${esc(a.name)}</b> <span class="chip ${a.kind === "prime" ? "c" : "v"}">${a.kind === "prime" ? "principal" : "sous-agent"}</span> ${a.alive ? "" : `<span class="chip b">mort</span>`}</div><span class="mono">${eur(a.equity)}</span></div>
    ${a.strategy ? `<p class="small muted">Stratégie : « ${esc(a.strategy)} »</p>` : ""}
    <div class="row small" style="margin:10px 0"><span class="chip">alloué ${eur(a.allocated)}</span><span class="chip b">seuil ${eur(a.threshold)}</span><span class="chip">loyer ${eur(a.rent_now)}/j</span><span class="chip w">stress ${a.stress}</span>${a.kind === "prime" ? `<span class="chip v">${esc(a.rank_name)}</span>` : ""}<span class="chip">humeur : ${esc(a.mood || "—")}</span></div>
    <div class="row small muted"><span>Gains réalisés <b class="${cls(a.realized)}">${eur(a.realized)}</b></span><span>Loyer payé ${eur(a.rent_paid)}</span>${a.brain_cost_eur ? `<span>Cerveau payé ${eur(a.brain_cost_eur)}</span>` : ""}</div>
    ${a.last_thought ? `<div class="thought small" style="margin-top:12px">${esc(a.last_thought)}</div>` : ""}
    ${a.memory.length ? `<p class="small muted" style="margin:12px 0 4px">Mémoire</p><ul class="small" style="margin:0;padding-left:18px">${a.memory.slice(-5).map(m => `<li>${esc(m)}</li>`).join("")}</ul>` : ""}
    ${a.watchlist.length ? `<p class="small muted">Surveille : ${a.watchlist.map(esc).join(", ")}</p>` : ""}
    ${a.positions.length ? `<div style="margin-top:10px">${positionsTable(a.positions)}</div>` : ""}
  </div>`;
}

/* ------------------------------------------------------------------ journal */
function vJournal() {
  const d = S.d, kinds = { all: "Tout", thought: "Pensées", trade: "Ordres", mission: "Missions", rank: "Rangs", spawn: "Agents", message: "Messages", error: "Erreurs", death: "Morts" };
  const evs = d.events.filter(e => S.filter === "all" || e.kind === S.filter).reverse();
  const full = evs.map(e => e.kind === "thought"
    ? `<div class="ev thought"><div class="tm">${tfmt(e.real || e.t)}</div><div><b>${esc(agentName(e.agent))}</b> <span class="chip w">${esc(e.data?.mood || "")}</span> <span class="chip">stress ${e.data?.stress ?? "?"}</span> <span class="chip c">${esc(e.data?.model || "")}</span><div class="thought small" style="margin-top:8px">${esc(e.text)}</div><div class="small muted" style="margin-top:6px">Décision : ${esc(e.data?.orders || "")}${e.data?.tools?.length ? ` · a consulté : ${esc(e.data.tools.join(", "))}` : ""}</div></div></div>`
    : feed([e])).join("");
  const tr = d.trades.slice().reverse();
  return `<div class="grid g2"><div class="panel"><h3>Journal de bord</h3>
    <div class="filters">${Object.entries(kinds).map(([k, v]) => `<button data-filter="${k}" class="${S.filter === k ? "on" : ""}">${v}</button>`).join("")}</div>
    <div class="feed" style="max-height:75vh;overflow:auto">${full || `<div class="empty">Rien ici.</div>`}</div></div>
    <div class="panel"><h3>Historique des ordres <span class="r small">${tr.length}</span></h3><div style="max-height:80vh;overflow:auto">
    ${tr.length ? `<table><tr><th>Quand</th><th>Agent</th><th>Ordre</th><th>Montant</th><th>Prix</th><th>Résultat</th></tr>${tr.map(t => `<tr title="${esc(t.reason)}"><td>${tfmt(t.real || t.t)}</td><td>${esc(agentName(t.agent))}</td><td class="${t.side === "ACHAT" ? "up" : "down"}">${t.side} ${esc(t.symbol)}</td><td>${eur(t.eur)}</td><td>${price(t.price_eur)}</td><td class="${t.pnl == null ? "" : cls(t.pnl)}">${t.pnl == null ? "—" : eur(t.pnl)}</td></tr>`).join("")}</table>` : `<div class="empty">Aucun ordre.</div>`}</div></div></div>`;
}

/* ------------------------------------------------------------------ coffre */
function vVault() {
  const d = S.d, v = d.vault, p = prime(), u = d.api_usage;
  const rentTotal = d.agents.reduce((s, a) => s + a.rent_paid, 0);
  return `<div class="grid g2">
    <div class="panel"><h3>Coffre ${S.mode === "paper" ? "(fictif)" : "(réel)"}</h3>
      <div class="hero-eq" style="font-size:48px">${eur(v.balance)}</div>
      <p class="muted small">Le loyer payé par le bot s'accumule ici, ainsi que ce qui reste quand il meurt. Le bot ne peut pas y toucher.</p>
      <div class="row" style="margin:16px 0">
        <button class="btn primary" data-act="reinvest" ${p && v.balance > 0 ? "" : "disabled"}>↺ Réinvestir dans le bot</button>
        <button class="btn" data-act="withdraw" ${v.balance > 0 ? "" : "disabled"}>⇩ Récupérer</button>
      </div>
      <div class="kpis" style="grid-template-columns:repeat(2,1fr)">
        <div class="kpi"><div class="k">Déjà récupéré</div><div class="v">${eur(v.withdrawn)}</div></div>
        <div class="kpi"><div class="k">Loyers versés (vivants)</div><div class="v">${eur(rentTotal)}</div></div>
      </div>
      ${S.mode === "live" ? `<div class="notice" style="margin-top:16px">En mode réel, l'argent du coffre reste physiquement sur ton compte broker : il est simplement <b>réservé</b>, et le bot ne peut plus l'utiliser. « Récupérer » le sort de la comptabilité de NOVA ; tu peux ensuite le retirer depuis ton broker.</div>` : ""}
    </div>
    <div class="panel"><h3>Coût du cerveau (API Claude)</h3>
      <div class="kpis" style="grid-template-columns:repeat(2,1fr)">
        <div class="kpi"><div class="k">Appels</div><div class="v">${u.calls}</div></div>
        <div class="kpi"><div class="k">Coût estimé</div><div class="v">${nf(u.cost_usd, 3)} $</div><div class="s">${nf(u.input_tokens / 1000, 0)} k tokens entrée · ${nf(u.output_tokens / 1000, 0)} k sortie</div></div>
      </div>
      <p class="small muted">Estimation à partir des prix renseignés dans Connexions. Le montant exact est sur ta Console Anthropic.</p>
    </div>
  </div>
  <div class="panel" style="margin-top:16px"><h3>Mouvements du coffre</h3>
    ${v.history.length ? `<table><tr><th>Quand</th><th>Mouvement</th><th>Montant</th></tr>${v.history.slice(-60).reverse().map(x => `<tr><td>${tfmt(x.t)}</td><td class="t">${esc(x.type)}</td><td class="${cls(x.amount)}">${eur(x.amount)}</td></tr>`).join("")}</table>` : `<div class="empty">Les loyers arrivent en continu. Les réinvestissements, retraits et héritages apparaîtront ici.</div>`}
  </div>`;
}

/* ------------------------------------------------------------------ cimetière */
function vGrave() {
  const d = S.d, p = prime(), m = S.mode;
  const link = (gen, kind) => `/api/${kind === "csv" ? "export.zip" : "report"}?mode=${m}${gen != null ? "&gen=" + gen : ""}`;
  const graves = d.cemetery.slice().reverse().map(g => `<div class="grave"><div class="cross">†</div><b>${esc(g.name)}</b>
    <div class="small muted">${tfmt(g.born_real || g.born)} → ${tfmt(g.died_real || g.died)} · ${nf((g.died - g.born) / 86400, 1)} jours</div>
    <q>${esc(g.last_words || "…")}</q>
    <div class="small">Fin à ${eur(g.final_value ?? 0)} · record ${eur(g.peak)} (né avec ${eur(g.allocated)}) · ${esc(g.rank)}</div>
    <div class="small muted">${esc(g.cause)} · paliers ${esc(g.missions)} · <span class="chip ${g.memory_on === false ? "" : "c"}">mémoire ${g.memory_on === false ? "désactivée" : "activée"}</span></div>
    ${(g.lessons || []).length ? `<details style="margin-top:10px;text-align:left"><summary class="small">Ses ${g.lessons.length} leçon(s)</summary><ul class="small" style="padding-left:18px">${g.lessons.map(x => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}
    <div class="row" style="justify-content:center;margin-top:12px"><a class="btn small" href="${link(g.generation)}" target="_blank" rel="noopener">Rapport</a><a class="btn small" href="${link(g.generation, "csv")}">Données (CSV)</a></div></div>`).join("");
  return `<div class="panel" style="margin-bottom:16px"><h3>Rapports et exports</h3>
    <div class="row">
      <a class="btn primary small" href="${link(null)}" target="_blank" rel="noopener">Rapport de toutes les vies</a>
      <a class="btn small" href="${link(null, "csv")}">Toutes les données (CSV)</a>
      ${p ? `<a class="btn small" href="${link(d.generation)}" target="_blank" rel="noopener">Rapport de la vie en cours</a>` : ""}
    </div>
    <p class="small muted" style="margin:10px 0 0">Les rapports s'ouvrent dans un nouvel onglet : utilise « Imprimer / enregistrer en PDF ». Les CSV s'ouvrent dans Excel.</p></div>
  <div class="panel" style="margin-bottom:16px"><h3>Sagesse de la lignée <span class="r">${d.wisdom.length}/10 · mémoire ${d.config.worlds[m].rules.memory_enabled === false ? "désactivée pour la prochaine vie" : "activée"}</span></h3>
    ${d.wisdom.length ? `<ol style="margin:0;padding-left:20px">${d.wisdom.map(x => `<li style="margin:6px 0">${esc(x.text)} <span class="small muted">(gén ${x.gen})</span></li>`).join("")}</ol>`
      : `<div class="empty">Encore vide. À chaque mort, le bot fait le bilan de sa vie et ses leçons rejoignent cette sagesse.</div>`}</div>
  <div class="grid g3">${graves || `<div class="panel"><div class="empty">Personne n'est encore mort. Pourvu que ça dure.</div></div>`}</div>`;
}

/* ------------------------------------------------------------------ connexions */
const BROKER_HELP = {
  alpaca_paper: `Gratuit. Crée un compte sur <a href="https://alpaca.markets" target="_blank">alpaca.markets</a>, passe sur « Paper Trading » puis génère tes clés API. Actions US et crypto.`,
  binance_testnet: `Gratuit. Connecte-toi sur <a href="https://testnet.binance.vision" target="_blank">testnet.binance.vision</a> puis génère une clé HMAC. Crypto uniquement, prix du testnet.`,
  alpaca_live: `Compte réel Alpaca (vérifie l'éligibilité depuis la France). Utilise des clés <b>Live</b>.`,
  binance_live: `Compte réel Binance. Crée une clé avec <b>Spot trading activé</b> et <b>retraits désactivés</b>, idéalement restreinte à ton adresse IP.`,
};
function vConnect() {
  const c = S.d.config, b = S.d.brokers;
  const inp = (path, v, type = "text", ph = "") => `<input data-path="${path}" type="${type}" value="${esc(v)}" placeholder="${esc(ph)}" autocomplete="off">`;
  const sel = (path, opts, v) => `<select data-path="${path}">${opts.map(o => `<option value="${o}" ${o === v ? "selected" : ""}>${esc(b.labels[o])}</option>`).join("")}</select>`;
  return `<div class="stack">
  <div class="panel"><h3>Cerveau — API Claude</h3>
    <div class="form-grid">
      <div class="field"><label>Clé API Anthropic</label>${inp("claude.api_key", c.claude.api_key, "password", "sk-ant-...")}<span class="hint">À créer sur <a href="https://console.anthropic.com" target="_blank">console.anthropic.com</a> (crédits prépayés, séparés de l'abonnement Claude).</span></div>
      <div class="field"><label>Cerveau de base</label>${inp("claude.models.base", c.claude.models.base)}</div>
      <div class="field"><label>Cerveau amélioré (rang Trader)</label>${inp("claude.models.upgrade1", c.claude.models.upgrade1)}</div>
      <div class="field"><label>Cerveau supérieur (rang Architecte)</label>${inp("claude.models.upgrade2", c.claude.models.upgrade2)}</div>
    </div>
    <div class="row" style="margin-top:14px;gap:22px">
      <label class="toggle"><input type="checkbox" data-path="claude.brain_upgrade_reward" ${c.claude.brain_upgrade_reward ? "checked" : ""}> Récompense : cerveau plus puissant en montant de rang</label>
      <label class="toggle"><input type="checkbox" data-path="claude.bot_pays_brain" ${c.claude.bot_pays_brain ? "checked" : ""}> Le bot paie lui-même son cerveau (coût API déduit de son capital)</label>
    </div>
    <details style="margin-top:12px"><summary class="small muted">Prix utilisés pour estimer le coût ($ par million de tokens, à vérifier sur la page tarifs d'Anthropic)</summary>
      <div class="form-grid" style="margin-top:10px">${Object.entries(c.claude.pricing).map(([m, p]) => `<div class="field"><label>${esc(m)} (entrée / sortie)</label><div class="row" style="flex-wrap:nowrap"><input type="number" step="0.01" data-path="claude.pricing.${m}.0" value="${p[0]}"><input type="number" step="0.01" data-path="claude.pricing.${m}.1" value="${p[1]}"></div></div>`).join("")}</div>
    </details>
    <div class="row" style="margin-top:14px"><button class="btn" data-test="claude">Tester Claude</button></div>
  </div>
  <div class="panel"><h3>Brokers</h3>
    <div class="form-grid" style="margin-bottom:16px">
      <div class="field"><label>Broker du monde SIMULATION</label>${sel("worlds.paper.broker", b.paper, c.worlds.paper.broker)}</div>
      <div class="field"><label>Broker du monde RÉEL</label>${sel("worlds.live.broker", b.live, c.worlds.live.broker)}</div>
    </div>
    <div class="grid g2">${["alpaca_paper", "binance_testnet", "alpaca_live", "binance_live"].map(k => `<div class="conn">
      <div class="spread"><h4>${esc(b.labels[k])}</h4><span class="chip ${k.endsWith("live") ? "b" : "g"}">${k.endsWith("live") ? "argent réel" : "fictif"}</span></div>
      <p class="small muted">${BROKER_HELP[k]}</p>
      <div class="form-grid"><div class="field"><label>Clé API</label>${inp(`brokers.${k}.key`, c.brokers[k].key, "password")}</div>
      <div class="field"><label>Secret</label>${inp(`brokers.${k}.secret`, c.brokers[k].secret, "password")}</div></div>
      <div class="row" style="margin-top:10px"><button class="btn" data-test="${k}">Tester la connexion</button></div></div>`).join("")}</div>
    <div class="conn" style="margin-top:16px"><h4>Simulateur interne</h4><p class="small muted">Aucune clé nécessaire. Il utilise les vrais prix du marché (Binance public pour la crypto, Yahoo Finance pour les actions) et simule les frais et le glissement. C'est le meilleur point de départ.</p>
      <div class="row"><button class="btn" data-test="sim">Tester</button><button class="btn" data-test="market">Tester les données de marché</button></div></div>
  </div>
  <div class="row"><button class="btn primary" data-save="1">Enregistrer les connexions</button><span class="small muted">Tout est stocké uniquement sur ton ordinateur (dossier data/).</span></div>
  </div>`;
}

/* ------------------------------------------------------------------ réglages */
const RULES = [
  ["initial_capital", "Capital de naissance (€)", "Montant par défaut d'une nouvelle génération."],
  ["death_threshold", "Seuil de mort (€)", "En dessous, le bot meurt."],
  ["rent_per_day", "Loyer par jour (€)", "Prélevé en continu et versé dans le coffre."],
  ["tick_minutes", "Réveil par défaut (min)", "Si le bot ne choisit pas lui-même. 1 réveil = 1 appel à Claude par agent."],
  ["max_position_pct", "Position max par actif (%)", "Avant le bonus de rang."],
  ["max_order_eur", "Ordre max (€)", "Garde-fou par ordre."],
  ["max_daily_loss_pct", "Perte journalière max (%)", "Au-delà, le bot est mis en pause."],
  ["max_agents", "Sous-agents max", ""],
  ["agent_rent_ratio", "Ratio de loyer des sous-agents", "Loyer agent = loyer × ratio × part du capital."],
  ["universe_size", "Cryptos dans le radar", "Les plus échangées sur Binance."],
  ["sim_fee_pct", "Frais simulés (%)", "Simulateur interne uniquement."],
  ["sim_slippage_pct", "Glissement simulé (%)", "Simulateur interne uniquement."],
  ["target_exposure_pct", "Exposition visée (%)", "Part du capital qui doit être investie."],
  ["target_positions", "Positions visées", "Nombre minimum d'actifs différents."],
  ["target_families", "Familles d'actifs visées", "Grosses cryptos, autres cryptos, actions, indices, secteurs, or/obligations."],
  ["idle_xp_penalty_per_hour", "XP perdus / heure (cash dormant)", "Quand l'exposition est 20 pts sous l'objectif."],
  ["default_tp_pct", "Prise de profit par défaut (%)", "Si le bot n'en donne pas."],
  ["default_sl_pct", "Stop-loss par défaut (%)", "Si le bot n'en donne pas."],
  ["reflex_seconds", "Vérification des réflexes (s)", "TP/SL contrôlés sans IA."],
  ["wake_min_minutes", "Réveil minimum (min)", "Le bot ne peut pas se réveiller plus souvent."],
  ["wake_max_minutes", "Réveil maximum (min)", "Ni dormir plus longtemps."],
  ["wake_move_pct", "Réveil forcé si mouvement (%)", "Une position qui bouge autant le réveille."],
  ["profit_xp_per_eur", "XP par € encaissé", "Récompense d'une vente gagnante."],
  ["streak_xp_bonus", "Bonus de série (XP)", "Par gain d'affilée, à partir du 2e."],
];
function vSettings() {
  const c = S.d.config, r = c.worlds[S.mode].rules, live = S.mode === "live";
  const th = themePref();
  const cl = S.d.client || {}, rm = c.remote || {};
  const phone = `<div class="panel"><h3>Accès depuis le téléphone</h3>
    <p class="small muted" style="margin-top:0">Permet d'ouvrir NOVA depuis un autre appareil, protégé par un code PIN. Les réglages, les connexions, l'armement du réel et la réinitialisation restent possibles uniquement sur cet ordinateur.</p>
    <div class="form-grid">
      <div class="field"><label>${rm.pin_hash ? "Nouveau code PIN (laisse vide pour garder l'actuel)" : "Code PIN (6 chiffres ou plus)"}</label><input type="password" inputmode="numeric" autocomplete="new-password" data-path="remote.pin" value=""></div>
    </div>
    <div class="row" style="margin-top:12px;gap:22px">
      <label class="toggle"><input type="checkbox" data-path="remote.enabled" ${rm.enabled ? "checked" : ""}> Autoriser l'accès depuis le téléphone</label>
      <label class="toggle"><input type="checkbox" data-path="remote.read_only" ${rm.read_only ? "checked" : ""}> Lecture seule (le téléphone ne peut rien modifier)</label>
    </div>
    ${rm.enabled ? (cl.bound_lan
      ? `<div class="notice blue" style="margin-top:14px">Sur ton téléphone, connecté au même Wi-Fi, ouvre <b>http://${esc(cl.lan_ip)}:${cl.port}</b>. Avec Tailscale, utilise l'adresse Tailscale de cet ordinateur à la place, avec le même :${cl.port}.</div>`
      : `<div class="notice" style="margin-top:14px">Accès activé : <b>ferme NOVA et relance-le</b> pour qu'il s'ouvre au réseau. Windows te demandera peut-être d'autoriser Python dans le pare-feu : choisis « Réseaux privés ».</div>`) : ""}
    <div class="row" style="margin-top:12px"><button class="btn primary" data-save="1">Enregistrer</button></div>
  </div>`;
  return `<div class="stack">${phone}
  <div class="panel"><h3>Apparence</h3>
    <div class="spread"><div><div style="font-weight:600">Thème</div><div class="small muted">Enregistré sur cet appareil.</div></div>
    <span class="seg" role="group" aria-label="Thème">${[["light", "Clair"], ["dark", "Sombre"], ["auto", "Automatique"]].map(([k, l]) => `<button data-theme-set="${k}" class="${th === k ? "on" : ""}">${l}</button>`).join("")}</span></div>
  </div>
  <div class="panel"><h3>Appétit pour le risque <span class="r">monde ${live ? "Réel" : "Simulation"}</span></h3>
    <div class="form-grid"><div class="field"><label>Style du bot</label>
      <select data-path="worlds.${S.mode}.rules.risk_profile">${[["prudent", "Prudent — préserver le capital"], ["equilibre", "Équilibré — petite poche spéculative (10 %)"], ["agressif", "Agressif — memecoins et actifs explosifs (30 %), XP ×2"], ["kamikaze", "Kamikaze — tout pour les coups énormes (50 %), XP ×3"]].map(([k, l]) => `<option value="${k}" ${(r.risk_profile || "equilibre") === k ? "selected" : ""}>${l}</option>`).join("")}</select>
      <span class="hint">Change son discours, la part de son capital qu'il doit oser sur des actifs très volatils (pression « Manque d'audace »), la taille maximale de ses positions et l'XP de ses gains spéculatifs. Plus de risque = plus de chances de gros gains… et de mourir vite.</span></div></div>
    <div class="row" style="margin-top:12px"><button class="btn primary" data-save="1">Enregistrer</button></div>
  </div>
  <div class="panel"><h3>Règles du monde ${live ? "Réel" : "Simulation"} <span class="r small muted">change de monde en haut pour régler l'autre</span></h3>
    <div class="form-grid">${RULES.map(([k, l, h]) => `<div class="field"><label>${l}</label><input type="number" step="any" data-path="worlds.${S.mode}.rules.${k}" value="${r[k] ?? ""}"><span class="hint">${h}</span></div>`).join("")}
      <div class="field"><label>Paliers (% au-dessus du capital de naissance)</label><input type="text" data-path="worlds.${S.mode}.rules.palier_steps" value="${esc(r.palier_steps || "")}"><span class="hint">Séparés par des virgules. La deadline s'allonge à chaque palier.</span></div></div>
    <div class="row" style="margin-top:14px;gap:22px">
      <label class="toggle"><input type="checkbox" data-path="worlds.${S.mode}.rules.allow_crypto" ${r.allow_crypto ? "checked" : ""}> Crypto autorisée</label>
      <label class="toggle"><input type="checkbox" data-path="worlds.${S.mode}.rules.allow_stocks" ${r.allow_stocks ? "checked" : ""}> Actions US autorisées</label>
      <label class="toggle"><input type="checkbox" data-path="worlds.${S.mode}.rules.broker_stops" ${r.broker_stops !== false ? "checked" : ""}> Déposer aussi le stop-loss chez le broker (Alpaca) : protège même ordinateur éteint</label>
      <label class="toggle"><input type="checkbox" data-path="worlds.${S.mode}.rules.stock_when_open" ${r.stock_when_open !== false ? "checked" : ""}> Pression pour détenir au moins une action/ETF quand la bourse est ouverte</label>
      <label class="toggle"><input type="checkbox" data-path="worlds.${S.mode}.rules.memory_enabled" ${r.memory_enabled !== false ? "checked" : ""}> Mémoire entre les vies (la prochaine génération hérite de la sagesse)</label>
      ${live ? "" : `<label class="toggle"><input type="checkbox" data-path="market.offline_demo" ${c.market.offline_demo ? "checked" : ""}> Démo hors-ligne (marché synthétique accéléré, sans IA ni coût)</label>`}
    </div>
    <p class="small muted">Le seuil et le loyer s'appliquent aux nouvelles générations. Les limites d'ordre, la fréquence et la perte max s'appliquent tout de suite.</p>
    <div class="row" style="margin-top:12px"><button class="btn primary" data-save="1">Enregistrer</button></div>
  </div>
  ${live ? `<div class="panel ${c.worlds.live.armed ? "danger" : ""}"><h3>Armement du mode réel</h3>
    <div class="notice red"><b>Ici, le bot passe de vrais ordres avec ton argent.</b> Un bot autonome peut tout perdre rapidement, surtout sur les memecoins. N'alloue que ce que tu acceptes de perdre. Vérifie d'abord qu'il survit plusieurs semaines en simulation. Utilise des clés sans droit de retrait.</div>
    <p>Statut : <b style="color:${c.worlds.live.armed ? "var(--red-t)" : "var(--orange)"}">${c.worlds.live.armed ? "Armé" : "Désarmé"}</b></p>
    ${c.worlds.live.armed ? `<button class="btn" data-act="disarm">Désarmer (met le bot en pause)</button>` : `<div class="field" style="max-width:420px"><label>Pour armer, tape : <b>${esc(S.d.arm_phrase)}</b></label><input id="arm-phrase"></div><div class="row" style="margin-top:10px"><button class="btn danger" data-act="arm">Armer le mode réel</button></div>`}
  </div>` : `<div class="panel"><h3>Zone de danger</h3><p class="small muted">Efface tout le monde Simulation (bots, coffre, historique, cimetière). Les connexions sont conservées.</p><button class="btn danger" data-act="reset">Réinitialiser la simulation</button></div>`}
  </div>`;
}

/* ------------------------------------------------------------------ formulaires */
function setPath(obj, path, val) {
  const ks = path.split("."); let o = obj;
  ks.slice(0, -1).forEach((k, i) => { const nk = ks[i + 1]; o[k] = o[k] ?? (/^\d+$/.test(nk) ? [] : {}); o = o[k]; });
  o[ks[ks.length - 1]] = val;
}
function bindForms() { }
async function saveForm() {
  const patch = {};
  document.querySelectorAll("[data-path]").forEach(el => {
    let v = el.type === "checkbox" ? el.checked : el.value;
    if (el.type === "number") v = parseFloat(v);
    if (el.type === "number" && isNaN(v)) return;
    setPath(patch, el.dataset.path, v);
  });
  const r = await api("/api/config", patch);
  r.ok ? toast(r.msg) : toast(r.error, "err");
  S.formKey = ""; await poll();
}

/* ------------------------------------------------------------------ évènements */
document.addEventListener("click", async e => {
  const t = e.target.closest("[data-mode],[data-tab],[data-act],[data-test],[data-save],[data-filter],[data-range],[data-theme-set]");
  if (!t) return;
  if (t.dataset.themeSet) { applyTheme(t.dataset.themeSet); t.parentElement.querySelectorAll("button").forEach(b => b.classList.toggle("on", b === t)); return; }
  if (t.dataset.mode) { S.mode = t.dataset.mode; localStorage.setItem("nova.mode", S.mode); S.formKey = ""; S.d = null; $("#main").innerHTML = ""; return poll(); }
  if (t.dataset.tab) { S.tab = t.dataset.tab; S.formKey = ""; window.scrollTo(0, 0); return render(); }
  if (t.dataset.filter) { S.filter = t.dataset.filter; return render(); }
  if (t.dataset.range) { S.range = t.dataset.range; return render(); }
  if (t.dataset.save) return saveForm();
  if (t.dataset.test) {
    t.disabled = true; const old = t.textContent; t.textContent = "Test en cours…";
    if (S.tab === "connect") await saveForm();
    const r = await api("/api/test", { target: t.dataset.test });
    r.ok ? toast(r.msg) : toast(r.error, "err"); t.disabled = false; t.textContent = old; return;
  }
  const a = t.dataset.act, live = S.mode === "live";
  if (a === "start" || a === "pause" || a === "tick") return act(a);
  if (a === "panic") { if (await ask({ title: "Tout vendre ?", text: "Toutes les positions de tous les agents sont vendues au prix du marché, puis le bot est mis en pause.", input: false, confirm: "Tout vendre", danger: true })) act("panic"); return; }
  if (a === "fund") {
    const v = await ask({ title: live ? "Allouer de l'argent réel" : "Donner des fonds fictifs", text: live ? "L'argent doit déjà être déposé sur ton compte broker. NOVA vérifie le solde avant d'accepter." : "Le bot reçoit ce montant en argent fictif. Ça ne compte pas comme un gain (aucun XP).", value: "10" });
    if (v) act("fund", { amount: parseFloat(v) }); return;
  }
  if (a === "reinvest") { const v = await ask({ title: "Réinvestir le coffre", text: "Le montant repart dans le cash du bot.", value: Math.floor(S.d.vault.balance * 100) / 100 }); if (v) act("reinvest", { amount: parseFloat(v) }); return; }
  if (a === "withdraw") { const v = await ask({ title: "Récupérer du coffre", text: live ? "Le montant sort de la comptabilité de NOVA. Retire-le ensuite depuis ton broker." : "Le montant sort du coffre fictif.", value: Math.floor(S.d.vault.balance * 100) / 100 }); if (v) act("withdraw", { amount: parseFloat(v) }); return; }
  if (a === "newgen") {
    const src = t.dataset.src, r = S.d.config.worlds[S.mode].rules;
    const v = await ask({ title: "Donner la vie", text: src === "vault" ? "Le capital est pris dans le coffre." : live ? "Argent réel : il doit déjà être disponible sur ton compte broker." : "Capital fictif de départ.", value: src === "vault" ? Math.floor(S.d.vault.balance * 100) / 100 : r.initial_capital, confirm: "Naissance" });
    if (v) act("newgen", { amount: parseFloat(v), source: src }); return;
  }
  if (a === "reset") { if (await ask({ title: "Réinitialiser la simulation ?", text: "Tout l'historique du monde Simulation sera effacé.", input: false, confirm: "Tout effacer", danger: true })) { await act("reset"); } return; }
  if (a === "arm") { await act("arm", { phrase: $("#arm-phrase").value }); S.formKey = ""; return render(); }
  if (a === "disarm") { await act("disarm"); S.formKey = ""; return render(); }
});
window.addEventListener("resize", () => { const cv = $("#chart"); if (cv) drawChart(cv); });
poll();
