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
    var full = e.target.closest ? e.target.closest(".js-full") : null;
    var stageFull = e.target.closest ? e.target.closest(".js-stage-full") : null;
    if (btn) {
      e.preventDefault();
      e.stopPropagation();
      openMeta(btn.getAttribute("data-id"));
    } else if (full) {
      e.preventDefault();
      e.stopPropagation();
      openLightbox(full.getAttribute("data-id"), full.getAttribute("data-type"));
    } else if (stageFull) {
      e.preventDefault();
      toggleStageFullscreen();
    } else if (lightbox &&
               (e.target === lightbox || e.target.classList.contains("lightbox-close") ||
                e.target.tagName === "IMG")) {
      closeLightbox();
    } else if (modal && !modal.classList.contains("hidden") &&
               (e.target === modal || e.target.id === "meta-close")) {
      closeMeta();
    }
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      if (lightbox) closeLightbox();
      else closeMeta();
    }
  });

  // --- fullscreen: lightbox on gallery cards, native fullscreen in viewer ---
  var lightbox = null;
  function closeLightbox() {
    if (!lightbox) return;
    var lb = lightbox;
    lightbox = null;
    if (document.fullscreenElement && document.exitFullscreen) {
      try { var p = document.exitFullscreen(); if (p && p.catch) p.catch(function () {}); } catch (err) {}
    }
    lb.remove();
  }
  function openLightbox(id, type) {
    closeLightbox();
    lightbox = document.createElement("div");
    lightbox.className = "lightbox loading";
    var close = document.createElement("button");
    close.className = "lightbox-close";
    close.type = "button";
    close.setAttribute("aria-label", "Close");
    close.textContent = "×";
    lightbox.appendChild(close);
    var media;
    if (type === "video") {
      media = document.createElement("video");
      media.controls = true;
      media.autoplay = true;
      media.src = "/file/" + id;
      media.addEventListener("loadeddata", function () {
        if (lightbox) lightbox.classList.remove("loading");
      });
    } else {
      media = document.createElement("img");
      media.alt = "";
      media.src = "/file/" + id;
      var done = function () { if (lightbox) lightbox.classList.remove("loading"); };
      media.addEventListener("load", done);
      media.addEventListener("error", done);
    }
    lightbox.appendChild(media);
    document.body.appendChild(lightbox);
    if (lightbox.requestFullscreen) {
      try { var fp = lightbox.requestFullscreen(); if (fp && fp.catch) fp.catch(function () {}); } catch (err) {}
    }
  }
  function toggleStageFullscreen() {
    var stage = document.getElementById("stage");
    if (!stage) return;
    if (document.fullscreenElement) {
      try { var p = document.exitFullscreen(); if (p && p.catch) p.catch(function () {}); } catch (err) {}
      return;
    }
    var el = stage.querySelector("video") || stage;
    if (el.requestFullscreen) {
      try { var fp = el.requestFullscreen(); if (fp && fp.catch) fp.catch(function () {}); } catch (err) {}
    }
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