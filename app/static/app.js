// PhotoHost: poll scan status + keyboard navigation in the viewer.
(function () {
  "use strict";

  // --- scan status badge ---
  var badge = document.getElementById("scan-badge");
  if (badge) {
    var poll = function () {
      fetch("/api/status", { headers: { Accept: "application/json" } })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (d) {
          if (!d) return;
          badge.classList.toggle("hidden", d.state !== "running");
        })
        .catch(function () {});
    };
    poll();
    setInterval(poll, 5000);
  }

  // --- metadata modal ---
  var modal = document.getElementById("meta-modal");
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function closeMeta() { if (modal) modal.classList.add("hidden"); }
  function openMeta(id) {
    fetch("/api/meta/" + id)
      .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error(r.status)); })
      .then(function (d) {
        document.getElementById("meta-title").textContent = d.title || "Metadata";
        document.getElementById("meta-body").innerHTML = d.groups.map(function (g) {
          return "<h4>" + esc(g.group) + "</h4><table>" + g.items.map(function (it) {
            return "<tr><th>" + esc(it[0]) + "</th><td>" + esc(it[1]) + "</td></tr>";
          }).join("") + "</table>";
        }).join("");
        modal.classList.remove("hidden");
      })
      .catch(function () {});
  }
  document.addEventListener("click", function (e) {
    var btn = e.target.closest ? e.target.closest(".js-meta") : null;
    if (btn) {
      e.preventDefault();
      e.stopPropagation();
      openMeta(btn.getAttribute("data-id"));
    } else if (modal && !modal.classList.contains("hidden") &&
               (e.target === modal || e.target.id === "meta-close")) {
      closeMeta();
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") closeMeta();
  });

  // --- viewer: arrow-key navigation ---
  var links = document.querySelectorAll(".viewer-nav a[title]");
  var prev = null, next = null;
  links.forEach(function (a) {
    if (a.title.indexOf("Newer") === 0) prev = a;
    if (a.title.indexOf("Older") === 0) next = a;
  });
  document.addEventListener("keydown", function (e) {
    if (e.target && /^(INPUT|TEXTAREA|VIDEO)$/.test(e.target.tagName)) return;
    if (e.key === "ArrowLeft" && prev) location.href = prev.href;
    if (e.key === "ArrowRight" && next) location.href = next.href;
  });
})();