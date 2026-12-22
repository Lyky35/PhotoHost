// PhotoHost: scan status badge, metadata modal, fullscreen lightbox
// (zoom + prev/next + slideshow), viewer navigation.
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

  // --- zoom/pan: wheel/double-click to zoom, drag to pan while zoomed ---
  function attachZoom(container, getMedia) {
    var scale = 1, tx = 0, ty = 0, dragging = false, lastX = 0, lastY = 0;
    function apply() {
      var m = getMedia();
      if (!m) return;
      m.style.transform = "translate(" + tx + "px, " + ty + "px) scale(" + scale + ")";
      m.style.cursor = scale > 1 ? (dragging ? "grabbing" : "grab") : "zoom-in";
    }
    function reset() { scale = 1; tx = 0; ty = 0; apply(); }
    function zoomAt(cx, cy, factor) {
      var s2 = Math.min(8, Math.max(1, scale * factor));
      if (s2 === scale) return;
      var k = s2 / scale;
      tx = cx - (cx - tx) * k;
      ty = cy - (cy - ty) * k;
      scale = s2;
      if (scale === 1) { tx = 0; ty = 0; }
      apply();
    }
    container.addEventListener("wheel", function (e) {
      var m = getMedia();
      if (!m || m.tagName !== "IMG") return;
      e.preventDefault();
      var r = container.getBoundingClientRect();
      zoomAt(e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2,
             e.deltaY < 0 ? 1.2 : 1 / 1.2);
    }, { passive: false });
    container.addEventListener("dblclick", function (e) {
      var m = getMedia();
      if (!m || m.tagName !== "IMG" || e.target.closest("button")) return;
      e.preventDefault();
      if (scale > 1) reset();
      else {
        var r = container.getBoundingClientRect();
        zoomAt(e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2, 2.5);
      }
    });
    container.addEventListener("pointerdown", function (e) {
      var m = getMedia();
      if (!m || m.tagName !== "IMG" || scale === 1 || e.button !== 0) return;
      if (e.target.closest("button")) return;
      dragging = true; lastX = e.clientX; lastY = e.clientY;
      apply();
      try { container.setPointerCapture(e.pointerId); } catch (err) {}
    });
    container.addEventListener("pointermove", function (e) {
      if (!dragging) return;
      tx += e.clientX - lastX; ty += e.clientY - lastY;
      lastX = e.clientX; lastY = e.clientY;
      apply();
    });
    container.addEventListener("pointerup", function () { dragging = false; apply(); });
    container.addEventListener("pointercancel", function () { dragging = false; apply(); });
    return {
      reset: reset,
      zoomed: function () { return scale > 1; },
    };
  }

  // --- fullscreen lightbox: zoom, ‹ › navigation, 5s slideshow ---
  var lightbox = null;
  function lbMediaList() {
    return Array.prototype.map.call(
      document.querySelectorAll(".js-full"),
      function (b) {
        return {
          id: b.getAttribute("data-id"),
          type: b.getAttribute("data-type"),
          preview: b.getAttribute("data-preview") === "1",
        };
      });
  }
  function closeLightbox() {
    if (!lightbox) return;
    var lb = lightbox;
    lightbox = null;
    if (lb.timer) clearInterval(lb.timer);
    if (document.fullscreenElement && document.exitFullscreen) {
      try { var p = document.exitFullscreen(); if (p && p.catch) p.catch(function () {}); } catch (err) {}
    }
    lb.el.remove();
  }
  function lbShow(lb) {
    var item = lb.list[lb.idx];
    var box = lb.el.querySelector(".lb-media");
    box.innerHTML = "";
    lb.el.querySelector(".js-lb-play").textContent = lb.timer ? "⏸" : "▶";
    lb.el.querySelector(".lb-count").textContent =
      (lb.idx + 1) + " / " + lb.list.length;
    lb.el.querySelector(".lb-prev").disabled = lb.idx <= 0;
    lb.el.querySelector(".lb-next").disabled = lb.idx >= lb.list.length - 1;
    if (!item) return;
    var m;
    if (item.type === "video") {
      m = document.createElement("video");
      m.controls = true;
      m.autoplay = true;
      m.src = "/file/" + item.id;
      m.addEventListener("loadeddata", function () { lb.el.classList.remove("loading"); });
    } else {
      m = document.createElement("img");
      m.alt = "";
      m.title = "Scroll to zoom · double-click to zoom · drag to pan";
      m.src = (item.preview ? "/preview/" : "/file/") + item.id;
      var done = function () {
        lb.el.classList.remove("loading");
        if (lb.zoom) lb.zoom.reset();
      };
      m.addEventListener("load", done);
      m.addEventListener("error", done);
    }
    box.appendChild(m);
  }
  function lbNav(lb, delta) {
    var n = lb.idx + delta;
    if (n < 0 || n >= lb.list.length) return;
    lb.idx = n;
    if (lb.timer) lbPlay(lb);  // manual nav restarts the 5s countdown
    else lbShow(lb);
  }
  function lbPlay(lb) {
    if (lb.timer) clearInterval(lb.timer);
    lb.timer = setInterval(function () {
      if (!lightbox || lightbox !== lb) { clearInterval(lb.timer); lb.timer = null; return; }
      if (lb.idx >= lb.list.length - 1) { lbStop(lb); return; }
      lb.idx += 1;
      lbShow(lb);
    }, 5000);
    lbShow(lb);
  }
  function lbStop(lb) {
    if (lb.timer) clearInterval(lb.timer);
    lb.timer = null;
    lbShow(lb);
  }
  function lbTogglePlay(lb) {
    if (lb.timer) { lbStop(lb); return; }
    if (lb.idx >= lb.list.length - 1) lb.idx = 0;
    lbPlay(lb);
  }
  function openLightbox(id, type) {
    closeLightbox();
    var list = lbMediaList();
    if (!list.length) return;
    var idx = 0;
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === String(id)) { idx = i; break; }
    }
    var el = document.createElement("div");
    el.className = "lightbox loading";
    el.innerHTML =
      '<button class="lightbox-close" type="button" aria-label="Close">×</button>' +
      '<button class="lb-arrow lb-prev" type="button" aria-label="Previous item">‹</button>' +
      '<button class="lb-arrow lb-next" type="button" aria-label="Next item">›</button>' +
      '<div class="lb-controls">' +
        '<button class="lb-btn js-lb-play" type="button" title="Slideshow — 5 s per image" aria-label="Play slideshow">▶</button>' +
        '<span class="lb-count muted"></span>' +
      '</div>' +
      '<div class="lb-media"></div>';
    document.body.appendChild(el);
    var lb = { el: el, list: list, idx: idx, timer: null, zoom: null };
    lb.zoom = attachZoom(el, function () { return el.querySelector(".lb-media img"); });
    lightbox = lb;
    el.querySelector(".lb-prev").addEventListener("click", function (e) {
      e.stopPropagation(); lbNav(lb, -1);
    });
    el.querySelector(".lb-next").addEventListener("click", function (e) {
      e.stopPropagation(); lbNav(lb, 1);
    });
    el.querySelector(".js-lb-play").addEventListener("click", function (e) {
      e.stopPropagation(); lbTogglePlay(lb);
    });
    lbShow(lb);
    if (el.requestFullscreen) {
      try { var fp = el.requestFullscreen(); if (fp && fp.catch) fp.catch(function () {}); } catch (err) {}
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

  // --- click delegation ---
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
               (e.target === lightbox.el || e.target.classList.contains("lightbox-close"))) {
      closeLightbox();
    } else if (modal && !modal.classList.contains("hidden") &&
               (e.target === modal || e.target.id === "meta-close")) {
      closeMeta();
    }
  });

  // --- keyboard ---
  document.addEventListener("keydown", function (e) {
    if (lightbox) {
      if (e.key === "Escape") {
        if (lightbox.zoom && lightbox.zoom.zoomed()) lightbox.zoom.reset();
        else closeLightbox();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault(); lbNav(lightbox, -1);
      } else if (e.key === "ArrowRight") {
        e.preventDefault(); lbNav(lightbox, 1);
      } else if (e.key === " ") {
        e.preventDefault(); lbTogglePlay(lightbox);
      }
      return;
    }
    if (e.key === "Escape") closeMeta();
  });

  // --- viewer: zoom on the stage + arrow-key navigation ---
  var stage = document.getElementById("stage");
  if (stage) {
    attachZoom(stage, function () { return stage.querySelector("img"); });
  }
  var links = document.querySelectorAll(".viewer-nav a[title]");
  var prev = null, next = null;
  links.forEach(function (a) {
    if (a.title.indexOf("Newer") === 0) prev = a;
    if (a.title.indexOf("Older") === 0) next = a;
  });
  document.addEventListener("keydown", function (e) {
    if (lightbox) return;
    if (e.target && /^(INPUT|TEXTAREA|VIDEO)$/.test(e.target.tagName)) return;
    if (e.key === "ArrowLeft" && prev) location.href = prev.href;
    if (e.key === "ArrowRight" && next) location.href = next.href;
  });
})();
