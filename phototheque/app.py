"""Photothèque : serveur local et interface web. Lancer avec `python app.py`."""
import json
import mimetypes
import os
import re
import string
import subprocess
import sys
import threading
import traceback
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import tele
import video
from library import Bibliotheque, Erreur

WEB = Path(__file__).parent / "web"
AUDIO = {".mp3", ".m4a", ".aac", ".ogg", ".flac", ".wav"}
PORT = 8765


class Annulee(Exception):
    pass


class Tache:
    """Travail en arrière-plan ; une seule à la fois."""

    def __init__(self, genre):
        self.genre, self.message = genre, ""
        self.fait = self.total = 0
        self.etat, self.resultat, self.stop = "en cours", None, False

    def verifier(self):
        if self.stop:
            raise Annulee

    def vue(self):
        return {k: getattr(self, k) for k in
                ("genre", "message", "fait", "total", "etat", "resultat")}


class Application:
    def __init__(self, donnees, exports):
        self.bib = Bibliotheque(donnees)
        self.exports = Path(exports)
        self.tache = None
        self.teles, self.diffusion = {}, None
        self.verrou_tele = threading.Lock()
        self.verrou = threading.Lock()

    def videos(self):
        try:
            fichiers = [f for f in self.exports.glob("*.mp4") if not f.name.endswith(".partiel.mp4")]
            fichiers.sort(key=lambda f: f.stat().st_mtime, reverse=True)
            return [{"nom": f.name, "taille": f.stat().st_size} for f in fichiers]
        except OSError:
            return []

    def _video(self, nom):
        if nom not in [v["nom"] for v in self.videos()]:
            raise Erreur("Cette vidéo n'existe plus.")
        return self.exports / nom

    def chercher_teles(self, ip):
        trouvees = tele.chercher(ip)
        self.teles.update({t["commande"]: t for t in trouvees})
        return [{"id": t["commande"], "nom": t["nom"], "ip": t["ip"]} for t in trouvees]

    def envoyer_tele(self, id_, nom):
        fichier = self._video(nom)
        if id_ not in self.teles:
            raise Erreur("Télé inconnue. Relancez la recherche.")
        if not self.verrou_tele.acquire(blocking=False):
            raise Erreur("Un envoi vers la télé est déjà en cours.")
        try:
            if self.diffusion:
                self.diffusion.fermer()
                self.diffusion = None
            self.diffusion = tele.Diffusion(self.teles[id_], fichier, fichier.stem)
        finally:
            self.verrou_tele.release()

    def lancer(self, genre, fonction):
        with self.verrou:
            if self.tache and self.tache.etat == "en cours":
                raise Erreur("Une opération est déjà en cours. Attendez la fin ou arrêtez-la.")
            t = self.tache = Tache(genre)

        def travail():
            try:
                t.resultat = fonction(t)
                t.etat = "terminée"
            except Annulee:
                t.etat = "arrêtée"
            except Erreur as e:
                t.resultat, t.etat = {"erreur": str(e)}, "échec"
            except Exception as e:
                traceback.print_exc()
                t.resultat, t.etat = {"erreur": f"{type(e).__name__} : {e}"}, "échec"
        threading.Thread(target=travail, daemon=True).start()
        return t.vue()

    # -- lecture -------------------------------------------------------------
    def get(self, route, q):
        b = self.bib
        entier = lambda k, d=None: int(q[k]) if q.get(k) else d
        if route == "ping":
            return {"app": "phototheque"}
        if route == "etat":
            return {"sources": b.sources(), "annees": b.annees(), "albums": b.albums(), "themes": b.themes(),
                    "tache": self.tache and self.tache.vue()}
        if route == "tache":
            return self.tache and self.tache.vue()
        if route == "photos":
            return b.photos(q.get("q", ""), q.get("annee"), entier("source"), entier("album"),
                            bool(q.get("favoris")), bool(q.get("masquees")),
                            max(0, entier("debut", 0)), min(500, entier("limite", 200)),
                            entier("theme"), bool(q.get("ids_seuls")))
        if route == "dossiers":
            return b.dossiers()
        if route == "doublons":
            return b.doublons()
        if route == "composer":
            return b.composer(q.get("q", ""))
        if route == "diaporamas":
            return b.diaporamas()
        if route == "videos":
            return self.videos()
        if route == "parcourir":
            return parcourir(q.get("chemin", ""), bool(q.get("audio")))
        raise KeyError(route)

    # -- actions -------------------------------------------------------------
    def post(self, route, d):
        b = self.bib
        ids = [int(i) for i in d.get("ids", [])]
        if route == "photos/ids":
            return b.par_ids(ids)
        if route == "photos/marquer":
            return b.marquer(ids, d.get("champ"), d.get("valeur"))
        if route == "photos/classer":
            return b.classer(ids, d.get("theme"), bool(d.get("retirer")))
        if route == "dossiers/classer":
            return b.classer_dossiers(d["choix"])
        if route == "sources/index":
            b.regler_index(int(d["id"]), d.get("actif"))
            if not d.get("actif"):
                return None
            try:
                return self.lancer("analyse", b.analyser)
            except Erreur:
                b.regler_index(int(d["id"]), False)
                raise
        if route == "photos/montrer":
            return montrer(b.chemin(int(d["id"]))[0])
        if route == "sources/ajouter":
            b.ajouter_source(d.get("chemin"))
            return self.lancer("analyse", b.analyser)
        if route == "sources/deplacer":
            b.deplacer_source(int(d["id"]), d.get("chemin"))
            return self.lancer("analyse", b.analyser)
        if route == "sources/retirer":
            return b.retirer_source(int(d["id"]))
        if route == "analyser":
            return self.lancer("analyse", b.analyser)
        if route == "doublons/chercher":
            return self.lancer("doublons", b.chercher_doublons)
        if route == "tache/arreter":
            if self.tache:
                self.tache.stop = True
            return None
        if route == "albums/creer":
            id_ = b.creer_album(d.get("nom"))
            b.album_contenu(id_, ids)
            return {"id": id_}
        if route == "albums/supprimer":
            return b.supprimer_album(int(d["id"]))
        if route == "albums/contenu":
            return b.album_contenu(int(d["id"]), ids, bool(d.get("retirer")))
        if route == "diaporamas/enregistrer":
            return {"id": b.enregistrer_diaporama(d.get("id"), d.get("nom"), ids, d["reglages"])}
        if route == "diaporamas/supprimer":
            return b.supprimer_diaporama(int(d["id"]))
        if route == "diaporamas/exporter":
            photos, titre = b.par_ids(ids), (d.get("nom") or "Diaporama").strip()
            return self.lancer("export", lambda t: video.exporter(
                photos, titre, d["reglages"], self.exports, t))
        if route == "teles/chercher":
            return self.chercher_teles((d.get("ip") or "").strip())
        if route == "teles/envoyer":
            return self.envoyer_tele(d.get("id"), d.get("video"))
        if route == "teles/commande":
            if not self.diffusion:
                raise Erreur("Aucune vidéo n'est envoyée à la télé.")
            return self.diffusion.commander(d.get("action"))
        if route == "videos/montrer":
            return montrer(str(self._video(d.get("nom"))))
        if route == "exports/ouvrir":
            fichier = (self.tache and self.tache.resultat or {}).get("fichier")
            return montrer(fichier or str(self.exports))
        raise KeyError(route)


def montrer(chemin):
    """Ouvre le dossier contenant le fichier dans l'explorateur du système."""
    if not os.path.exists(chemin):
        raise Erreur("Fichier introuvable : le disque est-il branché ?")
    try:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{chemin}"')
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", chemin])
        else:
            subprocess.Popen(["xdg-open", chemin if os.path.isdir(chemin) else os.path.dirname(chemin)])
    except OSError:
        raise Erreur(f"Impossible d'ouvrir l'explorateur. Le fichier est ici : {chemin}") from None


def parcourir(chemin, audio):
    """Contenu d'un dossier pour le sélecteur ; sans chemin, les disques."""
    if not chemin:
        maison = Path.home()
        lieux = [maison] + [maison / n for n in ("Pictures", "Images", "OneDrive", "Desktop",
                                                 "Bureau", "Music", "Musique", "Downloads")]
        if sys.platform == "win32":
            lieux += [Path(f"{x}:\\") for x in string.ascii_uppercase]
        else:
            for base in ("/Volumes", "/mnt", "/media", f"/media/{maison.name}",
                         f"/run/media/{maison.name}"):
                try:
                    lieux += sorted(p for p in Path(base).iterdir() if p.is_dir())
                except OSError:
                    pass
        noms = []
        for p in lieux:
            try:
                if p.is_dir():
                    noms.append({"nom": "Dossier personnel" if p == maison else
                                 p.name or str(p), "chemin": str(p)})
            except OSError:  # lecteur vide
                pass
        return {"chemin": "", "parent": None, "dossiers": noms, "fichiers": []}
    p = Path(chemin)
    try:
        entrees = sorted(p.iterdir(), key=lambda e: e.name.lower())
    except OSError:
        raise Erreur("Impossible d'ouvrir ce dossier.") from None
    dossiers, fichiers = [], []
    for e in entrees:
        if e.name.startswith((".", "$")):
            continue
        try:
            if e.is_dir():
                dossiers.append({"nom": e.name, "chemin": str(e)})
            elif audio and e.suffix.lower() in AUDIO:
                fichiers.append({"nom": e.name, "chemin": str(e)})
        except OSError:
            pass
    return {"chemin": str(p), "parent": "" if p.parent == p else str(p.parent),
            "dossiers": dossiers, "fichiers": fichiers}


def gestionnaire(appli):
    class Requete(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def log_message(self, *a):
            pass

        def _autorisee(self):
            """Seule notre page, sur cette machine, a le droit d'interroger l'application."""
            hote = (self.headers.get("Host") or "").rsplit(":", 1)[0]
            if hote not in ("127.0.0.1", "localhost"):
                return False
            if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site") \
                    and self.path.startswith("/api/"):
                return False
            return self.command != "POST" or self.headers.get("X-Phototheque") == "1"

        def _envoyer(self, code, corps, genre, **entetes):
            self.send_response(code)
            self.send_header("Content-Type", genre)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("X-Content-Type-Options", "nosniff")
            entetes.setdefault("Cache_Control", "no-store")
            for k, v in entetes.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(corps)

        def _json(self, donnees, code=200):
            self._envoyer(code, json.dumps(donnees, ensure_ascii=False).encode(),
                          "application/json; charset=utf-8")

        def _traiter(self, fonction):
            try:
                if not self._autorisee():
                    self.close_connection = True
                    return self._json({"erreur": "Accès refusé."}, 403)
                fonction()
            except Erreur as e:
                self._json({"erreur": str(e)}, 400)
            except (ConnectionError, TimeoutError):
                self.close_connection = True
            except KeyError as e:
                self._json({"erreur": f"Introuvable : {e}"}, 404)
            except Exception as e:
                traceback.print_exc()
                self._json({"erreur": f"{type(e).__name__} : {e}"}, 500)

        def do_GET(self):
            self._traiter(self._get)

        def do_POST(self):
            self._traiter(self._post)

        def _get(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if m := re.fullmatch(r"/api/image/(\d+)", u.path):
                cote = min(max(int(q.get("cote", 400)), 100), 3840)
                return self._envoyer(200, appli.bib.image(int(m[1]), cote), "image/jpeg",
                                     Cache_Control="private, max-age=86400")
            if u.path == "/api/audio":
                return self._audio(q.get("chemin", ""))
            if u.path.startswith("/api/"):
                return self._json(appli.get(u.path[5:], q))
            nom = {"/": "index.html"}.get(u.path, u.path[1:])
            if nom not in ("index.html", "app.js", "style.css"):
                raise KeyError(u.path)
            self._envoyer(200, (WEB / nom).read_bytes(),
                          {"html": "text/html", "js": "text/javascript", "css": "text/css"}
                          [nom.rsplit(".")[-1]] + "; charset=utf-8")

        def _post(self):
            taille = int(self.headers.get("Content-Length") or 0)
            if taille > 20_000_000:
                self.close_connection = True
                raise Erreur("Demande trop volumineuse.")
            d = json.loads(self.rfile.read(taille) or b"{}")
            self._json(appli.post(urlsplit(self.path).path.removeprefix("/api/"), d))

        def _audio(self, chemin):
            if os.path.splitext(chemin)[1].lower() not in AUDIO or not os.path.isfile(chemin):
                raise Erreur("Musique introuvable.")
            total = os.path.getsize(chemin)
            debut, fin, code = 0, total - 1, 200
            if m := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or ""):
                debut, code = int(m[1]), 206
                fin = min(int(m[2] or fin), fin)
                if debut > fin:
                    return self._envoyer(416, b"", "text/plain", Content_Range=f"bytes */{total}")
            self.send_response(code)
            self.send_header("Content-Type", mimetypes.guess_type(chemin)[0] or "audio/mpeg")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(fin - debut + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {debut}-{fin}/{total}")
            self.end_headers()
            reste = fin - debut + 1
            with open(chemin, "rb") as f:
                f.seek(debut)
                while reste and (bloc := f.read(min(reste, 1 << 16))):
                    self.wfile.write(bloc)
                    reste -= len(bloc)
    return Requete


class Serveur(ThreadingHTTPServer):
    daemon_threads = True
    # Sous Windows, SO_REUSEADDR laisserait deux instances partager le port.
    allow_reuse_address = sys.platform != "win32"


def deja_lancee(port):
    try:
        ouvre = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with ouvre.open(f"http://127.0.0.1:{port}/api/ping", timeout=1) as r:
            return json.load(r).get("app") == "phototheque"
    except (OSError, ValueError, AttributeError):
        return False


def main():
    navigateur = "--sans-navigateur" not in sys.argv
    donnees = os.environ.get("PHOTOTHEQUE_DONNEES") or Path.home() / ".phototheque"
    exports = os.environ.get("PHOTOTHEQUE_EXPORTS") or Path.home() / "Diaporamas"
    premier = int(os.environ.get("PHOTOTHEQUE_PORT") or PORT)
    if deja_lancee(premier):
        print("La photothèque est déjà ouverte.")
        if navigateur:
            webbrowser.open(f"http://127.0.0.1:{premier}/")
        return
    appli = Application(donnees, exports)
    for port in range(premier, premier + 20):
        try:
            serveur = Serveur(("127.0.0.1", port), gestionnaire(appli))
            break
        except OSError:
            continue
    else:
        sys.exit("Aucun port libre pour démarrer l'application.")
    url = f"http://127.0.0.1:{port}/"
    print(f"Photothèque ouverte sur {url}\nLaissez cette fenêtre ouverte ; fermez-la pour quitter.")
    if navigateur:
        threading.Timer(0.5, webbrowser.open, (url,)).start()
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
