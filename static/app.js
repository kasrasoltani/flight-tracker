"use strict";
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const state = { from: null, to: null, last: null, tab: null };

/* ---------------- formatting ---------------- */
function money(v, cur) {
  if (v == null) return "–";
  try { return new Intl.NumberFormat(undefined, { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(v); }
  catch { return `${Math.round(v).toLocaleString()} ${cur}`; }
}
function when(iso) {
  if (!iso) return "Time not listed";
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }) +
    " · " + iso.slice(11, 16);
}
function dur(min) { return min ? `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m` : ""; }
function dayLabel(d) { return new Date(d + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }); }
function monthLabel(m) { return new Date(m.slice(0, 7) + "-15T12:00:00").toLocaleDateString(undefined, { month: "short", year: "numeric" }); }

/* ---------------- status ---------------- */
async function loadStatus() {
  try {
    const s = await (await fetch("/api/status")).json();
    if (!s.ready) { setTimeout(loadStatus, 1500); return; }
    const parts = [`${s.places.toLocaleString()} places`];
    if (s.demo) parts.push('<span class="off">demo mode: prices are made up</span>');
    else parts.push(s.prices ? "prices on" : '<span class="off">prices off: add your Travelpayouts token</span>');
    parts.push(s.alerts ? "Telegram alerts on" : "Telegram alerts off");
    state.bot = s.bot;
    if (s.bot) $("#bot-line").innerHTML = `Manage your alerts in <a href="https://t.me/${esc(s.bot)}" target="_blank" rel="noopener">@${esc(s.bot)}</a> with /list and /stop.`;
    $("#status").innerHTML = parts.join(", ");
  } catch { $("#status").textContent = "Can't reach the app. Is it running?"; }
}

/* ---------------- autocomplete ---------------- */
function autocomplete(input, list, key) {
  let items = [], active = -1, timer;
  const close = () => { list.classList.remove("open"); active = -1; };
  const pick = (p) => {
    state[key] = p; input.value = `${p.name} (${p.code})`; close();
  };
  const render = () => {
    list.innerHTML = items.map((p, i) =>
      `<li role="option" aria-selected="${i === active}" data-i="${i}"><span class="code">${esc(p.code)}</span>
       <span>${esc(p.name)}</span><span class="where">${esc(p.country)}</span></li>`).join("");
    list.classList.toggle("open", items.length > 0);
  };
  input.addEventListener("input", () => {
    state[key] = null;
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { items = []; render(); return; }
    timer = setTimeout(async () => {
      items = await (await fetch(`/api/places?q=${encodeURIComponent(q)}`)).json();
      active = items.length ? 0 : -1; render();
    }, 160);
  });
  input.addEventListener("keydown", (e) => {
    if (!list.classList.contains("open")) return;
    if (e.key === "ArrowDown") { active = Math.min(active + 1, items.length - 1); render(); e.preventDefault(); }
    if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); render(); e.preventDefault(); }
    if (e.key === "Enter" && active >= 0) { pick(items[active]); e.preventDefault(); }
    if (e.key === "Escape") close();
  });
  list.addEventListener("mousedown", (e) => {
    const li = e.target.closest("li"); if (li) { pick(items[+li.dataset.i]); e.preventDefault(); }
  });
  input.addEventListener("blur", () => setTimeout(() => {
    if (!state[key] && items.length) pick(items[0]);      // typed "izmir" and tabbed away
    close();
  }, 120));
}

/* ---------------- map ---------------- */
const hasMap = typeof window.L !== "undefined";
const map = hasMap ? L.map("map", { worldCopyJump: true, zoomControl: true, attributionControl: true, minZoom: 2, maxZoom: 8 }).setView([38, 35], 4) : null;
if (hasMap) {
  // Our own chart-style basemap: country shapes drawn from bundled Natural Earth data.
  // No tile server, no API key, works offline.
  map.attributionControl.setPrefix(false).addAttribution("Natural Earth");
  fetch(document.querySelector('script[src*="topojson"]').src.replace("topojson-client.min.js", "countries-50m.json"))
    .then((r) => r.json())
    .then((topo) => {
      const land = topojson.feature(topo, topo.objects.countries);
      L.geoJSON(land, { interactive: false, style: { color: "#c9d5d1", weight: 0.8, fillColor: "#eef3f1", fillOpacity: 1 } })
        .addTo(map).bringToBack();
    })
    .catch(() => {});
} else {
  document.getElementById("map").innerHTML = '<p class="muted" style="padding:16px">Map unavailable.</p>';
}
const layer = hasMap ? L.layerGroup().addTo(map) : null;

function arc(a, b, n = 48) {           // gently curved line so overlapping paths stay readable
  const pts = [];
  const dx = b[1] - a[1], dy = b[0] - a[0];
  for (let i = 0; i <= n; i++) {
    const t = i / n, bend = Math.sin(Math.PI * t) * 0.12;
    pts.push([a[0] + dy * t + dx * bend * 0.3, a[1] + dx * t - dy * bend * 0.3]);
  }
  return pts;
}
function drawMap(r) {
  if (!hasMap) return;
  layer.clearLayers();
  const A = [r.from.lat, r.from.lon], B = [r.to.lat, r.to.lon];
  const pin = (ll, code, cls) => L.circleMarker(ll, { radius: cls ? 4 : 6, color: cls ? "#5b6b7e" : "#1b2a4a", weight: 2, fillColor: "#fff", fillOpacity: 1 })
    .bindTooltip(code, { permanent: true, direction: "right", className: `lbl ${cls || ""}` }).addTo(layer);
  const bounds = [A, B];
  r.paths.hubs.forEach((h) => {
    const H = [h.lat, h.lon]; bounds.push(H);
    L.polyline([...arc(A, H), ...arc(H, B)], { color: "#1b2a4a", weight: 1.5, dashArray: "5 6", opacity: .7 }).addTo(layer);
    pin(H, h.code, "hub");
  });
  if (r.paths.direct) L.polyline(arc(A, B), { color: "#b4246e", weight: 3 }).addTo(layer);
  pin(A, r.from.code); pin(B, r.to.code);
  map.fitBounds(bounds, { padding: [40, 40] });
}

/* ---------------- results ---------------- */
function flightRow(o, cur) {
  const stops = o.transfers ? `${o.transfers} stop${o.transfers > 1 ? "s" : ""}` : "Direct";
  return `<li class="flight">
    <div><div class="when">${esc(when(o.departure_at))}</div>
      <div class="meta">${esc(o.airline_name || o.airline || "")} ${esc(o.flight_number || "")} · ${stops}${o.duration_min ? " · " + dur(o.duration_min) : ""} · ${esc(o.origin_airport)}–${esc(o.destination_airport)}</div></div>
    <div class="price">${money(o.price, cur)}${o.link ? `<small><a href="${esc(o.link)}" target="_blank" rel="noopener">Check on Aviasales</a></small>` : ""}</div>
  </li>`;
}
function comboRow(c, cur) {
  const [a, b] = c.legs;
  const gap = c.connection_min != null ? `${dur(c.connection_min)} to change` : "next-day connection";
  const saves = c.saves > 0 ? `<span class="save">Saves ${money(c.saves, cur)} vs one ticket</span>` : "";
  return `<li class="flight">
    <div><div class="when">via ${esc(c.hub.name)} (${esc(c.hub.code)})</div>
      <div class="meta">${gap} ${saves}</div></div>
    <div class="price">${money(c.total, cur)}<small>two tickets</small></div>
    <div class="legs">
      <div>${esc(when(a.departure_at))} · ${esc(a.origin_airport)}→${esc(a.destination_airport)} · ${esc(a.airline_name || a.airline || "")} · ${money(a.price, cur)} ${a.link ? `<a href="${esc(a.link)}" target="_blank" rel="noopener">book</a>` : ""}</div>
      <div>${esc(when(b.departure_at))} · ${esc(b.origin_airport)}→${esc(b.destination_airport)} · ${esc(b.airline_name || b.airline || "")} · ${money(b.price, cur)} ${b.link ? `<a href="${esc(b.link)}" target="_blank" rel="noopener">book</a>` : ""}</div>
    </div>
    <div class="warn">Separate tickets: if the first flight is late, the second airline won't wait or rebook you. Bags may need re-checking.</div>
  </li>`;
}
function calendar(r) {
  const cal = r.calendar || {};
  const month = r.month;
  const first = new Date(month + "-01T12:00:00");
  const days = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
  const prices = Object.values(cal).map((o) => o.price).filter((v) => v != null);
  if (!prices.length) return "";
  const lo = Math.min(...prices), hi = Math.max(...prices);
  const best = r.insights.cheapest_day?.date;
  const today = new Date().toISOString().slice(0, 10);
  let html = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map((d) => `<div class="wd">${d}</div>`).join("");
  html += "<div></div>".repeat((first.getDay() + 6) % 7);
  for (let i = 1; i <= days; i++) {
    const d = `${month}-${String(i).padStart(2, "0")}`;
    const o = cal[d];
    if (!o || d < today) { html += `<button disabled><span class="d">${i}</span><span class="p"></span></button>`; continue; }
    const t = hi === lo ? 0 : (o.price - lo) / (hi - lo);             // 0 = cheapest
    const bg = `color-mix(in srgb, #3f7f9e ${Math.round((1 - t) * 75)}%, #fff)`;
    const fg = t < .3 ? "#fff" : "#1b2a4a";        // white text only on the darker squares
    html += `<button style="background:${bg};color:${fg}" class="${d === best ? "best" : ""}" data-day="${d}" title="Search ${dayLabel(d)}">
      <span class="d">${i}</span><span class="p">${money(o.price, r.currency)}</span></button>`;
  }
  return `<h3>Cheapest day in ${esc(new Date(month + "-15").toLocaleDateString(undefined, { month: "long", year: "numeric" }))}</h3>
    <div class="cal">${html}</div><div class="legend">Cheaper <i></i> Pricier. Tap a day to see its flights.</div>`;
}
function months(r) {
  const entries = Object.entries(r.months || {}).sort().slice(0, 12);
  const vals = entries.map(([, o]) => o.price).filter((v) => v != null);
  if (vals.length < 2) return "";
  const hi = Math.max(...vals), best = r.insights.cheapest_month?.month;
  return `<h3>Cheapest months</h3><div class="months">${entries.map(([m, o]) =>
    `<div class="m ${m === best ? "best" : ""}"><b>${money(o.price, r.currency)}</b>
      <div class="bar-v" style="height:${Math.max(8, (o.price / hi) * 70)}px"></div>${monthLabel(m)}</div>`).join("")}</div>`;
}
function insights(r) {
  const i = r.insights, c = r.currency, out = [];
  if (i.cheapest_day) out.push(`Cheapest day <b>${dayLabel(i.cheapest_day.date)}</b> ${money(i.cheapest_day.price, c)}`);
  if (i.month_average) out.push(`Month average <b>${money(i.month_average, c)}</b>`);
  if (i.cheapest_weekday) out.push(`Cheapest weekday <b>${i.cheapest_weekday}</b>`);
  if (i.cheapest_month) out.push(`Cheapest month <b>${monthLabel(i.cheapest_month.month)}</b> ${money(i.cheapest_month.price, c)}`);
  return out.length ? `<ul class="insights">${out.map((x) => `<li>${x}</li>`).join("")}</ul>` : "";
}
function hubsTable(r) {
  if (!r.paths.hubs.length) return "";
  return `<h3>Ways to get there</h3>
    <table class="hubs"><thead><tr><th>Change in</th><th>Extra distance</th><th>Airlines in</th><th>Airlines out</th></tr></thead><tbody>
    ${r.paths.hubs.map((h) => `<tr><td>${esc(h.code)}</td><td>${esc(h.name)}, ${esc(h.country)} · +${Math.round((h.detour - 1) * 100)}%</td>
      <td>${h.airlines_in}</td><td>${h.airlines_out}</td></tr>`).join("")}</tbody></table>
    <p class="fine">Showing connection cities where real tickets were seen on both legs in the last few days.
    ${(r.paths.unconfirmed_hubs || []).length ? `Also on record but with no recent tickets (may not be flying now): ${r.paths.unconfirmed_hubs.map(esc).join(", ")}.` : ""}</p>`;
}

function render(r) {
  state.last = r;
  const cur = r.currency;
  const tabs = [
    ["direct", "Direct", r.direct],
    ["one", "One ticket, with stops", r.one_ticket],
    ["two", "Two tickets via a hub", r.self_transfer],
  ];
  if (!state.tab || !tabs.find((t) => t[0] === state.tab && t[2].length)) state.tab = (tabs.find((t) => t[2].length) || tabs[0])[0];
  const list = tabs.find((t) => t[0] === state.tab);
  const rows = list[2].length
    ? list[2].map((o) => (state.tab === "two" ? comboRow(o, cur) : flightRow(o, cur))).join("")
    : `<li class="muted" style="padding:14px 0">No ${list[1].toLowerCase()} prices found for ${r.day ? dayLabel(r.day) : "this month"}. Try another day or tab.</li>`;

  const directText = r.paths.direct ? "direct tickets seen recently"
    : r.paths.direct_on_record ? "direct route on record, but no direct tickets seen recently"
    : "no direct flights, needs a connection";
  $("#results").innerHTML = `
    ${r.errors.map((e) => `<p class="notice">${esc(e)}</p>`).join("")}
    ${(r.notes || []).map((n) => `<p class="notice info">${esc(n)}</p>`).join("")}
    <div class="route-head">
      <div class="codes"><span>${esc(r.from.code)}</span><span class="line ${r.paths.direct ? "" : "dashed"}"></span><span>${esc(r.to.code)}</span></div>
      <div class="names"><span>${esc(r.from.name)}, ${esc(r.from.country)}</span><span>${esc(r.to.name)}, ${esc(r.to.country)}</span></div>
      <div class="facts">${r.paths.distance_km.toLocaleString()} km · ${directText} · ${r.day ? dayLabel(r.day) : "whole month"}</div>
      <div class="actions" id="actions">
        <button class="btn solid" id="alert-btn">🔔 Alert me on Telegram</button>
        <a class="btn" href="${esc(r.links.google_flights)}" target="_blank" rel="noopener">Compare on Google Flights</a>
      </div>
    </div>
    ${insights(r)}
    <div class="tabs" role="tablist">${tabs.map(([k, label, arr]) =>
      `<button role="tab" data-tab="${k}" aria-selected="${k === state.tab}">${label}<span class="n">${arr.length}</span></button>`).join("")}</div>
    <ul class="flights">${rows}</ul>
    ${calendar(r)}
    ${months(r)}
    ${hubsTable(r)}
    <p class="fine">Prices come from recent searches by Aviasales users (usually a few days old), so the final price can differ. Always confirm on the booking site.</p>`;
  drawMap(r);
}

/* ---------------- search ---------------- */
async function doSearch(overrideDay) {
  if (!state.from || !state.to) { alert("Pick From and To from the list."); return; }
  const mode = overrideDay ? "day" : document.querySelector("input[name=mode]:checked").value;
  if (overrideDay) { $("#m-day").checked = true; $("#day").value = overrideDay; syncMode(); }
  const p = new URLSearchParams({ from: state.from.code, to: state.to.code, currency: $("#currency").value });
  if (mode === "day") { if (!$("#day").value) { alert("Pick a date."); return; } p.set("date", $("#day").value); }
  else p.set("month", $("#month").value);
  const btn = $(".go"); btn.disabled = true; btn.textContent = "Searching…";
  try {
    const res = await fetch(`/api/search?${p}`);
    const data = await res.json();
    if (!res.ok) { $("#results").innerHTML = `<p class="notice error">${esc(data.error)}</p>`; return; }
    render(data);
    history.replaceState(null, "", `?${p}`);
  } catch {
    $("#results").innerHTML = `<p class="notice error">The search didn't finish. Check the app is running, then try again.</p>`;
  } finally { btn.disabled = false; btn.textContent = "Find flights"; }
}

/* ---------------- telegram alerts ---------------- */
async function createAlert() {
  const r = state.last; if (!r) return;
  const target = prompt(`Optional: alert me when ${r.from.code} → ${r.to.code} goes under this price (${r.currency}).\nLeave empty to be told about every drop of 5% or more.`, "");
  if (target === null) return;
  const box = $("#actions");
  const res = await fetch("/api/alerts", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ origin: r.from.code, dest: r.to.code, when: r.day || r.month, currency: r.currency,
      label: `${r.from.name} → ${r.to.name}`, target: target || null }) });
  const data = await res.json();
  if (!res.ok) { box.insertAdjacentHTML("beforeend", `<p class="notice error">${esc(data.error)}</p>`); return; }
  box.innerHTML = `<a class="btn solid" href="${esc(data.link)}" target="_blank" rel="noopener">Open Telegram and tap Start</a>
    <span class="muted">The alert turns on when you tap Start in @${esc(data.bot)}.</span>`;
}

/* ---------------- wiring ---------------- */
function syncMode() {
  const day = $("#m-day").checked;
  $("#day").hidden = !day; $("#month").hidden = day;
}
document.addEventListener("click", (e) => {
  const t = e.target;
  if (t.closest("[data-tab]")) { state.tab = t.closest("[data-tab]").dataset.tab; render(state.last); }
  if (t.closest("[data-day]")) doSearch(t.closest("[data-day]").dataset.day);
  if (t.id === "alert-btn") createAlert();
});
$("#search").addEventListener("submit", (e) => { e.preventDefault(); doSearch(); });
document.querySelectorAll("input[name=mode]").forEach((r) => r.addEventListener("change", syncMode));
$("#swap").addEventListener("click", () => {
  [state.from, state.to] = [state.to, state.from];
  [$("#from").value, $("#to").value] = [$("#to").value, $("#from").value];
});
autocomplete($("#from"), $("#from-suggest"), "from");
autocomplete($("#to"), $("#to-suggest"), "to");

const now = new Date();
const startMonth = new Date(now.getFullYear(), now.getMonth() + (now.getDate() > 20 ? 1 : 0), 15);
$("#month").value = startMonth.toISOString().slice(0, 7);
$("#month").min = now.toISOString().slice(0, 7);
$("#day").min = now.toISOString().slice(0, 10);
loadStatus();
