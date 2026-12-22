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