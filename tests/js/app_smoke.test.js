// Smoke test of the Mini App: index.html + app.js load in jsdom (Telegram and fetch stubbed) without any exception, and the
// owner's "who spent the MCP tokens" breakdown opens. A syntax or start-up error in app.js blanks the whole app.
// Run by tests/test_lens_clients_js.py.
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const root = path.resolve(__dirname, "..", "..", "webapp") + path.sep;
const html = fs.readFileSync(root + "index.html", "utf8").replace(/<script[^>]*src=[^>]*><\/script>/g, "");
const errors = [];
const vc = new VirtualConsole();
vc.on("jsdomError", (e) => errors.push("jsdomError: " + (e.detail || e.message || e)));
vc.on("error", (e) => errors.push("console.error: " + e));
const dom = new JSDOM(html, { url: "https://example.test/checkin", runScripts: "outside-only", pretendToBeVisual: true, virtualConsole: vc });
const w = dom.window;
const noop = () => {};
const handler = { get: (t, k) => (k in t ? t[k] : (k === "initData" ? "" : noop)) };
w.Telegram = { WebApp: new Proxy({ initDataUnsafe: { user: { id: 1, language_code: "uk" } }, BackButton: new Proxy({}, handler), HapticFeedback: new Proxy({}, handler), MainButton: new Proxy({}, handler), colorScheme: "light", themeParams: {}, platform: "tdesktop", version: "7.0" }, handler) };
const calls = [];
w.fetch = async (url, opts) => {
  calls.push(String(url));
  const body = String(url).includes("/usage")
    ? { limit: 100, remaining: 40, mcpCalls: { "auto_toast:ab12": { lastHour: 5, total: 9 }, "lens_lookup:ab12": { lastHour: 2, total: 2 }, _since: 1760000000 } }
    : String(url).includes("/checkin/search")
      ? { beers: [{ beerId: 5, name: "Smoky", brewery: "B", badgeHint: { level: { badge: "<Smoke>", level: 2, left: 1 }, special: { badge: "Week 5", daysRemaining: 2 } } },
                  { beerId: 6, name: "Plain", brewery: "B" }] }
      : String(url).includes("/badges/get")
      ? { badges: [{ name: "Far", kind: "style", level: 3, current: 15, nextThreshold: 20, pct: 0, tags: ["A"] },
                   { name: "<Near>", kind: "style", level: 2, current: 14, nextThreshold: 15, pct: 80, near: 1,
                     tags: ["Gose", "Bock", "Lambic", "Rye Beer", "Altbier", "Witbier", "<b>x</b>"] }] }
      : String(url).includes("/year/get")
      ? { year: 2026, complete: false, stats: { checkins: 3, beers: 3, breweries: 2, styles: 2, countries: 1, avgRating: 3.9,
          topStyles: [["<IPA>", 2]], topBreweries: [["B", 2]], topCountries: [["Poland", 3]],
          best: [{ name: "Top", brewery: "B", rating: 4.5, bid: 1 }], months: [0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 2],
          busiestDay: { date: "2026-12-01", count: 2 }, since: "2026-10-02" } }
      : {};
  return { ok: true, status: 200, json: async () => body };
};
w.matchMedia = w.matchMedia || (() => ({ matches: false, addListener: noop, addEventListener: noop }));
w.scrollTo = noop; // not implemented in jsdom
try {
  w.eval(fs.readFileSync(root + "app.js", "utf8"));
} catch (e) {
  errors.push("EVAL: " + e.stack.split("\n").slice(0, 3).join(" | "));
}
setTimeout(async () => {
  const wrap = w.document.getElementById("usage-wrap");
  if (wrap) {
    wrap.classList.remove("hidden");
    wrap.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 300));
  }
  const box = w.document.getElementById("usage-breakdown");
  const input = w.document.getElementById("search-input");
  if (input) {
    input.value = "smo";
    input.dispatchEvent(new w.Event("input", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 900));
  }
  const rows = Array.from(w.document.querySelectorAll("#results .result-row"));
  console.log("hint rows:", rows.length, "labels:", rows.map((r) => r.querySelectorAll(".badge-hint").length).join(","),
    "escaped:", rows.length > 0 && !rows[0].innerHTML.includes("<smoke>"));
  const badgesButton = w.document.getElementById("badges-bar-btn");
  badgesButton.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  const nearPill = w.document.querySelector('#badges-sort-pills [data-sort="near"]');
  nearPill.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  const badgeRows = Array.from(w.document.querySelectorAll("#badges-list .badge-row"));
  console.log("near rows:", badgeRows.length, "tags:", badgeRows.length ? badgeRows[0].querySelector(".badge-row-tags").textContent : "",
    "escaped:", badgeRows.length > 0 && !badgeRows[0].innerHTML.includes("<b>x</b>"));
  w.document.getElementById("year-open-btn").dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
  await new Promise((r) => setTimeout(r, 300));
  const year = w.document.getElementById("year-content");
  console.log("year tiles:", year.querySelectorAll(".year-number").length, "months:", year.querySelectorAll(".year-month").length,
    "blocks:", year.querySelectorAll(".year-block").length, "escaped:", !year.innerHTML.includes("<ipa>"));
  console.log("errors:", errors.length ? JSON.stringify(errors) : "none");
  console.log("usage calls made:", calls.filter((c) => c.includes("/usage")).length);
  console.log("breakdown visible:", box && !box.classList.contains("hidden"));
  console.log("breakdown text:", box ? box.textContent.replace(/\s+/g, " ").slice(0, 200) : null);
  process.exit(errors.length ? 1 : 0);
}, 1500);
