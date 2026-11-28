#!/usr/bin/env python3
"""IMMOBILE - lien de l'annonce + partage apres publication (site web ET application).

Depuis la racine du projet :   python3 ajouter_partage.py        (ou --annuler)
"""
import json, re, shutil, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = Path.cwd()
PREFIX = ".sauvegarde_avant_partage_"
manifest = {"restore": [], "created": []}
backup = None


def die(msg):
    print("\nERREUR : " + msg); sys.exit(1)


def save(path, text):
    rel = str(path.relative_to(ROOT))
    if path.exists():
        dest = backup / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():
            shutil.copy2(path, dest); manifest["restore"].append(rel)
    else:
        manifest["created"].append(rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def rollback():
    bs = sorted(p for p in ROOT.glob(PREFIX + "*") if p.is_dir())
    if not bs:
        die("aucune sauvegarde.")
    m = json.loads((bs[-1] / "manifest.json").read_text())
    for r in m["restore"]:
        shutil.copy2(bs[-1] / r, ROOT / r); print("  restaure :", r)
    for r in m["created"]:
        (ROOT / r).unlink(missing_ok=True); print("  supprime :", r)
    print("Retour en arriere termine.")


def replace_once(text, old, new, label):
    if new in text:
        return text, True
    if text.count(old) != 1:
        return text, False
    return text.replace(old, new), True


# ----------------------------------------------------------------- site web
SHARE_CARD = """{% if request.args.get('publie') and user and user.id|string == b.user_id|string %}
<section class="share-card">
  <h2>{{ icon('check', 20) }} {{ 'Annonce publiée !' if b.is_active else 'Annonce envoyée !' }}</h2>
  <p class="muted small">Voici le lien de votre annonce.{% if not b.is_active %} Il fonctionnera pour tout le monde dès qu'elle sera approuvée.{% endif %}</p>
  {% set link = url_for('detail', bien_id=b.id, _external=True) %}
  <div class="copy-row"><input type="text" readonly value="{{ link }}" onclick="this.select()" aria-label="Lien de l'annonce"></div>
  <div class="contact">
    <button class="btn btn-primary" type="button" data-copy="{{ link }}">Copier le lien</button>
    <a class="btn btn-wa" target="_blank" rel="noopener" href="https://wa.me/?text={{ ('Regarde cette annonce sur ' ~ app_name ~ ' : ' ~ b.titre ~ ' ' ~ link)|urlencode }}">{{ icon('chat', 18) }} WhatsApp</a>
    <button class="btn btn-ghost" type="button" data-share data-url="{{ link }}" data-title="{{ b.titre }}">{{ icon('share', 18) }} Partager</button>
  </div>
</section>
{% endif %}
"""

OG_BLOCK = """{% block head %}{% if b.is_active %}
{% set _img = thumb((b.photos or [none])[0], 1200) %}
<link rel="canonical" href="{{ url_for('detail', bien_id=b.id, _external=True) }}">
<meta property="og:type" content="website"><meta property="og:site_name" content="{{ app_name }}">
<meta property="og:title" content="{{ b.titre }} — {{ price_text(b) }}">
<meta property="og:description" content="{{ cat_labels.get(b.categorie, '') }} {{ tr_labels.get(b.transaction, '')|lower }} à {{ b.locality }}, {{ b.city }}">
<meta property="og:url" content="{{ url_for('detail', bien_id=b.id, _external=True) }}">
<meta property="og:image" content="{{ _img if _img.startswith('http') else request.host_url.rstrip('/') ~ _img }}">
<meta name="twitter:card" content="summary_large_image">
{% endif %}{% endblock %}
"""

JS_OLD = """      var data = { title: b.getAttribute("data-title") || document.title, url: location.href };
      if (navigator.share) { navigator.share(data).catch(function () {}); return; }
      if (navigator.clipboard) navigator.clipboard.writeText(location.href).then(function () { flash("Lien copié.", "ok"); });
    });
  });
"""
JS_NEW = """      var link = b.getAttribute("data-url") || location.href;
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
"""
CSS_ADD = """
.share-card{background:#e7f3ec;border:1px solid #b9dcc8;border-radius:14px;padding:14px;margin:8px 0 14px}
.share-card h2{margin:0 0 4px;color:var(--g)}
.copy-row input{width:100%;font-size:.9rem}
"""
MY_BTN = """      <button class="btn btn-ghost btn-sm" type="button" data-share data-url="{{ url_for('detail', bien_id=b.id, _external=True) }}" data-title="{{ b.titre }}">{{ icon('share', 16) }} Partager</button>
"""


def main():
    global backup
    if "--annuler" in sys.argv:
        rollback(); return
    wa = ROOT / "webapp"
    if not (wa / "app.py").exists():
        die("lancez ce script depuis la racine du projet (webapp/ introuvable).")
    plan = {}

    def edit(rel, fn):
        p = ROOT / rel
        if not p.exists():
            die(f"{rel} introuvable.")
        t = p.read_text(encoding="utf-8")
        new, err = fn(t)
        if err:
            die(f"{rel} : {err}")
        if new != t:
            plan[p] = new

    def f_app(t):
        if "publie=1" in t:
            return t, None
        old = 'return redirect(url_for("detail", bien_id=bien["id"]))'
        if t.count(old) != 1:
            return t, "ligne de redirection apres publication introuvable"
        return t.replace(old, 'return redirect(url_for("detail", bien_id=bien["id"], publie=1))'), None

    def f_base(t):
        if "{% block head %}" in t:
            return t, None
        if "</head>" not in t:
            return t, "balise </head> introuvable"
        return t.replace("</head>", "{% block head %}{% endblock %}\n</head>", 1), None

    def f_detail(t):
        if "share-card" not in t:
            anchor = '<div class="detail">'
            if t.count(anchor) != 1:
                return t, "point d'insertion introuvable"
            t = t.replace(anchor, SHARE_CARD + anchor, 1)
        if "og:title" not in t:
            anchor = "{% block content %}"
            if t.count(anchor) != 1:
                return t, "bloc content introuvable"
            t = t.replace(anchor, OG_BLOCK + anchor, 1)
        return t, None

    def f_js(t):
        if "data-copy" in t:
            return t, None
        if JS_OLD not in t:
            return t, "bloc de partage introuvable"
        return t.replace(JS_OLD, JS_NEW, 1), None

    def f_css(t):
        return (t if ".share-card" in t else t.rstrip("\n") + "\n" + CSS_ADD), None

    def f_my(t):
        if "data-share" in t:
            return t, None
        anchor = '<div class="owner-bar">\n'
        if t.count(anchor) != 1:
            return t, "barre des boutons introuvable"
        return t.replace(anchor, anchor + MY_BTN, 1), None

    edit("webapp/app.py", f_app)
    edit("webapp/templates/base.html", f_base)
    edit("webapp/templates/detail.html", f_detail)
    edit("webapp/static/app.js", f_js)
    edit("webapp/static/style.css", f_css)
    edit("webapp/templates/my_listings.html", f_my)

    # ---- application mobile (facultatif : n'empeche pas le reste)
    mobile = None
    pv = ROOT / "views" / "publish_view.py"
    comp = ROOT / "components" / "share_dialog.py"
    note = ""
    if pv.exists():
        t = pv.read_text(encoding="utf-8")
        if "show_published_dialog" in t:
            mobile = t
        else:
            m1 = re.search(r"^([ \t]*)db\.create_bien\(payload\)[ \t]*$", t, re.M)
            m2 = re.search(r"^([ \t]*)page\.go\(\"/mes-annonces\" if is_edit else \"/home\"\)[ \t]*$", t, re.M)
            if m1 and m2 and len(re.findall(r"db\.create_bien\(", t)) == 1 and m1.start() < m2.start():
                i = m2.group(1)
                new_go = (f"{i}if is_edit:\n{i}    page.go(\"/mes-annonces\")\n{i}else:\n"
                          f"{i}    try:\n{i}        from components.share_dialog import show_published_dialog\n"
                          f"{i}        _shown = show_published_dialog(page, created, lambda: page.go(\"/home\"))\n"
                          f"{i}    except Exception as _e:\n{i}        print(f\"[SHARE] {{_e}}\")\n{i}        _shown = False\n"
                          f"{i}    if not _shown:\n{i}        page.go(\"/home\")")
                t = t[:m2.start()] + new_go + t[m2.end():]
                t = re.sub(r"^([ \t]*)db\.create_bien\(payload\)[ \t]*$", r"\1created = db.create_bien(payload)", t, count=1, flags=re.M)
                mobile = t
            else:
                note = "views/publish_view.py : lignes attendues introuvables (la fenetre de partage n'a pas ete ajoutee a l'application)."
    else:
        note = "views/publish_view.py introuvable : seule la partie site web a ete ajoutee."

    comp_text = (HERE / "payload" / "share_dialog.py").read_text(encoding="utf-8")
    mobile_ok = mobile is not None and not note
    comp_changes = mobile_ok and (not comp.exists() or comp.read_text(encoding="utf-8") != comp_text)
    pv_changes = mobile_ok and mobile != pv.read_text(encoding="utf-8")
    gi = ROOT / ".gitignore"
    gi_txt = gi.read_text(encoding="utf-8") if gi.exists() else ""
    gi_changes = (PREFIX + "*/") not in gi_txt
    if not (plan or comp_changes or pv_changes):
        if note:
            print("ATTENTION :", note)
        print("Rien a modifier : le partage est deja en place.")
        return
    stamp = time.strftime("%Y%m%d_%H%M%S")
    n = 0
    while (ROOT / f"{PREFIX}{stamp}{'_' + str(n) if n else ''}").exists():
        n += 1
    backup = ROOT / f"{PREFIX}{stamp}{'_' + str(n) if n else ''}"
    backup.mkdir()
    for p, txt in plan.items():
        save(p, txt); print("  modifie :", p.relative_to(ROOT))
    if comp_changes:
        save(comp, comp_text); print("  cree    : components/share_dialog.py")
    if pv_changes:
        save(pv, mobile); print("  modifie : views/publish_view.py")
    if gi_changes:
        save(gi, gi_txt.rstrip("\n") + "\n" + PREFIX + "*/\n")
    (backup / "manifest.json").write_text(json.dumps(manifest))
    print("\nTERMINE. Sauvegarde :", backup.name)
    if note:
        print("ATTENTION :", note)
    if not (ROOT / "services" / "api_config.py").exists():
        print("NOTE : le lien dans l'application utilise l'adresse du serveur (services/api_config.py, etape securisation).")


if __name__ == "__main__":
    main()
