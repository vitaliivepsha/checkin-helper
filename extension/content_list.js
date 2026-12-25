// Copies an Untappd list the viewer has open (untappd.com/user/<name>/lists/<id>) into the bot's "Мій список".
// Untappd has no API for lists, so the beers are read from the page itself - only on a click, only what is shown.
// Clicking again later brings the bot's copy up to date (new beers added, beers removed from the list removed).
(function () {
  "use strict";

  const listId = Number((location.pathname.match(/\/lists\/(\d+)/) || [])[1]);
  if (!listId) return;

  const rows = () => Array.from(document.querySelectorAll(".list-container-area .list-item"));

  function parseRow(row) {
    const link = row.querySelector(".item-info h2 a[href*='/b/']") || row.querySelector("a[href*='/b/']");
    const beerId = Number(((link && link.getAttribute("href")) || "").match(/\/b\/[^/]+\/(\d+)/)?.[1]);
    if (!beerId) return null;
    const text = (selector) => ((row.querySelector(selector) || {}).textContent || "").trim();
    const details = text(".item-info h4").split("•").map((part) => part.trim());
    const label = row.querySelector("img.label");
    const abv = details.map((part) => (part.match(/([\d.]+)%\s*ABV/) || [])[1]).find(Boolean);
    return {
      beerId,
      name: (link.textContent || "").trim(),
      brewery: text(".item-info h3 a"),
      style: details[0] || "",
      abv: abv ? Number(abv) : null,
      labelUrl: label ? label.src : null,
    };
  }

  // "9 Items" in the page's header: a long list may not be fully on the page.
  const declaredTotal = () => Number(((document.body.textContent.match(/(\d[\d,]*)\s+Items?\b/) || [])[1] || "").replace(/,/g, "")) || null;

  function send(body) {
    return new Promise((resolve, reject) => {
      try {
        chrome.runtime.sendMessage({ type: "lensFeedback", path: "/api/lens/list", body }, (response) => {
          if (chrome.runtime.lastError) reject(new Error(chrome.runtime.lastError.message));
          else if (!response || !response.ok) reject(new Error((response && response.error) || "unknown_error"));
          else resolve(response.result);
        });
      } catch (e) {
        reject(e);
      }
    });
  }

  if (!rows().length || document.getElementById("lens-list-import")) return;

  const box = document.createElement("div");
  box.id = "lens-list-import";
  box.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:99999;max-width:320px;text-align:right;" +
    "font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;";
  const note = document.createElement("div");
  note.style.cssText = "display:none;margin-bottom:8px;padding:10px 12px;border-radius:8px;background:#333;color:#fff;" +
    "font-size:13px;line-height:1.4;text-align:left;";
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = `Перенести в Мій список (${rows().length})`;
  button.style.cssText = "padding:10px 14px;border:none;border-radius:8px;background:#7c5cfc;color:#fff;" +
    "font-size:14px;font-weight:600;cursor:pointer;box-shadow:0 2px 8px rgba(0,0,0,0.3);";
  box.append(note, button);
  document.body.appendChild(box);

  const say = (text) => {
    note.textContent = text;
    note.style.display = "block";
  };

  button.addEventListener("click", async () => {
    const items = rows().map(parseRow).filter(Boolean);
    if (!items.length) return say("Не знайшов пив на сторінці.");
    const total = declaredTotal();
    const complete = total !== null && items.length >= total;
    button.disabled = true;
    say("Переношу…");
    try {
      const result = await send({ listId, items, complete });
      let text = `Готово: додано ${result.added}, прибрано ${result.removed}, уже були ${result.kept}.`;
      if (result.full) text += ` Не вмістилось: ${result.full}.`;
      if (!complete) text += ` На сторінці ${items.length}${total ? " з " + total : ""} пив, тому нічого не прибирав. Покажи весь список і натисни ще раз.`;
      say(text);
    } catch (e) {
      console.error("[UntappdLens] list import failed:", e);
      say("Не вдалося перенести: " + e.message);
    }
    button.disabled = false;
  });
})();
