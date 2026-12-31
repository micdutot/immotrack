"use strict";
const $ = (s, p = document) => p.querySelector(s);
const vue = $("#vue");
const MOIS = ["janvier","février","mars","avril","mai","juin","juillet","août","septembre","octobre","novembre","décembre"];
const EFFETS = {zoom: "Zoom lent et fondu", fondu: "Fondu simple", aucun: "Sans transition"};
const REGLAGES = {par_photo: 5, effet: "zoom", dates: false, carton: true, musique: "", hauteur: 1080};
let etat = {sources: [], annees: [], albums: [], themes: [], tache: null};
let filtres = {};
let selection = new Set();
let diapo = nouveauDiapo();

function nouveauDiapo() { return {id: null, nom: "", photos: [], reglages: {...REGLAGES}, infos: null, demande: ""}; }

/* Crée un élément ; les textes passent toujours par textContent. */
function el(tag, props = {}, ...enfants) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...enfants.flat().filter(x => x != null && x !== false));
  return e;
}
const bouton = (texte, onclick, className = "") => el("button", {type: "button", onclick, className}, texte);
const nombre = n => n.toLocaleString("fr-FR");
const pluriel = (n, un, des = un + "s") => `${nombre(n)} ${n > 1 ? des : un}`;
const image = (id, cote = 400) => `/api/image/${id}?cote=${cote}`;
const nomFichier = p => p.rel.split(/[\\/]/).pop();
function dateLisible(t) { const [a, m, j] = t.slice(0, 10).split("-"); return `${+j === 1 ? "1er" : +j} ${MOIS[m - 1]} ${a}`; }
const poids = o => o < 1e6 ? Math.ceil(o / 1e3) + " Ko" : (o / 1e6).toLocaleString("fr-FR", {maximumFractionDigits: 1}) + " Mo";

async function api(route, corps) {
  let r;
  try {
    r = await fetch("/api/" + route, corps && {method: "POST", body: JSON.stringify(corps),
      headers: {"Content-Type": "application/json", "X-Phototheque": "1"}});
  } catch { throw new Error("L'application ne répond plus. Relancez-la, puis rechargez cette page."); }
  const d = await r.json();
  if (!r.ok) throw new Error(d.erreur);
  return d;
}
const params = o => new URLSearchParams(Object.entries(o).filter(([, v]) => v)).toString();

const zoneMessage = $("#message");
let minuterieMessage;
function dire(texte) {
  const m = zoneMessage;
  // Un dialogue modal masque le reste de la page : le message s'affiche dedans.
  ($("#dialogue").open ? $("#dialogue") : document.body).append(m);
  m.textContent = texte; m.hidden = false;
  clearTimeout(minuterieMessage);
  minuterieMessage = setTimeout(() => m.hidden = true, 6000);
}
addEventListener("unhandledrejection", e => { dire(e.reason?.message || String(e.reason)); e.preventDefault(); });

/* ---------- Tâches en arrière-plan ---------- */
let suivi = null;
async function rafraichir() { etat = await api("etat"); afficherTache(etat.tache); }
function suivre(t) {
  afficherTache(t);
  clearTimeout(suivi);
  if (t?.etat !== "en cours") return;
  suivi = setTimeout(async () => {
    try {
      const n = await api("tache");
      if (n.etat !== "en cours") { await rafraichir(); if (n.genre !== "export") naviguer(); else if (location.hash === "#diaporamas") pageDiaporamas(); }
      suivre(n);
    } catch (e) { dire(e.message); }
  }, 700);
}
function afficherTache(t) {
  const z = $("#tache");
  z.hidden = !t || t.fermee || (t.etat === "terminée" && t.genre === "doublons");
  if (z.hidden) return;
  const noms = {analyse: "Analyse des photos", doublons: "Recherche des doublons", export: "Création de la vidéo"};
  const fermer = bouton("Fermer", () => { z.hidden = true; etat.tache = null; }, "lien");
  if (t.etat === "en cours") {
    const pr = el("progress", t.total ? {max: t.total, value: t.fait} : {});
    pr.setAttribute("aria-label", noms[t.genre]);
    z.replaceChildren(el("b", {}, noms[t.genre]), pr,
      el("span", {}, t.genre === "export" ? `${Math.floor(100 * t.fait / (t.total || 1))} %` : pluriel(t.fait, "photo")),
      el("span", {className: "ou"}, t.message),
      bouton("Arrêter", () => api("tache/arreter", {}), "lien"));
  } else if (t.etat === "échec") {
    z.replaceChildren(el("span", {className: "alerte"}, t.resultat.erreur), fermer);
  } else if (t.etat === "arrêtée") {
    z.replaceChildren(el("span", {}, noms[t.genre] + " : arrêtée."), fermer);
  } else if (t.genre === "export") {
    const r = t.resultat;
    z.replaceChildren(el("b", {}, "Vidéo prête"), el("span", {}, r.fichier),
      r.ignorees ? el("span", {className: "alerte"}, pluriel(r.ignorees, "photo inaccessible", "photos inaccessibles")) : "",
      bouton("Envoyer à la télé", () => envoyerTele(r.fichier.split(/[\\/]/).pop())),
      bouton("Ouvrir le dossier", () => api("exports/ouvrir", {})), fermer);
  } else {
    const r = t.resultat, m = [r.ajoutees ? pluriel(r.ajoutees, "nouvelle photo", "nouvelles photos") : "Aucune nouvelle photo"];
    if (r.deplacees) m.push(pluriel(r.deplacees, "photo déplacée retrouvée", "photos déplacées retrouvées"));
    if (r.index_lus) m.push(pluriel(r.index_lus, "index relu", "index relus"));
    if (r.index_refuses.length) m.push(messageIndex(r.index_refuses));
    if (r.disparues) m.push(pluriel(r.disparues, "photo disparue", "photos disparues"));
    if (r.illisibles) m.push(pluriel(r.illisibles, "fichier illisible", "fichiers illisibles"));
    if (r.raw) m.push(pluriel(r.raw, "fichier RAW non pris en charge", "fichiers RAW non pris en charge"));
    if (r.dossiers_inaccessibles) m.push(pluriel(r.dossiers_inaccessibles, "dossier inaccessible", "dossiers inaccessibles"));
    if (r.hors_ligne.length) m.push("non branché : " + r.hors_ligne.join(", "));
    z.replaceChildren(el("b", {}, "Analyse terminée"), el("span", {}, m.join(" · ")), fermer);
  }
}

const messageIndex = l => `${pluriel(l.length, "index non écrit", "index non écrits")} (fichier ouvert ou dossier protégé ?) : ${l[0]}`;
const signalerIndex = r => { if (r?.index_refuses?.length) dire(messageIndex(r.index_refuses)); return r; };

/* ---------- Grille de photos ---------- */
let liste = [], total = 0, dernierCoche = null, chargement = 0;

function tuile(p, i) {
  const t = el("div", {className: "photo" + (selection.has(p.id) ? " prise" : "")});
  const coche = el("input", {type: "checkbox", checked: selection.has(p.id), "aria-label": "Sélectionner " + nomFichier(p),
    onclick: e => {
      const plage = e.shiftKey && dernierCoche != null ? [Math.min(i, dernierCoche), Math.max(i, dernierCoche)] : [i, i];
      for (let k = plage[0]; k <= plage[1]; k++) coche.checked ? selection.add(liste[k].id) : selection.delete(liste[k].id);
      dernierCoche = i;
      majSelection();
    }});
  t.dataset.id = p.id;
  t.append(el("button", {type: "button", className: "ouvrir", onclick: () => ouvrirLoupe(i), title: nomFichier(p)},
    el("img", {src: image(p.id), loading: "lazy", alt: `${nomFichier(p)}, ${dateLisible(p.taken)}`,
      onerror: e => e.target.classList.add("absente")})),
    el("label", {className: "coche"}, coche));
  if (p.favorite) t.append(el("span", {className: "coeur", "aria-label": "Favori"}, "♥"));
  return t;
}

function majSelection() {
  for (const t of document.querySelectorAll("#vue .photo[data-id]")) {
    const oui = selection.has(+t.dataset.id);
    t.classList.toggle("prise", oui);
    const c = $(".coche input", t); if (c) c.checked = oui;
  }
  vue.classList.toggle("choix", selection.size > 0);
  const z = $("#selection"); z.hidden = !selection.size;
  if (z.hidden) return;
  const ids = () => [...selection];
  z.replaceChildren(...[el("b", {}, pluriel(selection.size, "photo")),
    bouton("Créer un diaporama", async () => {
      const ph = await api("photos/ids", {ids: ids()});
      ph.sort((a, b) => a.taken < b.taken ? -1 : 1);
      diapo = {...nouveauDiapo(), photos: ph};
      vider(); aller("diaporamas");
    }, "fort"),
    bouton("Thème", () => choisirTheme(ids())),
    bouton("Ajouter à un album", () => choisirAlbum(ids())),
    bouton("♥ Favori", () => marquer(ids(), "favorite", true)),
    filtres.album && bouton("Retirer de l'album", async () => {
      await api("albums/contenu", {id: filtres.album, ids: ids(), retirer: true}); vider(); await rafraichir(); naviguer(); }),
    filtres.masquees ? bouton("Ne plus masquer", () => marquer(ids(), "hidden", false))
      : bouton("Masquer", () => marquer(ids(), "hidden", true)),
    bouton("Annuler", vider, "lien")].filter(Boolean));
}
function vider() { selection.clear(); dernierCoche = null; majSelection(); }
async function marquer(ids, champ, valeur) {
  signalerIndex(await api("photos/marquer", {ids, champ, valeur}));
  vider(); await rafraichir(); naviguer();
}

function pagePhotos() {
  const album = etat.albums.find(a => a.id == filtres.album);
  if (!etat.sources.length) {
    vue.replaceChildren(el("h2", {}, "Où sont vos photos ?"),
      el("p", {}, "Choisissez un dossier ou un disque dur entier. L'application le parcourt sans jamais modifier, déplacer ni supprimer vos fichiers."),
      bouton("Choisir un dossier", ajouterSource, "fort"));
    return;
  }
  const grille = el("div"), compte = el("span", {className: "doux"});
  const changer = (k, v) => { filtres[k] = v; recharger(); };
  const choix = (k, titre, options) => {
    const s = el("select", {"aria-label": titre, onchange: e => changer(k, e.target.value)}, options.map(([v, t]) => el("option", {value: v}, t)));
    s.value = filtres[k] || ""; return s;
  };
  let attente;
  vue.replaceChildren(
    album && el("div", {className: "barre"}, el("h2", {}, album.name),
      bouton("Lancer le diaporama", async () => {
        const ph = []; let r;
        do { r = await api("photos?" + params({album: album.id, debut: ph.length, limite: 500})); ph.push(...r.photos); } while (r.photos.length && ph.length < r.total);
        if (!ph.length) return dire("Cet album est vide.");
        diapo = {...nouveauDiapo(), nom: album.name, photos: ph.reverse()}; aller("diaporamas");
      }, "fort"),
      bouton("Supprimer l'album", async () => {
        if (!await confirmer(`Supprimer l'album « ${album.name} » ?`, "Les photos restent dans la photothèque et sur vos disques.", "Supprimer l'album")) return;
        await api("albums/supprimer", {id: album.id}); await rafraichir(); aller("albums");
      })) || "",
    el("div", {className: "barre"},
      el("input", {type: "search", placeholder: "Chercher : été 2023, Corse, Noël…", "aria-label": "Chercher des photos", value: filtres.q || "",
        oninput: e => { clearTimeout(attente); attente = setTimeout(() => changer("q", e.target.value), 300); }}),
      choix("annee", "Année", [["", "Toutes les années"], ...etat.annees.map(a => [a.annee, `${a.annee} (${nombre(a.n)})`])]),
      etat.themes.length > 0 && choix("theme", "Thème", [["", "Tous les thèmes"], ...etat.themes.map(t => [t.id, `${t.name} (${nombre(t.n)})`])]),
      etat.sources.length > 1 && choix("source", "Disque", [["", "Tous les disques"], ...etat.sources.map(s => [s.id, s.path])]),
      el("label", {}, el("input", {type: "checkbox", checked: !!filtres.favoris, onchange: e => changer("favoris", e.target.checked ? 1 : "")}), "Favoris"),
      el("label", {}, el("input", {type: "checkbox", checked: !!filtres.masquees, onchange: e => changer("masquees", e.target.checked ? 1 : "")}), "Masquées"),
      compte, bouton("Tout sélectionner", async () => {
        const ids = await api("photos?" + params({...filtres, ids_seuls: 1}));
        ids.forEach(i => selection.add(i)); majSelection();
        if (!ids.length) dire("Aucune photo à sélectionner.");
      }, "lien")), grille, el("div", {id: "suite"}));

  let mois = null, conteneur = null, occupe = false, tour;
  async function suite() {
    if (occupe || (liste.length && liste.length >= total)) return;
    occupe = true;
    const moi = tour;
    try {
      const r = await api("photos?" + params({...filtres, debut: liste.length, limite: 200}));
      if (moi !== chargement) return;
      total = r.total;
      compte.textContent = pluriel(total, "photo");
      if (!total) grille.replaceChildren(el("p", {}, r.inconnus.length
        ? `Aucun nom de dossier, de fichier, de thème ou d'album ne contient « ${r.inconnus.join(" », « ")} ».` : "Aucune photo ne correspond à ces critères."));
      for (const p of r.photos) {
        const m = p.taken.slice(0, 7);
        if (m !== mois) {
          mois = m; conteneur = el("div", {className: "grille"});
          const t = `${MOIS[m.slice(5) - 1]} ${m.slice(0, 4)}`;
          grille.append(el("h3", {}, t[0].toUpperCase() + t.slice(1)), conteneur);
        }
        conteneur.append(tuile(p, liste.push(p) - 1));
      }
      if (!r.photos.length) total = liste.length;
    } finally { if (moi === chargement) occupe = false; }
    const f = $("#suite");
    if (f && moi === chargement && liste.length < total && f.getBoundingClientRect().top < innerHeight + 800) suite();
  }
  function recharger() {
    tour = ++chargement; liste = []; total = 0; mois = null; occupe = false;
    selection.clear(); dernierCoche = null; majSelection(); grille.replaceChildren(); return suite();
  }
  pagePhotos.suite = suite;
  const pret = recharger();
  new IntersectionObserver((e, o) => { if (!$("#suite")) o.disconnect(); else if (e[0].isIntersecting && liste.length) suite(); }, {rootMargin: "800px"}).observe($("#suite"));
  return pret;
}

/* ---------- Loupe ---------- */
let place = 0, avantLoupe = null;
function ouvrirLoupe(i) { avantLoupe = document.activeElement; $("#loupe").hidden = false; document.body.style.overflow = "hidden"; montrerPhoto(i); $("#loupe .fermer").focus(); }
function fermerLoupe() { $("#loupe").hidden = true; document.body.style.overflow = ""; avantLoupe?.isConnected && avantLoupe.focus(); }
function montrerPhoto(i) {
  if (i < 0 || i >= liste.length) return;
  place = i;
  if (i > liste.length - 10 && liste.length < total) pagePhotos.suite?.();
  const p = liste[i], cadre = el("div", {className: "image"});
  const sources = {exif: "", nom: " (d'après le nom du fichier)", dossier: " (d'après le nom du dossier)", fichier: " (date du fichier)"};
  cadre.append(el("img", {src: image(p.id, 2048), alt: nomFichier(p), onerror: e => e.target.replaceWith(el("p", {}, "Photo inaccessible. Le disque est-il branché ?"))}),
    i > 0 ? el("button", {type: "button", className: "fleche", "aria-label": "Photo précédente", onclick: () => montrerPhoto(place - 1)}, "‹") : "",
    i < liste.length - 1 ? el("button", {type: "button", className: "fleche droite", "aria-label": "Photo suivante", onclick: () => montrerPhoto(place + 1)}, "›") : "");
  const favori = bouton(p.favorite ? "♥ Favori" : "♡ Favori", async () => {
    signalerIndex(await api("photos/marquer", {ids: [p.id], champ: "favorite", valeur: !p.favorite}));
    p.favorite = +!p.favorite;
    const t = $(`#vue .photo[data-id="${p.id}"]`); t?.replaceWith(tuile(p, i));
    if (place === i) montrerPhoto(i);
  });
  favori.setAttribute("aria-pressed", !!p.favorite); favori.dataset.role = "favori";
  $("#loupe").replaceChildren(cadre, el("div", {className: "pied"},
    el("div", {className: "info"}, el("b", {}, dateLisible(p.taken) + sources[p.date_source]),
      [p.root + (/[\\/]$/.test(p.root) ? "" : p.root.includes("\\") ? "\\" : "/") + p.rel, `${p.width} × ${p.height}`,
        poids(p.size), p.camera, p.themes && "Thèmes : " + p.themes].filter(Boolean).join(" · ")),
    favori, bouton("Thème", () => choisirTheme([p.id])), bouton("Ajouter à un album", () => choisirAlbum([p.id])),
    bouton("Montrer le fichier", () => api("photos/montrer", {id: p.id})), bouton("Fermer", fermerLoupe, "fermer")));
  if (liste[i + 1]) new Image().src = image(liste[i + 1].id, 2048);
}

/* ---------- Dialogues ---------- */
function dialogue(...contenu) { const d = $("#dialogue"); d.replaceChildren(...contenu); if (!d.open) d.showModal(); return d; }
function confirmer(titre, texte, action) {
  return new Promise(ok => {
    const d = dialogue(el("h2", {}, titre), el("p", {}, texte), el("div", {className: "fin"},
      bouton("Annuler", () => d.close()), bouton(action, () => { ok(true); d.close(); }, "fort")));
    d.addEventListener("close", () => ok(false), {once: true});
  });
}
function choisirFichier(titre, audio, action, valider) {
  const zone = el("div", {className: "liste"}), chemin = el("input", {placeholder: "Vos disques et dossiers, ou collez un chemin ici", "aria-label": "Chemin du dossier", spellcheck: false,
    onkeydown: e => { if (e.key === "Enter") { e.preventDefault(); ouvrir(chemin.value.trim()); } }});
  const ok = audio ? "" : bouton(action, () => finir(zone.dataset.chemin), "fort");
  const finir = async c => { await valider(c); d.close(); };
  async function ouvrir(c) {
    const r = await api("parcourir?" + params({chemin: c, audio: audio ? 1 : ""}));
    zone.dataset.chemin = r.chemin; chemin.value = r.chemin;
    if (ok) ok.disabled = !r.chemin;
    zone.replaceChildren(...[r.parent != null && bouton("↑ Remonter", () => ouvrir(r.parent)),
      ...r.dossiers.map(x => bouton("📁 " + x.nom, () => ouvrir(x.chemin))),
      ...r.fichiers.map(x => bouton("♪ " + x.nom, () => finir(x.chemin)))].filter(Boolean));
    if (!r.dossiers.length && !r.fichiers.length) zone.append(el("p", {className: "doux", style: "padding:10px 14px"}, audio ? "Aucune musique ici." : "Aucun sous-dossier."));
    zone.scrollTop = 0;
  }
  const d = dialogue(el("h2", {}, titre), chemin, zone, el("div", {className: "fin"}, bouton("Annuler", () => d.close()), ok));
  ouvrir("");
}
function choisirAlbum(ids) {
  const nom = el("input", {placeholder: "Nom du nouvel album", "aria-label": "Nom du nouvel album"});
  const fini = async t => { d.close(); vider(); await rafraichir(); dire(t); };
  const creer = async () => { await api("albums/creer", {nom: nom.value, ids}); fini(`Album « ${nom.value.trim()} » créé.`); };
  nom.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); creer(); } });
  const d = dialogue(el("h2", {}, "Ajouter à un album"),
    etat.albums.length ? el("div", {className: "liste", style: "height:auto;max-height:260px"}, etat.albums.map(a => bouton(`${a.name} (${a.n})`, async () => {
      await api("albums/contenu", {id: a.id, ids}); fini(`Ajout à « ${a.name} » terminé.`); }))) : "",
    nom, el("div", {className: "fin"}, bouton("Annuler", () => d.close()), bouton("Créer l'album", creer, "fort")));
  if (!etat.albums.length) nom.focus();
}

function choisirTheme(ids) {
  const nom = el("input", {placeholder: "Nouveau thème : Vacances, Famille…", "aria-label": "Nom du thème", maxLength: 60});
  const faire = async (theme, retirer) => {
    const r = await api("photos/classer", {ids, theme, retirer});
    d.close(); vider(); await rafraichir();
    if ($("#loupe").hidden) await naviguer();
    else { const [n] = await api("photos/ids", {ids}); if (n) { Object.assign(liste[place], n); montrerPhoto(place); } }
    dire(retirer ? `Thème « ${theme} » retiré.` : `${pluriel(ids.length, "photo classée", "photos classées")} dans « ${theme} ».`);
    signalerIndex(r);
  };
  nom.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); faire(nom.value.trim()); } });
  const d = dialogue(el("h2", {}, "Classer par thème"), el("p", {className: "doux"}, pluriel(ids.length, "photo") + ". Une photo peut avoir plusieurs thèmes."),
    etat.themes.length ? el("div", {className: "liste", style: "height:auto;max-height:260px"}, etat.themes.map(t => el("div", {style: "display:flex"},
      bouton(t.name, () => faire(t.name)), el("button", {type: "button", style: "width:auto;flex:none", className: "doux", "aria-label": "Retirer le thème " + t.name, onclick: () => faire(t.name, true)}, "Retirer")))) : "",
    nom, el("div", {className: "fin"}, bouton("Annuler", () => d.close()), bouton("Créer ce thème", () => faire(nom.value.trim()), "fort")));
  if (!etat.themes.length) nom.focus();
}
function envoyerTele(video) {
  const zone = el("div"), ip = el("input", {placeholder: "Adresse IP de la télé, par exemple 192.168.1.25", "aria-label": "Adresse IP de la télé"});
  const attendre = t => zone.replaceChildren(el("p", {role: "status"}, t));
  async function chercher() {
    attendre("Recherche des télés sur votre réseau…");
    let t = [];
    try { t = await api("teles/chercher", {ip: ip.value}); } catch (e) { dire(e.message); }
    zone.replaceChildren(t.length ? el("div", {className: "liste", style: "height:auto"}, t.map(x => bouton(`${x.nom} (${x.ip})`, () => envoyer(x))))
      : el("p", {}, "Aucune télé trouvée. Vérifiez qu'elle est allumée et sur le même réseau que cet ordinateur, ou indiquez son adresse IP (sur la télé : Paramètres, Réseau, État du réseau)."),
      ip, el("div", {className: "fin"}, bouton("Chercher à nouveau", chercher)));
  }
  async function envoyer(x) {
    attendre(`Envoi à « ${x.nom} ». Si la télé demande une autorisation, acceptez-la avec la télécommande.`);
    try { await api("teles/envoyer", {id: x.id, video}); } catch (e) { dire(e.message); return chercher(); }
    const c = (t, action) => bouton(t, () => api("teles/commande", {action}));
    zone.replaceChildren(el("p", {}, `Le diaporama est lancé sur « ${x.nom} ». Laissez l'application ouverte jusqu'à la fin.`),
      el("div", {className: "barre"}, c("Pause", "Pause"), c("Reprendre", "Play"), c("Arrêter", "Stop")));
  }
  ip.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); chercher(); } });
  const d = dialogue(el("h2", {}, "Envoyer à la télé"), el("p", {className: "doux"}, video), zone, el("div", {className: "fin"}, bouton("Fermer", () => d.close())));
  chercher();
}

/* ---------- Disques ---------- */
function ajouterSource() {
  choisirFichier("Choisir un dossier de photos", false, "Ajouter ce dossier", async chemin => {
    const t = await api("sources/ajouter", {chemin}); await rafraichir(); naviguer(); suivre(t);
  });
}
function pageDisques() {
  vue.replaceChildren(el("h2", {}, "Disques et dossiers"),
    el("p", {className: "doux"}, "Vos photos ne sont jamais modifiées. Un disque débranché garde ses favoris, ses thèmes et ses albums. L'option « Index sur le disque » ajoute dans chaque dossier un petit fichier index-photos.csv, lisible dans Excel, avec les thèmes et les favoris : le classement suit le disque, même sur un autre ordinateur."),
    el("div", {className: "barre"}, bouton("Ajouter un dossier", ajouterSource, "fort"),
      etat.sources.length ? bouton("Chercher les nouvelles photos", async () => suivre(await api("analyser", {}))) : ""),
    ...etat.sources.map(s => el("div", {className: "ligne"},
      el("div", {className: "nom"}, s.path, el("small", {className: s.online ? "" : "alerte"},
        pluriel(s.n, "photo") + (s.online ? s.scanned ? `, analysé le ${dateLisible(s.scanned)}` : ", pas encore analysé en entier" : ", disque non branché"))),
      el("label", {}, el("input", {type: "checkbox", checked: !!s.index_disque, onchange: async e => {
        const actif = e.target.checked;
        try {
          const t = await api("sources/index", {id: s.id, actif});
          s.index_disque = +actif;
          t ? suivre(t) : dire("Les index ne seront plus mis à jour. Les fichiers déjà écrits restent sur le disque.");
        } catch (x) { e.target.checked = !actif; dire(x.message); }
      }}), "Index sur le disque"),
      bouton("Changer l'emplacement", () => choisirFichier("Où se trouve ce dossier maintenant ?", false, "Utiliser ce dossier", async chemin => {
        const t = await api("sources/deplacer", {id: s.id, chemin}); await rafraichir(); naviguer(); suivre(t); })),
      bouton("Retirer", async () => {
        if (!await confirmer("Retirer ce dossier ?", "Ses photos quittent la photothèque, avec leurs favoris, leurs thèmes et leur place dans les albums. Les fichiers restent sur le disque.", "Retirer")) return;
        await api("sources/retirer", {id: s.id}); await rafraichir(); naviguer(); }))));
}

/* ---------- Albums ---------- */
function pageAlbums() {
  vue.replaceChildren(el("h2", {}, "Albums"),
    el("p", {className: "doux"}, etat.albums.length ? "" : "Aucun album. Dans Photos, cochez des photos puis choisissez « Ajouter à un album »."),
    el("div", {className: "albums"}, etat.albums.map(a => el("div", {className: "album"},
      el("button", {type: "button", className: "ouvrir", onclick: () => aller("photos", {album: a.id})},
        el("div", {className: "couv"}, a.cover ? el("img", {src: image(a.cover), alt: ""}) : ""),
        el("b", {}, a.name), el("div", {className: "doux"}, pluriel(a.n, "photo")))))));
}

/* ---------- Thèmes ---------- */
let tousDossiers = false;
async function pageThemes() {
  const dossiers = await api("dossiers");
  if (location.hash !== "#themes") return;
  const montres = dossiers.filter(d => tousDossiers || d.sans_theme), visibles = montres.slice(0, 200);
  const classer = async choix => {
    const r = await api("dossiers/classer", {choix});
    await rafraichir(); await pageThemes();
    dire(`${pluriel(r.photos, "photo classée", "photos classées")}.`); signalerIndex(r);
  };
  const champs = new Map();
  const lignes = visibles.map(d => {
    const champ = el("input", {value: d.suggestion && !d.themes.includes(d.suggestion) ? d.suggestion : "", placeholder: "Thème", list: "noms-themes", "aria-label": "Thème de " + (d.dossier || d.root), style: "width:170px", maxLength: 60,
      onkeydown: e => { if (e.key === "Enter") un(); }});
    const un = () => champ.value.trim() ? classer([{source: d.source, dossier: d.dossier, theme: champ.value.trim()}]) : dire("Indiquez un thème.");
    champs.set(d, champ);
    const a = dateLisible(d.debut), b = dateLisible(d.fin);
    return el("div", {className: "ligne"},
      el("img", {className: "vignette", src: image(d.cover), loading: "lazy", alt: "", onerror: e => e.target.style.visibility = "hidden"}),
      el("div", {className: "nom"}, d.dossier || d.root, el("small", {}, `${pluriel(d.n, "photo")}, ${a === b ? a : `du ${a} au ${b}`}`),
        d.themes.map(t => [el("span", {className: "etiquette"}, t), " "]).flat()),
      champ, bouton("Classer", un));
  });
  const proposes = () => visibles.filter(d => champs.get(d).value.trim());
  vue.replaceChildren(el("h2", {}, "Thèmes"),
    el("p", {className: "doux"}, etat.themes.length ? "" : "Classez vos dossiers ci-dessous, ou cochez des photos dans Photos puis choisissez « Thème »."),
    el("div", {className: "albums"}, etat.themes.map(t => el("div", {className: "album"},
      el("button", {type: "button", className: "ouvrir", onclick: () => aller("photos", {theme: t.id})},
        el("div", {className: "couv"}, el("img", {src: image(t.cover), alt: ""})), el("b", {}, t.name), el("div", {className: "doux"}, pluriel(t.n, "photo")))))),
    el("h3", {}, "Classer dossier par dossier"),
    el("p", {className: "doux"}, "Les thèmes déjà remplis sont proposés d'après le nom ou les dates du dossier. Corrigez-les ou videz-les avant de valider."),
    el("datalist", {id: "noms-themes"}, [...new Set([...etat.themes.map(t => t.name), "Vacances", "Famille", "Noël", "Anniversaire", "Mariage", "Randonnée", "Maison", "Animaux"])].map(n => el("option", {value: n}))),
    el("div", {className: "barre"},
      visibles.length ? bouton("Classer tous les dossiers remplis", async () => {
        const p = proposes();
        if (!p.length) return dire("Aucun thème n'est rempli.");
        if (await confirmer(`Classer ${pluriel(p.length, "dossier")} ?`, "Chaque dossier reçoit le thème inscrit en face. Les photos ne sont pas déplacées.", "Classer"))
          classer(p.map(d => ({source: d.source, dossier: d.dossier, theme: champs.get(d).value.trim()})));
      }, "fort") : "",
      el("label", {}, el("input", {type: "checkbox", checked: tousDossiers, onchange: e => { tousDossiers = e.target.checked; pageThemes(); }}), "Montrer aussi les dossiers déjà classés")),
    ...lignes,
    visibles.length ? "" : el("p", {}, dossiers.length ? "Tous les dossiers sont classés." : "Ajoutez d'abord un dossier dans Disques."),
    montres.length > 200 ? el("p", {}, `Les 200 plus récents sont affichés, sur ${nombre(montres.length)}. Les suivants apparaîtront une fois ceux-ci classés.`) : "");
}

/* ---------- Doublons ---------- */
async function pageDoublons() {
  const g = await api("doublons");
  if (!location.hash.startsWith("#doublons")) return;
  const perdu = g.reduce((s, x) => s + x[0].size * (x.length - 1), 0);
  liste = g.slice(0, 200).flat(); total = liste.length;
  let i = 0;
  vue.replaceChildren(el("h2", {}, "Doublons"),
    el("p", {className: "doux"}, "Fichiers strictement identiques, présents à plusieurs endroits. L'application n'en supprime aucun : « Montrer le fichier » ouvre le dossier pour faire le tri vous-même."),
    el("div", {className: "barre"}, bouton("Chercher les doublons", async () => suivre(await api("doublons/chercher", {})), "fort"),
      el("span", {}, g.length ? `${pluriel(g.length, "photo en double", "photos en double")}, ${poids(perdu)} récupérables` : "Aucun doublon connu pour l'instant.")),
    ...g.slice(0, 200).map(x => el("div", {className: "ligne"},
      el("div", {style: "width:110px"}, tuile(x[0], (i += x.length) - x.length)),
      el("div", {className: "nom"}, x.map(p => el("div", {}, p.root + " › " + p.rel, " ", bouton("Montrer le fichier", () => api("photos/montrer", {id: p.id}), "lien")))))),
    g.length > 200 ? el("p", {}, `Les 200 plus gros sont affichés, sur ${nombre(g.length)}.`) : "");
}

/* ---------- Diaporamas ---------- */
async function pageDiaporamas() {
  const [sauves, videos] = await Promise.all([api("diaporamas"), api("videos")]);
  if (!location.hash.startsWith("#diaporamas")) return;
  const champ = el("input", {value: diapo.demande, placeholder: "Été 2023 en Corse, 3 minutes", "aria-label": "Décrivez le diaporama voulu"});
  async function composer(texte) {
    const r = await api("composer?" + params({q: texte}));
    diapo = {...nouveauDiapo(), demande: texte, nom: texte.split(",")[0].trim(), photos: r.photos, infos: r,
      reglages: {...diapo.reglages, par_photo: r.par_photo}};
    pageDiaporamas();
  }
  const y = etat.annees[0]?.annee || new Date().getFullYear();
  const exemples = [`Année ${y}, 5 minutes`, "Noël, toutes les années", `Été ${y}, 3 minutes`, "30 photos au hasard"];
  vue.replaceChildren(el("h2", {}, "Quel diaporama voulez-vous ?"),
    el("form", {className: "demande", onsubmit: e => { e.preventDefault(); composer(champ.value); }}, champ, el("button", {className: "fort"}, "Composer")),
    el("div", {className: "exemples"}, exemples.map(x => bouton(x, () => composer(x), "lien"))),
    editeur(),
    ...(sauves.length ? [el("h3", {}, "Diaporamas enregistrés"), ...sauves.map(s => el("div", {className: "ligne"},
      el("div", {className: "nom"}, s.name, el("small", {}, pluriel(s.photo_ids.length, "photo"))),
      bouton("Ouvrir", async () => {
        diapo = {...nouveauDiapo(), id: s.id, nom: s.name, reglages: {...REGLAGES, ...s.settings}, photos: await api("photos/ids", {ids: s.photo_ids})};
        await pageDiaporamas(); scrollTo(0, 0); }),
      bouton("Supprimer", async () => {
        if (!await confirmer(`Supprimer « ${s.name} » ?`, "Les photos et les vidéos déjà créées sont conservées.", "Supprimer")) return;
        await api("diaporamas/supprimer", {id: s.id}); if (diapo.id === s.id) diapo.id = null; pageDiaporamas(); })))] : []),
    ...(videos.length ? [el("h3", {}, "Vidéos créées"), ...videos.map(v => el("div", {className: "ligne"},
      el("div", {className: "nom"}, v.nom, el("small", {}, poids(v.taille))),
      bouton("Envoyer à la télé", () => envoyerTele(v.nom)),
      bouton("Montrer le fichier", () => api("videos/montrer", {nom: v.nom}))))] : []));
}

function editeur() {
  const z = el("section"), g = diapo.reglages, inf = diapo.infos;
  if (inf) {
    z.append(el("div", {className: "compris"}, "Compris : ", ...(inf.compris.length ? inf.compris : ["toutes les photos"]).map(c => el("span", {}, c))));
    if (inf.inconnus.length) z.append(el("p", {className: "alerte"}, `Aucun dossier, fichier, thème ou album ne contient « ${inf.inconnus.join(" », « ")} ». La recherche porte sur les noms et les dates, pas sur ce que montrent les photos.`));
  }
  if (!diapo.photos.length) { if (inf) z.append(el("p", {}, inf.compris.includes("favoris")
    ? "Aucun favori ne correspond. Marquez d'abord des photos avec ♥, ou retirez « favoris » ou « meilleures » de la demande."
    : "Aucune photo ne correspond. Essayez une autre période ou un autre nom de dossier.")); return z; }
  const duree = el("span", {className: "doux"});
  const majDuree = () => {
    const s = Math.round((diapo.photos.length + (g.carton && diapo.nom ? 1 : 0)) * g.par_photo);
    duree.textContent = `${pluriel(diapo.photos.length, "photo")}${inf && inf.trouvees > diapo.photos.length ? ` sur ${nombre(inf.trouvees)} trouvées` : ""}, ${Math.floor(s / 60)} min ${String(s % 60).padStart(2, "0")} s`;
  };
  const ch = (t, c) => el("label", {className: "champ"}, el("span", {}, t), c);
  const liste_ = (k, o, conv = x => x) => { const s = el("select", {onchange: e => g[k] = conv(e.target.value)}, Object.entries(o).map(([v, t]) => el("option", {value: v}, t))); s.value = g[k]; return s; };
  const coche = (k, t) => el("label", {}, el("input", {type: "checkbox", checked: g[k], onchange: e => { g[k] = e.target.checked; majDuree(); }}), t);
  const musique = el("span");
  const majMusique = () => musique.replaceChildren(
    bouton(g.musique ? "♪ " + g.musique.split(/[\\/]/).pop() : "Choisir un fichier", () => choisirFichier("Choisir une musique", true, "", async c => { g.musique = c; majMusique(); })),
    g.musique ? bouton("Retirer", () => { g.musique = ""; majMusique(); }, "lien") : "");
  majMusique();
  const ids = () => diapo.photos.map(p => p.id);
  z.append(el("div", {className: "barre"},
      bouton("▶ Lire", lire, "fort"),
      bouton("Créer une vidéo MP4", async () => suivre(await api("diaporamas/exporter", {ids: ids(), nom: diapo.nom, reglages: g}))),
      bouton("Enregistrer", async () => { diapo.id = (await api("diaporamas/enregistrer", {id: diapo.id, nom: diapo.nom, ids: ids(), reglages: g})).id; await pageDiaporamas(); dire("Diaporama enregistré."); }),
      duree),
    el("div", {className: "reglages"},
      ch("Titre", el("input", {value: diapo.nom, oninput: e => { diapo.nom = e.target.value; majDuree(); }})),
      ch("Secondes par photo", el("input", {type: "number", min: 1.5, max: 60, step: .5, value: g.par_photo, style: "width:110px",
        onchange: e => { g.par_photo = Math.min(60, Math.max(1.5, +e.target.value || 5)); e.target.value = g.par_photo; majDuree(); }})),
      ch("Transition", liste_("effet", EFFETS)), el("div", {className: "champ"}, el("span", {}, "Musique"), musique),
      ch("Qualité de la vidéo", liste_("hauteur", {1080: "Full HD (1080p)", 720: "HD (720p), plus rapide"}, Number)),
      coche("carton", "Titre au début"), coche("dates", "Afficher les dates")),
    el("div", {className: "barre"}, el("span", {className: "doux"}, "Glissez les photos pour changer l'ordre."),
      bouton("Par date", () => { diapo.photos.sort((a, b) => a.taken < b.taken ? -1 : 1); dessiner(); }),
      bouton("Mélanger", () => { const p = diapo.photos; for (let i = p.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [p[i], p[j]] = [p[j], p[i]]; } dessiner(); })));
  const bande = el("div", {className: "bande"});
  let pris = null;
  function dessiner() {
    majDuree();
    bande.replaceChildren(...diapo.photos.map((p, i) => {
      const t = el("div", {className: "photo", draggable: true, title: `${nomFichier(p)}, ${dateLisible(p.taken)}`,
        ondragstart: e => { pris = i; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", ""); },
        ondragover: e => { if (pris != null) { e.preventDefault(); t.classList.add("cible"); } },
        ondragleave: () => t.classList.remove("cible"),
        ondragend: () => { pris = null; },
        ondrop: e => { e.preventDefault(); if (pris == null) return; const [x] = diapo.photos.splice(pris, 1); diapo.photos.splice(pris < i ? i - 1 : i, 0, x); pris = null; dessiner(); }},
        el("img", {src: image(p.id), loading: "lazy", alt: nomFichier(p), draggable: false, onerror: e => e.target.classList.add("absente")}),
        el("button", {type: "button", className: "oter", "aria-label": "Retirer " + nomFichier(p), onclick: () => { diapo.photos.splice(i, 1); diapo.photos.length ? dessiner() : pageDiaporamas(); }}, "×"));
      return t;
    }));
  }
  dessiner(); z.append(bande);
  return z;
}

/* ---------- Lecteur plein écran ---------- */
let lecture = null;
function lire() {
  const L = $("#lecteur"), g = {...diapo.reglages}, titre = diapo.nom.trim();
  const pages = [...(g.carton && titre ? [{titre}] : []), ...diapo.photos];
  const cote = Math.min(3840, Math.ceil(Math.max(innerWidth, innerHeight, screen.width) * devicePixelRatio));
  const duree = g.par_photo * 1000, avant = document.activeElement;
  let i = -1, minuterie, debut, reste = duree, pause = false, jeton = 0, repos, echecs = 0;
  const compteur = el("span"), bPause = bouton("Pause", () => basculer());
  const audio = g.musique ? el("audio", {src: "/api/audio?" + params({chemin: g.musique}), loop: true}) : null;
  const nav = (t, nom, f) => { const b = bouton(t, f); b.setAttribute("aria-label", nom); return b; };
  L.className = g.effet === "aucun" ? "sec" : "";
  L.style.setProperty("--duree", duree + 1200 + "ms");
  L.replaceChildren(audio || "", el("div", {className: "commandes"}, nav("‹", "Précédente", () => montrer(i - 1)), bPause, nav("›", "Suivante", () => montrer(i + 1)), compteur, bouton("Quitter", fermer)));
  L.hidden = false; document.body.style.overflow = "hidden";
  L.requestFullscreen?.().catch(() => {});
  audio?.play().catch(() => dire("La musique n'a pas pu être lue."));
  bPause.focus();

  async function charger(p) {
    if (p.titre) return el("div", {className: "diapo"}, el("div", {className: "titre"}, p.titre));
    const im = el("img", {className: "nette", src: image(p.id, cote), alt: nomFichier(p)});
    await im.decode();
    const mouv = el("div", {style: "position:absolute;inset:0", className: g.effet === "zoom" ? "zoome" : ""}, el("img", {className: "flou", src: image(p.id), alt: ""}), im);
    return el("div", {className: "diapo"}, mouv, g.dates ? el("div", {className: "date"}, dateLisible(p.taken)) : "");
  }
  async function montrer(n) {
    if (n >= pages.length) return fermer();
    n = Math.max(0, n);
    const moi = ++jeton, sens = n < i ? -1 : 1;
    clearTimeout(minuterie); i = n;
    compteur.textContent = `${n + 1} / ${pages.length}`;
    let d;
    try { d = await charger(pages[n]); echecs = 0; }
    catch {
      if (moi !== jeton || !lecture) return;
      if (++echecs >= pages.length) { fermer(); return dire("Aucune photo accessible. Le disque est-il branché ?"); }
      return montrer(sens < 0 && n > 0 ? n - 1 : n + 1);
    }
    if (moi !== jeton || !lecture) return;
    const vieilles = L.querySelectorAll(".diapo");
    if (n % 2) $(".zoome", d)?.classList.add("arriere");
    $(".commandes", L).before(d);
    d.offsetWidth; d.classList.add("active");
    setTimeout(() => vieilles.forEach(v => v.remove()), g.effet === "aucun" ? 0 : 1300);
    reste = duree; if (!pause) armer();
    if (pages[n + 1]?.id) new Image().src = image(pages[n + 1].id, cote);
  }
  function armer() { debut = performance.now(); clearTimeout(minuterie); minuterie = setTimeout(() => montrer(i + 1), reste); }
  function basculer() {
    pause = !pause; L.classList.toggle("pause", pause); bPause.textContent = pause ? "Reprendre" : "Pause";
    if (pause) { clearTimeout(minuterie); reste = Math.max(300, reste - (performance.now() - debut)); audio?.pause(); }
    else { armer(); audio?.play().catch(() => {}); }
  }
  function fermer() {
    if (!lecture) return;
    lecture = null; jeton++; clearTimeout(minuterie); clearTimeout(repos); audio?.pause();
    L.hidden = true; L.replaceChildren(); L.onmousemove = null; document.body.style.overflow = "";
    if (document.fullscreenElement) document.exitFullscreen();
    avant?.isConnected && avant.focus();
  }
  const bouger = () => { L.classList.remove("inactif"); clearTimeout(repos); repos = setTimeout(() => L.classList.add("inactif"), 2500); };
  L.onmousemove = bouger;
  lecture = {fermer, basculer, bouger, suivant: () => montrer(i + 1), precedent: () => montrer(i - 1)};
  bouger(); montrer(0);
}
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement) lecture?.fermer(); });
document.addEventListener("keydown", e => {
  if ($("#dialogue").open) return;
  if (lecture) {
    lecture.bouger();
    if (e.key === "ArrowRight") lecture.suivant();
    else if (e.key === "ArrowLeft") lecture.precedent();
    else if (e.key === "Escape") lecture.fermer();
    else if (e.key === " " && e.target.tagName !== "BUTTON") { e.preventDefault(); lecture.basculer(); }
  } else if (!$("#loupe").hidden) {
    if (e.key === "ArrowRight") montrerPhoto(place + 1);
    else if (e.key === "ArrowLeft") montrerPhoto(place - 1);
    else if (e.key === "Escape") fermerLoupe();
    else if (e.key === "f" && !e.ctrlKey && !e.metaKey) $('#loupe [data-role="favori"]').click();
  } else if (e.key === "Escape" && selection.size) vider();
});

/* ---------- Navigation ---------- */
const PAGES = {photos: pagePhotos, themes: pageThemes, albums: pageAlbums, diaporamas: pageDiaporamas, doublons: pageDoublons, disques: pageDisques};
function aller(page, f = {}) { filtres = f; if (location.hash === "#" + page) naviguer(); else { aller.garder = true; location.hash = page; } }
async function naviguer() {
  const page = PAGES[location.hash.slice(1)] ? location.hash.slice(1) : "photos";
  for (const a of document.querySelectorAll("nav a")) a.hash === "#" + page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
  chargement++; selection.clear(); majSelection();
  await PAGES[page]();
}
addEventListener("hashchange", () => { if (!aller.garder) filtres = {}; aller.garder = false; if (!$("#loupe").hidden) fermerLoupe(); naviguer(); });
$("nav a").addEventListener("click", () => { if (location.hash === "#photos" || !location.hash) { filtres = {}; naviguer(); } });
rafraichir().then(() => { suivre(etat.tache); return naviguer(); });
