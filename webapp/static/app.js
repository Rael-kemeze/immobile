(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  var csrf = function () { var i = $("input[name=_csrf]"); return i ? i.value : ""; };

  function flash(msg, kind) {
    var box = $("#flashes"); if (!box) return;
    box.innerHTML = "";
    var d = document.createElement("div");
    d.className = "flash flash-" + (kind || "error"); d.textContent = msg;
    box.appendChild(d); window.scrollTo({ top: 0, behavior: "smooth" });
  }

  // menu compte : fermeture au clic ailleurs
  document.addEventListener("click", function (e) {
    $$("details.menu[open]").forEach(function (m) { if (!m.contains(e.target)) m.removeAttribute("open"); });
  });

  // mot de passe visible
  $$("[data-pw]").forEach(function (b) {
    b.addEventListener("click", function () {
      var i = b.parentNode.querySelector("input"); if (!i) return;
      var show = i.type === "password"; i.type = show ? "text" : "password"; b.textContent = show ? "Masquer" : "Afficher";
    });
  });

  // confirmations
  document.addEventListener("submit", function (e) {
    var f = e.target; var m = f.getAttribute && f.getAttribute("data-confirm");
    if (m && !window.confirm(m)) e.preventDefault();
  }, true);

  // galerie
  $$("[data-gallery]").forEach(function (g) {
    var main = $("#gmain", g);
    $$(".g-th", g).forEach(function (t) {
      t.addEventListener("click", function () {
        main.src = t.getAttribute("data-src");
        $$(".g-th", g).forEach(function (x) { x.classList.remove("on"); }); t.classList.add("on");
      });
    });
  });

  // favoris AJAX
  document.addEventListener("submit", function (e) {
    var f = e.target; if (!f.matches || !f.matches("form[data-fav]") || !window.fetch) return;
    e.preventDefault();
    fetch(f.action, { method: "POST", body: new FormData(f), headers: { "X-Requested-With": "fetch", "X-CSRF-Token": csrf() }, credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw 0; return r.json(); })
      .then(function (j) {
        var b = $("button", f); if (b) b.classList.toggle("on", !!j.favori); if (b) b.classList.toggle("fav-on", !!j.favori);
        var t = $("[data-favtext]", f); if (t) t.textContent = j.favori ? "Dans mes favoris" : "Favori";
      })
      .catch(function () { f.removeAttribute("data-fav"); f.submit(); });
  });

  // partage
  $$("[data-share]").forEach(function (b) {
    b.addEventListener("click", function () {
      var link = b.getAttribute("data-url") || location.href;
      var data = { title: b.getAttribute("data-title") || document.title, url: link };
      if (navigator.share) { navigator.share(data).catch(function () {}); return; }
      if (navigator.clipboard) navigator.clipboard.writeText(link).then(function () { flash("Lien copié.", "ok"); });
    });
  });

  // copier un lien
  $$("[data-copy]").forEach(function (b) {
    b.addEventListener("click", function () {
      var link = b.getAttribute("data-copy");
      function done() { var t = b.textContent; b.textContent = "Lien copié ✓"; setTimeout(function () { b.textContent = t; }, 2000); }
      if (navigator.clipboard && window.isSecureContext) { navigator.clipboard.writeText(link).then(done, function () { window.prompt("Copiez le lien :", link); }); }
      else { window.prompt("Copiez le lien :", link); }
    });
  });

  // pays -> villes
  $$("[data-geo]").forEach(function (g) {
    var cities = {}; try { cities = JSON.parse(g.getAttribute("data-cities") || "{}"); } catch (e) {}
    var other = g.getAttribute("data-other") || "Autre";
    var sel = $("[data-city]", g), country = $("[data-country]", g), oc = $("[data-othercity]", g);
    var wanted = g.getAttribute("data-selected") || "";
    function fill(keep) {
      var list = (cities[country.value] || []).slice();
      if (list.indexOf(other) < 0) list.push(other);
      sel.innerHTML = "";
      list.forEach(function (c) { var o = document.createElement("option"); o.value = c; o.textContent = c; sel.appendChild(o); });
      if (keep && wanted) {
        if (list.indexOf(wanted) >= 0) sel.value = wanted;
        else { sel.value = other; var i = $("input", oc); if (i && !i.value) i.value = wanted; }
      }
      toggle();
    }
    function toggle() { var on = sel.value === other; oc.hidden = !on; var i = $("input", oc); if (i) i.required = on; }
    country.addEventListener("change", function () { wanted = ""; fill(false); });
    sel.addEventListener("change", toggle);
    fill(true);
  });

  // formulaire de publication
  var form = $("form[data-publish]");
  if (form) {
    var max = parseInt(form.getAttribute("data-max"), 10) || 5;
    var existing = parseInt(form.getAttribute("data-existing"), 10) || 0;
    var input = $("#photos"), pick = $("#pick"), prev = $("#preview"), status = $("[data-status]", form), submit = $("[data-submit]", form);
    var files = []; // Blob/File prêts à l'envoi
    function keptCount() { return $$("input[name=keep]", form).filter(function (c) { return c.checked; }).length; }

    function resize(file) {
      return new Promise(function (ok) {
        if (!/^image\//.test(file.type) && !/\.(jpe?g|png|webp|heic|heif)$/i.test(file.name)) return ok(null);
        var url = URL.createObjectURL(file), img = new Image();
        img.onload = function () {
          var m = 1600, w = img.naturalWidth, h = img.naturalHeight, k = Math.min(1, m / Math.max(w, h));
          var c = document.createElement("canvas"); c.width = Math.round(w * k); c.height = Math.round(h * k);
          c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
          URL.revokeObjectURL(url);
          c.toBlob(function (b) { ok(b ? { blob: b, url: URL.createObjectURL(b), name: "photo.jpg" } : null); }, "image/jpeg", 0.85);
        };
        img.onerror = function () { URL.revokeObjectURL(url); ok({ blob: file, url: null, name: file.name || "photo.jpg" }); };
        img.src = url;
      });
    }
    function render() {
      prev.innerHTML = "";
      files.forEach(function (f, i) {
        var d = document.createElement("div"); d.className = "thumb";
        if (f.url) { var im = document.createElement("img"); im.src = f.url; im.alt = ""; d.appendChild(im); }
        var x = document.createElement("button"); x.type = "button"; x.className = "thumb-x"; x.textContent = "×"; x.setAttribute("aria-label", "Retirer");
        x.addEventListener("click", function () { files.splice(i, 1); render(); });
        d.appendChild(x); prev.appendChild(d);
      });
    }
    pick.addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var chosen = Array.prototype.slice.call(input.files || []); input.value = "";
      var room = max - keptCount() - files.length;
      if (chosen.length > room) { flash(max + " photos maximum.", "error"); chosen = chosen.slice(0, Math.max(0, room)); }
      status.textContent = chosen.length ? "Préparation des photos…" : "";
      Promise.all(chosen.map(resize)).then(function (r) {
        r.forEach(function (x) { if (x) files.push(x); });
        status.textContent = ""; render();
      });
    });

    var price = $("[data-price]", form), onsite = $("[data-onsite]", form), rooms = $("[data-rooms]", form);
    function syncPrice() { if (price) { price.disabled = onsite.checked; price.required = !onsite.checked; } }
    if (onsite) { onsite.addEventListener("change", syncPrice); syncPrice(); }
    function syncRooms() { var c = $("input[name=categorie]:checked", form); if (rooms) rooms.hidden = !!(c && c.value === "TERRAIN"); }
    $$("input[name=categorie]", form).forEach(function (r) { r.addEventListener("change", syncRooms); }); syncRooms();

    form.addEventListener("submit", function (e) {
      if (!window.fetch || !window.FormData) return; // repli : envoi classique
      e.preventDefault();
      if (keptCount() + files.length < 1) { flash("Ajoutez au moins une photo.", "error"); return; }
      var fd = new FormData(form);
      fd.delete("photos");
      files.forEach(function (f, i) { fd.append("photos", f.blob, "photo" + (i + 1) + ".jpg"); });
      submit.disabled = true; var label = submit.textContent; submit.textContent = "Envoi en cours…";
      fetch(form.action || location.href, { method: "POST", body: fd, credentials: "same-origin", headers: { "X-Requested-With": "fetch", "X-CSRF-Token": csrf() } })
        .then(function (r) {
          if (r.redirected) { location.href = r.url; return null; }
          return r.text();
        })
        .then(function (html) {
          if (html === null) return;
          var doc = new DOMParser().parseFromString(html, "text/html");
          var f = $("#flashes", doc);
          if (f && f.innerHTML.trim()) { $("#flashes").innerHTML = f.innerHTML; window.scrollTo({ top: 0, behavior: "smooth" }); }
          else flash("Envoi impossible pour le moment. Réessayez.", "error");
          submit.disabled = false; submit.textContent = label;
        })
        .catch(function () { flash("Connexion perdue. Vérifiez votre réseau puis réessayez.", "error"); submit.disabled = false; submit.textContent = label; });
    });
  }
})();
