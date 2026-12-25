// extension/content_list.js in jsdom on a page shaped like an Untappd list: the button, what is read off each row,
// and that an incompletely shown list is reported as such. Run by tests/test_list_import.py.
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const { JSDOM } = require("jsdom");

const row = (id, name, brewery, details) => `
<div class="beer-1-${id} list-item list-none sorting-item">
  <a href="/b/x/${id}"><img class="label" src="https://assets.untappd.com/site/beer_logos/beer-${id}.jpeg"></a>
  <div class="item-info"><div class="item-info-container">
    <h2><a href="/b/some-beer/${id}">${name}</a></h2><h3><a href="/w/brewery/1">${brewery}</a></h3><h4>${details}</h4>
  </div></div>
</div>`;

const page = (total) => `<!doctype html><body><h1>Drink Hala List</h1><p>${total} Items</p>
<a href="/b/sidebar-beer/999">A recommendation outside the list</a>
<div class="list-container-area">${row(11, "Baltic", "Piwoteka", "Porter - Imperial / Double Baltic • 13% ABV • N/A IBU")}
${row(12, "Hazy", "PINTA", "IPA - New England / Hazy • 6.5% ABV • 40 IBU")}</div></body>`;

async function run(total) {
  const dom = new JSDOM(page(total), { url: "https://untappd.com/user/someone/lists/11333309", runScripts: "outside-only" });
  const { window } = dom;
  const sent = [];
  window.chrome = { runtime: { lastError: null, sendMessage(message, callback) {
    sent.push(JSON.parse(JSON.stringify(message)));
    window.setTimeout(() => callback({ ok: true, result: { added: 2, removed: 0, kept: 0, full: 0 } }), 0);
  } } };
  window.eval(fs.readFileSync(path.resolve(__dirname, "..", "..", "extension", "content_list.js"), "utf8"));
  const button = window.document.querySelector("#lens-list-import button");
  assert.strictEqual(button.textContent, "Перенести в Мій список (2)");
  button.click();
  await new Promise((resolve) => window.setTimeout(resolve, 30));
  const note = window.document.querySelector("#lens-list-import div").textContent;
  window.close();
  return { sent, note };
}

(async () => {
  const whole = await run(2);
  assert.strictEqual(whole.sent.length, 1);
  assert.strictEqual(whole.sent[0].path, "/api/lens/list");
  const { listId, items, complete } = whole.sent[0].body;
  assert.strictEqual(listId, 11333309);
  assert.strictEqual(complete, true);
  assert.deepStrictEqual(items[0], { beerId: 11, name: "Baltic", brewery: "Piwoteka", style: "Porter - Imperial / Double Baltic",
    abv: 13, labelUrl: "https://assets.untappd.com/site/beer_logos/beer-11.jpeg" });
  assert.strictEqual(items[1].abv, 6.5);
  assert.ok(whole.note.includes("додано 2"));

  const partial = await run(40);
  assert.strictEqual(partial.sent[0].body.complete, false);
  assert.ok(partial.note.includes("2 з 40"));
  console.log("ok list import");
})().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(1);
});
