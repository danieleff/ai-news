// Per-browser read/star state. The site is public and has no accounts.
(function () {
  "use strict";
  const KEY_READ = "ainews.read";
  const KEY_STAR = "ainews.starred";
  const KEY_UNREAD_ONLY = "ainews.unreadOnly";
  const MAX_READ = 5000;

  function load(key) {
    try { return JSON.parse(localStorage.getItem(key) || "[]"); } catch (e) { return []; }
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* storage unavailable */ }
  }

  const read = new Set(load(KEY_READ).map(String));
  const starred = new Set(load(KEY_STAR).map(String));
  let unreadOnly = false;
  try { unreadOnly = localStorage.getItem(KEY_UNREAD_ONLY) === "1"; } catch (e) {}

  function persist() {
    save(KEY_READ, Array.from(read).slice(-MAX_READ));
    save(KEY_STAR, Array.from(starred));
  }

  function paint(card) {
    const id = card.dataset.id;
    const isRead = read.has(id);
    card.classList.toggle("read", isRead);
    card.classList.toggle("hidden-read", unreadOnly && isRead && !card.dataset.keep);
    const star = card.querySelector(".star");
    star.classList.toggle("on", starred.has(id));
    star.textContent = starred.has(id) ? "★" : "☆";
    star.setAttribute("aria-pressed", starred.has(id));
    card.querySelector(".read").setAttribute("aria-pressed", isRead);
  }

  const cards = Array.from(document.querySelectorAll(".card[data-id]"));
  cards.forEach(paint);

  document.addEventListener("click", function (ev) {
    const card = ev.target.closest(".card[data-id]");
    if (!card) return;
    const id = card.dataset.id;
    if (ev.target.closest(".star")) {
      starred.has(id) ? starred.delete(id) : starred.add(id);
    } else if (ev.target.closest(".icon.read")) {
      if (read.has(id)) { read.delete(id); } else { read.add(id); card.dataset.keep = "1"; }
    } else if (ev.target.closest("a.story-link")) {
      read.add(id);
      card.dataset.keep = "1"; // don't make the card vanish under the cursor
    } else {
      return;
    }
    persist();
    paint(card);
  });
  // Middle-click opens a link too.
  document.addEventListener("auxclick", function (ev) {
    const link = ev.target.closest("a.story-link");
    const card = ev.target.closest(".card[data-id]");
    if (!link || !card) return;
    read.add(card.dataset.id);
    card.dataset.keep = "1";
    persist();
    paint(card);
  });

  const unreadBox = document.getElementById("unread-only");
  if (unreadBox) {
    unreadBox.checked = unreadOnly;
    unreadBox.addEventListener("change", function () {
      unreadOnly = unreadBox.checked;
      try { localStorage.setItem(KEY_UNREAD_ONLY, unreadOnly ? "1" : "0"); } catch (e) {}
      cards.forEach(function (c) { delete c.dataset.keep; paint(c); });
    });
  }

  const markAll = document.getElementById("mark-all");
  if (markAll) {
    markAll.addEventListener("click", function () {
      cards.forEach(function (c) {
        if (!c.classList.contains("hidden-read")) read.add(c.dataset.id);
      });
      persist();
      cards.forEach(function (c) { delete c.dataset.keep; paint(c); });
    });
  }

  // The starred page is rendered from ids kept in this browser.
  const starredLink = document.getElementById("starred-link");
  if (starredLink) {
    starredLink.addEventListener("click", function (ev) {
      ev.preventDefault();
      const ids = Array.from(starred).join(",");
      window.location.href = starredLink.getAttribute("href") + (ids ? "?ids=" + ids : "");
    });
  }
  const empty = document.getElementById("starred-empty");
  if (empty && cards.length === 0) empty.hidden = false;
})();
