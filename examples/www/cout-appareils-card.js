/*
 * Carte Lovelace « Coût par appareil » (heures pleines / heures creuses).
 *
 * Lit les appareils du tableau Énergie de HA (energy/get_prefs), leur consommation heure par heure
 * (recorder/statistics_during_period, variation horaire), range chaque heure en heures creuses ou
 * pleines selon la plage réglée (22 h - 6 h par défaut, fuseau de HA) et multiplie par le prix
 * correspondant. Aucun capteur à créer : l'historique existant est utilisé tel quel.
 *
 * Installation : copier ce fichier dans /config/www/, ajouter la ressource
 * /local/cout-appareils-card.js (type module), puis :
 *   type: custom:cout-appareils-card
 *   price_hp: input_number.prix_kwh_heures_pleines
 *   price_hc: input_number.prix_kwh_heures_creuses
 *   hc_start: 22        # début des heures creuses (heure locale)
 *   hc_end: 6           # fin des heures creuses
 *   period: month       # période affichée au départ : today, yesterday, week, month, last_month, year
 *   grid: sensor.linky_energie_soutiree_reseau   # facultatif : compteur du réseau (kWh). Ajoute la
 *                       # ligne « Reste de la maison » (réseau moins appareils, heure par heure) et
 *                       # le total réellement soutiré, donc facturé.
 */

const PERIODES = [
  ["today", "Aujourd'hui"],
  ["yesterday", "Hier"],
  ["week", "7 jours"],
  ["month", "Ce mois"],
  ["last_month", "Mois dernier"],
  ["year", "Cette année"],
];

const euro = (v) =>
  v.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €";
const kwh = (v) =>
  v.toLocaleString("fr-FR", { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + " kWh";

// Décalage (minutes) du fuseau `tz` par rapport à UTC à l'instant `date`.
function tzOffset(date, tz) {
  const p = {};
  for (const x of new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(date)) p[x.type] = x.value;
  const asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
  return (asUtc - date.getTime()) / 60000;
}
// Minuit (heure de `tz`) du jour y-m-d, en Date UTC.
function midnight(y, m, d, tz) {
  const guess = new Date(Date.UTC(y, m - 1, d, 0, 0, 0));
  return new Date(guess.getTime() - tzOffset(guess, tz) * 60000);
}
function partsIn(date, tz) {
  const p = {};
  for (const x of new Intl.DateTimeFormat("en-US", {
    timeZone: tz, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit",
  }).formatToParts(date)) p[x.type] = +x.value;
  return p;
}

class CoutAppareilsCard extends HTMLElement {
  setConfig(config) {
    this._config = {
      price_hp: "input_number.prix_kwh_heures_pleines",
      price_hc: "input_number.prix_kwh_heures_creuses",
      hc_start: 22,
      hc_end: 6,
      period: "month",
      title: "Coût par appareil",
      ...config,
    };
    this._period = this._config.period;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._load();
  }

  getCardSize() { return 8; }
  getGridOptions() { return { columns: 12, min_columns: 6 }; }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), 10 * 60 * 1000);
  }
  disconnectedCallback() { clearInterval(this._timer); }

  _isHc(hour) {
    const { hc_start: s, hc_end: e } = this._config;
    return s > e ? hour >= s || hour < e : hour >= s && hour < e;
  }

  _range() {
    const tz = this._hass.config.time_zone;
    const now = new Date();
    const t = partsIn(now, tz);
    const today = midnight(t.year, t.month, t.day, tz);
    const day = 86400000;
    switch (this._period) {
      case "today": return [today, now];
      case "yesterday": return [new Date(today.getTime() - day), today];
      case "week": return [new Date(today.getTime() - 6 * day), now];
      case "last_month": {
        const y = t.month === 1 ? t.year - 1 : t.year, m = t.month === 1 ? 12 : t.month - 1;
        return [midnight(y, m, 1, tz), midnight(t.year, t.month, 1, tz)];
      }
      case "year": return [midnight(t.year, 1, 1, tz), now];
      default: return [midnight(t.year, t.month, 1, tz), now];
    }
  }

  _price(entity) {
    const v = parseFloat(this._hass.states[entity]?.state);
    return Number.isFinite(v) ? v : NaN;
  }

  async _load() {
    if (!this._hass || this._loading) return;
    this._loading = true;
    this._error = null;
    this._render();
    try {
      const prefs = await this._hass.callWS({ type: "energy/get_prefs" });
      const devices = (prefs.device_consumption || []).map((d) => ({
        id: d.stat_consumption,
        name: d.name || this._hass.states[d.stat_consumption]?.attributes?.friendly_name || d.stat_consumption,
      }));
      const [start, end] = this._range();
      const stats = await this._hass.callWS({
        type: "recorder/statistics_during_period",
        start_time: start.toISOString(),
        end_time: end.toISOString(),
        statistic_ids: [...devices.map((d) => d.id), ...(this._config.grid ? [this._config.grid] : [])],
        period: "hour",
        types: ["change"],
        units: { energy: "kWh" },
      });
      const tz = this._hass.config.time_zone;
      const hp = this._price(this._config.price_hp), hc = this._price(this._config.price_hc);
      const known = new Map(); // énergie des appareils suivis, par heure
      const split = (id, each) => {
        let eHp = 0, eHc = 0;
        for (const s of stats[id] || []) {
          let v = s.change;
          // Variations négatives (remise à zéro d'une prise) ou absurdes (> 15 kWh en 1 h) ignorées
          if (typeof v !== "number" || v <= 0 || v > 15) continue;
          const t = new Date(s.start).getTime();
          if (each) v = each(t, v);
          if (this._isHc(partsIn(new Date(t), tz).hour)) eHc += v; else eHp += v;
        }
        return { eHp, eHc, cHp: eHp * hp, cHc: eHc * hc };
      };
      const rows = devices.map((d) => ({
        name: d.name,
        ...split(d.id, (t, v) => { known.set(t, (known.get(t) || 0) + v); return v; }),
      }));
      let grid = null;
      if (this._config.grid) {
        grid = split(this._config.grid);
        // Ce que le réseau a fourni et qu'aucun appareil suivi n'explique, heure par heure
        rows.push({
          name: "Reste de la maison (non suivi)", rest: true,
          ...split(this._config.grid, (t, v) => Math.max(0, v - (known.get(t) || 0))),
        });
      }
      const sum = (r) => { r.e = r.eHp + r.eHc; r.c = r.cHp + r.cHc; };
      rows.forEach(sum);
      if (grid) sum(grid);
      rows.sort((a, b) => b.c - a.c);
      this._data = { rows, grid, hp, hc, start, end };
    } catch (e) {
      this._error = e.message || String(e);
    }
    this._loading = false;
    this._render();
  }

  _render() {
    if (!this.shadowRoot) return;
    const c = this._config || {};
    const d = this._data;
    const prices = d && Number.isFinite(d.hp) && Number.isFinite(d.hc)
      ? `HP ${d.hp.toLocaleString("fr-FR", { maximumFractionDigits: 4 })} €/kWh · HC ${d.hc.toLocaleString("fr-FR", { maximumFractionDigits: 4 })} €/kWh · heures creuses ${c.hc_start} h – ${c.hc_end} h`
      : "Prix HP / HC introuvables : vérifier price_hp et price_hc";
    let body = "";
    if (this._error) body = `<div class="msg err">Erreur : ${this._error}</div>`;
    else if (!d) body = `<div class="msg">Chargement…</div>`;
    else {
      const max = Math.max(...d.rows.map((r) => r.c), 0.0001);
      const tot = d.rows.reduce((a, r) => ({ eHp: a.eHp + r.eHp, eHc: a.eHc + r.eHc, cHp: a.cHp + r.cHp, cHc: a.cHc + r.cHc }),
        { eHp: 0, eHc: 0, cHp: 0, cHc: 0 });
      const all = tot.cHp + tot.cHc;
      const cell = (cost, energy, cls = "") => `<td class="num ${cls}">${euro(cost)}<small>${kwh(energy)}</small></td>`;
      body = `<table>
        <thead><tr><th>Appareil</th><th class="num hp">Heures pleines</th><th class="num hc">Heures creuses</th><th class="num">Total</th></tr></thead>
        <tbody>${d.rows.map((r) => `<tr>
          <td>${r.rest ? `<em>${r.name}</em>` : r.name}<small>${all > 0 ? Math.round((r.c / all) * 100) : 0} % du coût</small><div class="bar"><span class="bhp" style="width:${(r.cHp / max) * 100}%"></span><span class="bhc" style="width:${(r.cHc / max) * 100}%"></span></div></td>
          ${cell(r.cHp, r.eHp, "hp")}${cell(r.cHc, r.eHc, "hc")}${cell(r.c, r.e, "tot")}</tr>`).join("")}
        </tbody>
        <tfoot><tr><td>${d.grid ? "Total (appareils + reste)" : "Total des appareils"}</td>${cell(tot.cHp, tot.eHp, "hp")}${cell(tot.cHc, tot.eHc, "hc")}${cell(tot.cHp + tot.cHc, tot.eHp + tot.eHc, "tot")}</tr>
        ${d.grid ? `<tr class="grid"><td>Soutiré au réseau (facturé)<small>l'écart avec le total est la part fournie par le solaire</small></td>${cell(d.grid.cHp, d.grid.eHp, "hp")}${cell(d.grid.cHc, d.grid.eHc, "hc")}${cell(d.grid.c, d.grid.e, "tot")}</tr>` : ""}</tfoot>
      </table>
      <div class="legend"><span><i class="bhp"></i>Heures pleines</span><span><i class="bhc"></i>Heures creuses</span>
      <span>Part des heures creuses : ${tot.eHp + tot.eHc > 0 ? Math.round((tot.eHc / (tot.eHp + tot.eHc)) * 100) : 0} % de l'énergie</span></div>`;
    }
    this.shadowRoot.innerHTML = `
      <style>
        ha-card{padding:12px 14px}
        h2{margin:0 0 6px;font-size:1.15rem;font-weight:500}
        .periods{display:flex;flex-wrap:wrap;gap:6px;margin:6px 0 4px}
        .periods button{font:inherit;font-size:.85rem;border:1px solid var(--divider-color);background:none;color:var(--primary-text-color);border-radius:14px;padding:3px 10px;cursor:pointer}
        .periods button.on{background:var(--primary-color);border-color:var(--primary-color);color:var(--text-primary-color,#fff)}
        .prices{font-size:.8rem;color:var(--secondary-text-color);margin-bottom:8px}
        table{width:100%;border-collapse:collapse;font-size:.92rem}
        th{font-weight:500;font-size:.8rem;color:var(--secondary-text-color);text-align:left;padding:4px 4px 6px;border-bottom:1px solid var(--divider-color)}
        td{padding:6px 4px;border-bottom:1px solid var(--divider-color);vertical-align:top}
        .num{text-align:right;white-space:nowrap}
        td small{display:block;font-size:.75rem;color:var(--secondary-text-color)}
        th.hp,td.hp{color:#e8590c} th.hc,td.hc{color:#1c7ed6}
        td.tot{font-weight:600}
        tfoot td{font-weight:600;border-bottom:none;border-top:2px solid var(--divider-color)}
        tfoot tr.grid td{border-top:1px solid var(--divider-color)} td small{font-weight:400} em{font-style:italic}
        .bar{display:flex;height:5px;margin-top:4px;border-radius:3px;overflow:hidden;background:var(--divider-color)}
        .bhp{background:#e8590c}.bhc{background:#1c7ed6}
        .legend{display:flex;flex-wrap:wrap;gap:12px;font-size:.78rem;color:var(--secondary-text-color);margin-top:8px}
        .legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
        .msg{padding:16px 0;color:var(--secondary-text-color)} .err{color:var(--error-color)}
      </style>
      <ha-card>
        <h2>${c.title || "Coût par appareil"}</h2>
        <div class="periods">${PERIODES.map(([k, l]) => `<button data-p="${k}" class="${k === this._period ? "on" : ""}">${l}</button>`).join("")}</div>
        <div class="prices">${prices}${this._loading && d ? " · mise à jour…" : ""}</div>
        ${body}
      </ha-card>`;
    this.shadowRoot.querySelectorAll(".periods button").forEach((b) =>
      b.addEventListener("click", () => { this._period = b.dataset.p; this._load(); }));
  }
}

customElements.define("cout-appareils-card", CoutAppareilsCard);
/*
 * Carte « Coût par période » : coût du réseau (HP, HC, total) jour par jour, puis par semaine et
 * par mois, à partir du compteur du réseau.
 *   type: custom:cout-periodes-card
 *   grid: sensor.linky_energie_soutiree_reseau
 *   days: 14            # nombre de jours détaillés
 *   solar: sensor.production_solaire_jour     # facultatif : production solaire (kWh)
 *   export: sensor.injection_du_jour          # facultatif : surplus injecté (kWh), retiré de la production
 *                       # Ajoute la colonne « Économie solaire » : énergie solaire consommée sur
 *                       # place, heure par heure, au prix du réseau à cette heure-là.
 *   (price_hp, price_hc, hc_start, hc_end : comme la carte par appareil)
 */
class CoutPeriodesCard extends HTMLElement {
  setConfig(config) {
    if (!config.grid) throw new Error("grid : compteur d'énergie du réseau (kWh) obligatoire");
    this._config = {
      price_hp: "input_number.prix_kwh_heures_pleines",
      price_hc: "input_number.prix_kwh_heures_creuses",
      hc_start: 22, hc_end: 6, days: 14, title: "Coût du réseau par période",
      ...config,
    };
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }
  set hass(hass) { const first = !this._hass; this._hass = hass; if (first) this._load(); }
  getCardSize() { return 10; }
  getGridOptions() { return { columns: 12, min_columns: 6 }; }
  connectedCallback() { this._timer = setInterval(() => this._load(), 10 * 60 * 1000); }
  disconnectedCallback() { clearInterval(this._timer); }

  async _load() {
    if (!this._hass || this._loading) return;
    this._loading = true; this._error = null;
    try {
      const c = this._config, tz = this._hass.config.time_zone;
      const t = partsIn(new Date(), tz);
      const y = t.month === 1 ? t.year - 1 : t.year, m = t.month === 1 ? 12 : t.month - 1;
      const stats = await this._hass.callWS({
        type: "recorder/statistics_during_period",
        start_time: midnight(y, m, 1, tz).toISOString(),
        statistic_ids: [c.grid, c.solar, c.export].filter(Boolean),
        period: "hour", types: ["change"], units: { energy: "kWh" },
      });
      const hp = parseFloat(this._hass.states[c.price_hp]?.state), hc = parseFloat(this._hass.states[c.price_hc]?.state);
      const isHc = (h) => (c.hc_start > c.hc_end ? h >= c.hc_start || h < c.hc_end : h >= c.hc_start && h < c.hc_end);
      const days = new Map(); // "aaaa-mm-jj" -> { eHp, eHc }
      for (const s of stats[c.grid] || []) {
        const v = s.change;
        if (typeof v !== "number" || v <= 0 || v > 15) continue;
        const p = partsIn(new Date(s.start), tz);
        const k = `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`;
        const d = days.get(k) || { eHp: 0, eHc: 0, sE: 0, sC: 0 };
        if (isHc(p.hour)) d.eHc += v; else d.eHp += v;
        days.set(k, d);
      }
      if (c.solar) {
        // Solaire consommé sur place = production − injection, heure par heure
        const exp = new Map((stats[c.export] || []).map((s) => [new Date(s.start).getTime(), Math.max(0, s.change || 0)]));
        for (const s of stats[c.solar] || []) {
          if (typeof s.change !== "number" || s.change <= 0 || s.change > 15) continue;
          const t = new Date(s.start).getTime(), v = Math.max(0, s.change - (exp.get(t) || 0));
          const p = partsIn(new Date(t), tz);
          const k = `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`;
          const d = days.get(k) || { eHp: 0, eHc: 0, sE: 0, sC: 0 };
          d.sE += v; d.sC += v * (isHc(p.hour) ? hc : hp);
          days.set(k, d);
        }
      }
      const key = (date) => { const p = partsIn(date, tz); return `${p.year}-${String(p.month).padStart(2, "0")}-${String(p.day).padStart(2, "0")}`; };
      const noon = new Date(midnight(t.year, t.month, t.day, tz).getTime() + 12 * 3600000);
      const back = (n) => key(new Date(noon.getTime() - n * 86400000));
      const total = (keys) => keys.reduce((a, k) => { const d = days.get(k); if (d) { a.eHp += d.eHp; a.eHc += d.eHc; a.sE += d.sE; a.sC += d.sC; if (d.eHp + d.eHc > 0) a.n++; } return a; }, { eHp: 0, eHc: 0, sE: 0, sC: 0, n: 0 });
      const fmt = new Intl.DateTimeFormat("fr-FR", { timeZone: tz, weekday: "short", day: "numeric", month: "short" });
      const daily = [];
      for (let i = 0; i < c.days; i++) {
        const k = back(i);
        daily.push({ name: i === 0 ? "Aujourd'hui" : i === 1 ? "Hier" : fmt.format(new Date(noon.getTime() - i * 86400000)), ...total([k]) });
      }
      const all = [...days.keys()];
      const cur = `${t.year}-${String(t.month).padStart(2, "0")}`, prev = `${y}-${String(m).padStart(2, "0")}`;
      const sums = [
        { name: "7 derniers jours", ...total([0, 1, 2, 3, 4, 5, 6].map(back)) },
        { name: "30 derniers jours", ...total([...Array(30).keys()].map(back)) },
        { name: "Ce mois", ...total(all.filter((k) => k.startsWith(cur))) },
        { name: "Mois dernier", ...total(all.filter((k) => k.startsWith(prev))) },
      ];
      this._data = { daily, sums, hp, hc, solar: !!c.solar };
    } catch (e) { this._error = e.message || String(e); }
    this._loading = false;
    this._render();
  }

  _render() {
    if (!this.shadowRoot) return;
    const c = this._config || {}, d = this._data;
    let body = `<div class="msg">Chargement…</div>`;
    if (this._error) body = `<div class="msg err">Erreur : ${this._error}</div>`;
    else if (d) {
      const cell = (e, p, cls) => `<td class="num ${cls}">${euro(e * p)}<small>${kwh(e)}</small></td>`;
      const row = (r, avg) => `<tr><td>${r.name}${avg && r.n > 1 ? `<small>${euro((r.eHp * d.hp + r.eHc * d.hc) / r.n)} par jour (${r.n} j)</small>` : ""}</td>
        ${cell(r.eHp, d.hp, "hp")}${cell(r.eHc, d.hc, "hc")}<td class="num tot">${euro(r.eHp * d.hp + r.eHc * d.hc)}<small>${kwh(r.eHp + r.eHc)}</small></td>${d.solar ? `<td class="num sol">${euro(r.sC)}<small>${kwh(r.sE)}</small></td>` : ""}</tr>`;
      const head = (l) => `<thead><tr><th>${l}</th><th class="num hp">Heures pleines</th><th class="num hc">Heures creuses</th><th class="num">Total payé</th>${d.solar ? '<th class="num sol">Économie solaire</th>' : ""}</tr></thead>`;
      body = `<table>${head("Période")}<tbody class="sums">${d.sums.map((r) => row(r, true)).join("")}</tbody></table>
        <table>${head("Jour")}<tbody>${d.daily.map((r) => row(r, false)).join("")}</tbody></table>`;
    }
    this.shadowRoot.innerHTML = `
      <style>
        ha-card{padding:12px 14px}
        h2{margin:0 0 6px;font-size:1.15rem;font-weight:500}
        table{width:100%;border-collapse:collapse;font-size:.92rem;margin-bottom:14px}
        th{font-weight:500;font-size:.8rem;color:var(--secondary-text-color);text-align:left;padding:4px 4px 6px;border-bottom:1px solid var(--divider-color)}
        td{padding:6px 4px;border-bottom:1px solid var(--divider-color);vertical-align:top}
        .num{text-align:right;white-space:nowrap}
        td small{display:block;font-size:.75rem;color:var(--secondary-text-color);font-weight:400}
        th.hp,td.hp{color:#e8590c} th.hc,td.hc{color:#1c7ed6}
        td.tot,.sums td{font-weight:600} th.sol,td.sol{color:#2f9e44}
        .msg{padding:16px 0;color:var(--secondary-text-color)} .err{color:var(--error-color)}
      </style>
      <ha-card><h2>${c.title || ""}</h2>${body}</ha-card>`;
  }
}

customElements.define("cout-periodes-card", CoutPeriodesCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "cout-appareils-card",
  name: "Coût par appareil (HP / HC)",
  description: "Coût en euros de chaque appareil du tableau Énergie, séparé en heures pleines et creuses.",
});
window.customCards.push({
  type: "cout-periodes-card",
  name: "Coût du réseau par période (HP / HC)",
  description: "Coût en euros du réseau par jour, semaine et mois, séparé en heures pleines et creuses.",
});
