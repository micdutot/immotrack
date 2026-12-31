"""Index des photos (SQLite). Les fichiers d'origine ne sont jamais modifiés."""
import hashlib
import io
import json
import os
import random
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageCms, ImageOps

import themes
from requetes import MOT_OU_THEME, Demande, index_mots

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
    HEIF = True
except ImportError:
    HEIF = False

Image.MAX_IMAGE_PIXELS = 250_000_000  # laisse passer les grands panoramas

EXT = {".jpg", ".jpeg", ".jpe", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
if HEIF:
    EXT |= {".heic", ".heif"}
EXT_RAW = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2", ".raf"}
DOSSIERS_IGNORES = {"$recycle.bin", "system volume information", "node_modules",
                    "__pycache__", "windows", "program files", "program files (x86)",
                    "appdata", "programdata", "lost+found", "@eadir"}
COTE_MIN = 320  # en dessous : icônes, vignettes…

SCHEMA = """
CREATE TABLE IF NOT EXISTS roots(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, scanned TEXT);
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, root_id INTEGER NOT NULL REFERENCES roots(id) ON DELETE CASCADE,
  rel TEXT NOT NULL, size INTEGER, mtime REAL, taken TEXT, date_source TEXT,
  width INTEGER, height INTEGER, camera TEXT, search TEXT, hash TEXT,
  favorite INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
  missing INTEGER DEFAULT 0, ignored TEXT, UNIQUE(root_id, rel));
CREATE INDEX IF NOT EXISTS i_taken ON photos(taken);
CREATE INDEX IF NOT EXISTS i_size ON photos(size);
CREATE TABLE IF NOT EXISTS albums(id INTEGER PRIMARY KEY, name TEXT NOT NULL, search TEXT);
CREATE TABLE IF NOT EXISTS album_photos(
  album_id INTEGER REFERENCES albums(id) ON DELETE CASCADE,
  photo_id INTEGER REFERENCES photos(id) ON DELETE CASCADE, PRIMARY KEY(album_id, photo_id));
CREATE TABLE IF NOT EXISTS themes(id INTEGER PRIMARY KEY, name TEXT NOT NULL, search TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS photo_themes(
  photo_id INTEGER REFERENCES photos(id) ON DELETE CASCADE,
  theme_id INTEGER REFERENCES themes(id) ON DELETE CASCADE, PRIMARY KEY(photo_id, theme_id));
CREATE INDEX IF NOT EXISTS i_theme ON photo_themes(theme_id);
CREATE TABLE IF NOT EXISTS index_files(root_id INTEGER REFERENCES roots(id) ON DELETE CASCADE,
  dir TEXT, stamp TEXT, PRIMARY KEY(root_id, dir));
CREATE TABLE IF NOT EXISTS slideshows(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
  photo_ids TEXT NOT NULL, settings TEXT NOT NULL, updated TEXT);
"""
VISIBLE = "p.missing=0 AND p.ignored IS NULL"
CHAMPS = ("p.id, p.rel, p.taken, p.date_source, p.width, p.height, p.camera, "
          "p.size, p.favorite, p.hidden, r.path AS root, "
          "(SELECT group_concat(t.name, ', ') FROM photo_themes pt JOIN themes t "
          "ON t.id=pt.theme_id WHERE pt.photo_id=p.id) AS themes")


class Erreur(Exception):
    """Erreur à montrer telle quelle à l'utilisateur."""


def date_dans_nom(texte):
    m = re.search(r"(?<!\d)((?:19|20)\d\d)[-_. ]?(0[1-9]|1[0-2])[-_. ]?(0[1-9]|[12]\d|3[01])"
                  r"(?:[-_. T]*(?:a |at |à )?([01]\d|2[0-3])[-_.h:]?([0-5]\d)[-_.m:]?([0-5]\d))?(?!\d)", texte)
    if m:
        try:
            d = datetime(*(int(x or 0) for x in m.groups()))
            if d.year <= datetime.now().year + 1:
                return d
        except ValueError:
            pass
    return None


def lire_infos(chemin, rel, mtime):
    """Dimensions, date de prise de vue et appareil, sans décoder l'image."""
    with Image.open(chemin) as im:
        w, h = im.size
        exif = im.getexif()
        sous = exif.get_ifd(0x8769)
        if exif.get(0x0112) in (5, 6, 7, 8):
            w, h = h, w
        prise, source = None, "exif"
        for v in (sous.get(36867), sous.get(36868), exif.get(306)):
            try:
                prise = datetime.strptime(str(v).strip("\0 ")[:19], "%Y:%m:%d %H:%M:%S")
                if prise.year >= 1900:
                    break
                prise = None
            except ValueError:
                continue
        texte = lambda tag: str(exif.get(tag) or "").strip("\0 ")
        marque, modele = texte(271), texte(272)
        appareil = modele if modele.lower().startswith(marque.lower()) else f"{marque} {modele}"
    fichier = datetime.fromtimestamp(max(mtime, 0))
    if not prise:
        prise, source = date_dans_nom(Path(rel).name), "nom"
    if not prise:
        for dossier in reversed(Path(rel).parts[:-1]):
            prise, source = date_dans_nom(dossier), "dossier"
            if prise:
                break
            m = re.search(r"(?<!\d)((?:19|20)\d\d)(?:[-_. ](0[1-9]|1[0-2]))?(?!\d)", dossier)
            if m and int(m[1]) <= datetime.now().year:
                y, mo = int(m[1]), int(m[2] or 0)
                # La date du fichier, plus précise, si elle est cohérente avec le dossier.
                if fichier.year == y and mo in (0, fichier.month):
                    prise = fichier
                else:
                    prise = datetime(y, mo or 1, 1)
                break
    if not prise:
        prise, source = fichier, "fichier"
    return w, h, prise.strftime("%Y-%m-%d %H:%M:%S"), source, appareil.strip()


_decodage = threading.Semaphore(max(2, min(6, os.cpu_count() or 2)))


def charger(chemin, cote):
    """Image RVB sRGB, redressée, dont le grand côté ne dépasse pas `cote`."""
    with _decodage, Image.open(chemin) as im:
        im.draft("RGB", (cote, cote))
        profil = im.info.get("icc_profile")
        im = ImageOps.exif_transpose(im)
        im.thumbnail((cote, cote), Image.Resampling.LANCZOS, reducing_gap=3.0)
        if profil and im.mode in ("RGB", "CMYK"):
            try:
                im = ImageCms.profileToProfile(
                    im, ImageCms.ImageCmsProfile(io.BytesIO(profil)),
                    ImageCms.createProfile("sRGB"), outputMode="RGB")
            except (ImageCms.PyCMSError, OSError, ValueError):
                pass
        if im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
            im = im.convert("RGBA")
            fond = Image.new("RGBA", im.size, "white")
            im = Image.alpha_composite(fond, im)
        return im.convert("RGB")


def _maintenant():
    return datetime.now().isoformat(" ", "seconds")


class Bibliotheque:
    def __init__(self, dossier):
        self.dossier = Path(dossier)
        (self.dossier / "vignettes").mkdir(parents=True, exist_ok=True)
        self.base = self.dossier / "phototheque.sqlite"
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            if "index_disque" not in [x["name"] for x in c.execute("PRAGMA table_info(roots)")]:
                c.execute("ALTER TABLE roots ADD COLUMN index_disque INTEGER DEFAULT 0")
        self.verrou_index = threading.RLock()

    @contextmanager
    def db(self):
        c = sqlite3.connect(self.base, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    # -- dossiers surveillés ---------------------------------------------
    def sources(self):
        with self.db() as c:
            lignes = c.execute(f"""SELECT r.*,
                (SELECT COUNT(*) FROM photos p WHERE p.root_id=r.id AND {VISIBLE}) AS n
                FROM roots r ORDER BY path""").fetchall()
        return [{**dict(r), "online": os.path.isdir(r["path"])} for r in lignes]

    def _verifier_dossier(self, chemin, sauf=None):
        if not chemin or not os.path.isdir(chemin):
            raise Erreur("Ce dossier est introuvable.")
        chemin = os.path.abspath(chemin)
        for s in self.sources():
            if s["id"] == sauf:
                continue
            a, b = os.path.normcase(chemin), os.path.normcase(s["path"])
            if a == b:
                raise Erreur("Ce dossier est déjà dans la photothèque.")
            if a.startswith(os.path.join(b, "")):
                raise Erreur(f"Ce dossier est déjà couvert par « {s['path']} ».")
            if b.startswith(os.path.join(a, "")):
                raise Erreur(f"Il contient « {s['path']} », déjà ajouté. Retirez-le d'abord.")
        return chemin

    def ajouter_source(self, chemin):
        chemin = self._verifier_dossier(chemin)
        with self.db() as c:
            return c.execute("INSERT INTO roots(path) VALUES(?)", (chemin,)).lastrowid

    def deplacer_source(self, id_, chemin):
        """Le disque a changé de lettre ou de nom : favoris et albums sont gardés."""
        chemin = self._verifier_dossier(chemin, sauf=id_)
        with self.db() as c:
            c.execute("UPDATE roots SET path=? WHERE id=?", (chemin, id_))

    def retirer_source(self, id_):
        with self.db() as c:
            c.execute("DELETE FROM roots WHERE id=?", (id_,))

    # -- analyse -----------------------------------------------------------
    def analyser(self, tache):
        bilan = {"ajoutees": 0, "illisibles": 0, "raw": 0, "disparues": 0, "hors_ligne": [],
                 "dossiers_inaccessibles": 0, "deplacees": 0, "index_lus": 0, "index_refuses": []}
        with self.db() as c:
            dernier = c.execute("SELECT COALESCE(MAX(id),0) FROM photos").fetchone()[0]
        analysees = []
        for s in self.sources():
            if not s["online"]:
                bilan["hors_ligne"].append(s["path"])
                continue
            dossiers_index = self._analyser_source(s, tache, bilan)
            if dossiers_index is not None:
                analysees.append((s, dossiers_index))
        n = self._reconnaitre_deplacees(dernier)
        bilan["deplacees"] = n
        bilan["ajoutees"] = max(0, bilan["ajoutees"] - n)
        bilan["disparues"] = max(0, bilan["disparues"] - n)
        for s, dossiers_index in analysees:
            for d in dossiers_index:
                tache.verifier()
                bilan["index_lus"] += self._relire_index(s["id"], s["path"], d)
            if s["index_disque"]:
                bilan["index_refuses"] += self._ecrire_tous_index(s["id"], s["path"], tache)
        return bilan

    def _reconnaitre_deplacees(self, dernier):
        """Une photo déplacée dans l'explorateur garde favoris, thèmes et albums."""
        n, prises = 0, set()
        with self.db() as c:
            for r in c.execute("""SELECT a.id AS ancien, b.* FROM photos b JOIN photos a
                    ON a.size=b.size AND a.missing=1 AND a.ignored IS NULL
                    AND (a.mtime=b.mtime OR (a.taken=b.taken AND a.date_source='exif'))
                    WHERE b.id>? AND b.missing=0 AND b.ignored IS NULL
                    ORDER BY b.id, a.mtime<>b.mtime""", (dernier,)).fetchall():
                if r["ancien"] in prises or r["id"] in prises:
                    continue
                prises |= {r["ancien"], r["id"]}
                c.execute("DELETE FROM photos WHERE id=?", (r["id"],))
                c.execute("""UPDATE photos SET root_id=?, rel=?, mtime=?, taken=?, date_source=?,
                    search=?, missing=0 WHERE id=?""", (r["root_id"], r["rel"], r["mtime"],
                          r["taken"], r["date_source"], r["search"], r["ancien"]))
                n += 1
        return n

    def _analyser_source(self, source, tache, bilan):
        racine = source["path"]
        with self.db() as c:
            connus = {r["rel"]: (r["size"], r["mtime"], r["missing"]) for r in c.execute(
                "SELECT rel,size,mtime,missing FROM photos WHERE root_id=?", (source["id"],))}
        vus, lot, erreurs, dossiers_index = set(), [], [], []

        def ecrire():
            with self.db() as c:
                c.executemany("""INSERT INTO photos(root_id,rel,size,mtime,taken,date_source,
                    width,height,camera,search,ignored) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(root_id,rel) DO UPDATE SET size=excluded.size, mtime=excluded.mtime,
                    taken=excluded.taken, date_source=excluded.date_source, width=excluded.width,
                    height=excluded.height, camera=excluded.camera, search=excluded.search,
                    ignored=excluded.ignored, missing=0, hash=NULL""", lot)
            lot.clear()

        for dossier, sous, fichiers in os.walk(racine, onerror=erreurs.append):
            if ".photoslibrary" in dossier.lower():
                # Photos d'Apple : seulement les originaux, pas les copies réduites.
                if dossier.lower().endswith(".photoslibrary"):
                    sous[:] = [d for d in sous if d.lower() in ("originals", "masters")]
            sous[:] = sorted(d for d in sous
                             if not d.startswith(".") and d.lower() not in DOSSIERS_IGNORES)
            if themes.INDEX in fichiers:
                d = os.path.relpath(dossier, racine)
                dossiers_index.append("" if d == "." else d)
            for nom in fichiers:
                tache.verifier()
                ext = os.path.splitext(nom)[1].lower()
                if ext in EXT_RAW:
                    bilan["raw"] += 1
                if ext not in EXT or nom.startswith("."):
                    continue
                chemin = os.path.join(dossier, nom)
                rel = os.path.relpath(chemin, racine)
                try:
                    rel.encode("utf-8")
                    st = os.stat(chemin)
                except (OSError, UnicodeError):
                    bilan["illisibles"] += 1
                    continue
                vus.add(rel)
                tache.fait += 1
                tache.message = os.path.join(os.path.basename(racine) or racine,
                                             os.path.dirname(rel))
                ancien = connus.get(rel)
                if ancien and ancien[:2] == (st.st_size, st.st_mtime) and not ancien[2]:
                    continue
                ignore = None
                try:
                    w, h, prise, src, app = lire_infos(chemin, rel, st.st_mtime)
                    if max(w, h) < COTE_MIN:
                        ignore = "petite"
                    elif not ancien:
                        bilan["ajoutees"] += 1
                except Exception as e:  # un fichier abîmé ne doit pas arrêter l'analyse
                    if not os.path.isdir(racine):
                        break
                    w = h = 0
                    prise, src, app, ignore = None, None, "", f"illisible : {e}"
                    bilan["illisibles"] += 1
                lot.append((source["id"], rel, st.st_size, st.st_mtime, prise, src, w, h, app,
                            index_mots(f"{rel} {app}"), ignore))
                if len(lot) >= 100:
                    ecrire()
        ecrire()
        bilan["dossiers_inaccessibles"] += len(erreurs)
        disparus = [r for r, v in connus.items() if r not in vus and not v[2]]
        # Disque débranché en cours de route ou point de montage vide : ne rien conclure.
        if not os.path.isdir(racine) or (connus and not vus):
            bilan["hors_ligne"].append(racine)
            return None
        with self.db() as c:
            if not erreurs:
                c.executemany("UPDATE photos SET missing=1 WHERE root_id=? AND rel=?",
                              [(source["id"], r) for r in disparus])
                bilan["disparues"] += len(disparus)
            c.execute("UPDATE roots SET scanned=? WHERE id=?", (_maintenant(), source["id"]))
        return dossiers_index

    # -- consultation --------------------------------------------------------
    def _filtre(self, c, demande, strict):
        """Conditions SQL + mots de la demande qui ne correspondent à rien."""
        ou, args = [VISIBLE], []
        cond, a = demande.sql_dates()
        if cond:
            ou.append(cond)
            args += a
        if demande.favoris:
            ou.append("p.favorite=1")
        un = (f"({MOT_OU_THEME} OR p.id IN (SELECT ap.photo_id FROM album_photos ap "
              "JOIN albums al ON al.id=ap.album_id WHERE al.search LIKE ?))")
        connus, inconnus = [], []
        for mot in demande.mots:
            trouve = c.execute(f"SELECT 1 FROM photos p WHERE {VISIBLE} AND {un} LIMIT 1",
                               [f"% {mot}%"] * 3).fetchone()
            (connus if trouve else inconnus).append(mot)
        if inconnus and (strict or (not connus and len(ou) == 1)):
            ou.append("0")
        elif connus:
            tous = " AND ".join([un] * len(connus))
            m = [x for mot in connus for x in [f"% {mot}%"] * 3]
            base = " AND ".join(ou)
            if strict or c.execute(f"SELECT 1 FROM photos p WHERE {base} AND {tous} LIMIT 1",
                                   args + m).fetchone():
                ou.append(tous)
            else:
                ou.append("(" + " OR ".join([un] * len(connus)) + ")")
            args += m
        return ou, args, inconnus

    def photos(self, q="", annee=None, source=None, album=None, favoris=False,
               masquees=False, debut=0, limite=200, theme=None, ids_seuls=False):
        with self.db() as c:
            ou, args, inconnus = self._filtre(c, Demande(q), strict=True)
            ou.append(f"p.hidden={int(bool(masquees))}")
            if favoris:
                ou.append("p.favorite=1")
            for sql, v in (("substr(p.taken,1,4)=?", annee), ("p.root_id=?", source),
                           ("p.id IN (SELECT photo_id FROM album_photos WHERE album_id=?)", album),
                           ("p.id IN (SELECT photo_id FROM photo_themes WHERE theme_id=?)", theme)):
                if v:
                    ou.append(sql)
                    args.append(v)
            w = " AND ".join(ou)
            if ids_seuls:
                return [r[0] for r in c.execute(f"SELECT p.id FROM photos p WHERE {w} LIMIT 20000", args)]
            total = c.execute(f"SELECT COUNT(*) FROM photos p WHERE {w}", args).fetchone()[0]
            lignes = c.execute(f"""SELECT {CHAMPS} FROM photos p JOIN roots r ON r.id=p.root_id
                WHERE {w} ORDER BY p.taken DESC, p.id DESC LIMIT ? OFFSET ?""",
                [*args, limite, debut]).fetchall()
        return {"total": total, "photos": [dict(r) for r in lignes], "inconnus": inconnus}

    def par_ids(self, ids):
        with self.db() as c:
            trouves = {}
            for i in range(0, len(ids), 500):
                b = ids[i:i + 500]
                for r in c.execute(f"""SELECT {CHAMPS} FROM photos p JOIN roots r ON r.id=p.root_id
                        WHERE p.id IN ({','.join('?' * len(b))})""", b):
                    trouves[r["id"]] = dict(r)
        return [trouves[i] for i in ids if i in trouves]

    def annees(self):
        with self.db() as c:
            return [dict(r) for r in c.execute(f"""SELECT substr(taken,1,4) AS annee, COUNT(*) AS n
                FROM photos p WHERE {VISIBLE} AND hidden=0 GROUP BY 1 ORDER BY 1 DESC""")]

    def chemin(self, id_):
        with self.db() as c:
            r = c.execute("""SELECT r.path, p.rel, p.mtime FROM photos p
                JOIN roots r ON r.id=p.root_id WHERE p.id=?""", (id_,)).fetchone()
        if not r:
            raise Erreur("Photo inconnue.")
        return os.path.join(r["path"], r["rel"]), r["mtime"]

    def image(self, id_, cote):
        chemin, mtime = self.chemin(id_)
        cache = None
        if cote <= 400:  # seules les vignettes sont gardées sur le disque
            cache = self.dossier / "vignettes" / f"{id_ % 256:02x}" / f"{id_}-{int(mtime)}.jpg"
            if cache.exists():
                return cache.read_bytes()
        if not os.path.exists(chemin):
            raise Erreur("Fichier introuvable : le disque est-il branché ?")
        tampon = io.BytesIO()
        charger(chemin, cote).save(tampon, "JPEG", quality=82 if cache else 90)
        if cache:
            cache.parent.mkdir(exist_ok=True)
            tmp = cache.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_bytes(tampon.getvalue())
            os.replace(tmp, cache)
        return tampon.getvalue()

    # -- rangement -----------------------------------------------------------
    def marquer(self, ids, champ, valeur):
        if champ not in ("favorite", "hidden"):
            raise Erreur("Champ inconnu.")

        def modifier(c):
            c.executemany(f"UPDATE photos SET {champ}=? WHERE id=?",
                          [(int(bool(valeur)), i) for i in ids])
        return self._modifier_et_indexer(ids, modifier)

    # -- thèmes et index sur le disque -----------------------------------------
    @staticmethod
    def _theme_id(c, nom):
        nom = themes.nettoyer(nom)
        mots = index_mots(nom)
        if not mots.strip():
            raise Erreur("Donnez un nom au thème.")
        c.execute("INSERT OR IGNORE INTO themes(name,search) VALUES(?,?)", (nom, mots))
        return c.execute("SELECT id FROM themes WHERE search=?", (mots,)).fetchone()[0]

    def themes(self):
        with self.db() as c:
            return [dict(r) for r in c.execute(f"""SELECT t.id, t.name, COUNT(p.id) AS n,
                MIN(p.id) AS cover FROM themes t JOIN photo_themes pt ON pt.theme_id=t.id
                JOIN photos p ON p.id=pt.photo_id AND {VISIBLE} AND p.hidden=0
                GROUP BY t.id ORDER BY t.name COLLATE NOCASE""")]

    def classer(self, ids, nom, retirer=False):
        """Ajoute (ou retire) un thème à des photos."""
        def modifier(c):
            t = self._theme_id(c, nom)
            c.executemany("DELETE FROM photo_themes WHERE photo_id=? AND theme_id=?" if retirer else
                          "INSERT OR IGNORE INTO photo_themes(photo_id,theme_id) VALUES(?,?)",
                          [(i, t) for i in ids])
        return self._modifier_et_indexer(ids, modifier)

    def classer_dossiers(self, choix):
        """`choix` : [{source, dossier, theme}] ; concerne les photos directement dans le dossier."""
        voulu = {(int(x["source"]), x["dossier"]): x["theme"] for x in choix}
        par_theme = {}
        for cle, ids in self._photos_par_dossier().items():
            if cle in voulu:
                par_theme.setdefault(voulu[cle], []).extend(p["id"] for p in ids)
        refuses = []
        for nom, ids in par_theme.items():
            refuses += self.classer(ids, nom)["index_refuses"]
        return {"photos": sum(map(len, par_theme.values())), "index_refuses": refuses}

    def _photos_par_dossier(self):
        with self.db() as c:
            lignes = c.execute(f"""SELECT p.id, p.root_id, p.rel, p.taken, r.path AS root,
                (SELECT group_concat(t.name, ', ') FROM photo_themes pt JOIN themes t
                 ON t.id=pt.theme_id WHERE pt.photo_id=p.id) AS themes
                FROM photos p JOIN roots r ON r.id=p.root_id
                WHERE {VISIBLE} AND p.hidden=0 ORDER BY p.taken""").fetchall()
        dossiers = {}
        for r in lignes:
            dossiers.setdefault((r["root_id"], os.path.dirname(r["rel"])), []).append(r)
        return dossiers

    def dossiers(self):
        """Dossiers contenant des photos, avec leurs thèmes et une suggestion."""
        resultat = []
        for (source, dossier), ph in self._photos_par_dossier().items():
            noms = sorted({t for p in ph if p["themes"] for t in p["themes"].split(", ")})
            nom = dossier or os.path.basename(ph[0]["root"].rstrip("\\/"))
            resultat.append({"source": source, "root": ph[0]["root"], "dossier": dossier, "n": len(ph),
                             "sans_theme": sum(not p["themes"] for p in ph), "themes": noms,
                             "debut": ph[0]["taken"], "fin": ph[-1]["taken"], "cover": ph[len(ph) // 2]["id"],
                             "suggestion": themes.suggerer(nom, ph[0]["taken"], ph[-1]["taken"], len(ph))})
        return sorted(resultat, key=lambda d: d["fin"], reverse=True)

    def _modifier_et_indexer(self, ids, modifier):
        """Applique un changement puis met à jour les index des dossiers concernés."""
        with self.verrou_index:
            dossiers = {}
            with self.db() as c:
                for i in ids:
                    r = c.execute("""SELECT p.rel, r.id, r.path FROM photos p JOIN roots r
                        ON r.id=p.root_id WHERE p.id=? AND r.index_disque=1""", (i,)).fetchone()
                    if r:
                        dossiers[(r["id"], r["path"], os.path.dirname(r["rel"]))] = None
            for d in dossiers:  # d'abord reprendre ce qui aurait été modifié dans Excel
                self._relire_index(*d)
            with self.db() as c:
                modifier(c)
            return {"index_refuses": [x for d in dossiers for x in self._ecrire_un_index(*d)]}

    def _lignes_dossier(self, c, source, dossier):
        debut = os.path.join(dossier, "") if dossier else ""
        lignes = c.execute("""SELECT p.id, p.rel, p.taken, p.favorite,
            (SELECT group_concat(name, ', ') FROM (SELECT t.name FROM photo_themes pt JOIN themes t
             ON t.id=pt.theme_id WHERE pt.photo_id=p.id ORDER BY t.search)) AS themes
            FROM photos p WHERE root_id=? AND missing=0 AND ignored IS NULL
            AND substr(rel,1,?)=? ORDER BY rel""", (source, len(debut), debut))
        return [r for r in lignes if os.path.dirname(r["rel"]) == dossier]

    def _relire_index(self, source, racine, dossier):
        """Importe un index nouveau ou modifié à la main. Renvoie True s'il a été lu."""
        with self.verrou_index:
            chemin = os.path.join(racine, dossier, themes.INDEX)
            marque = themes.empreinte(chemin)
            with self.db() as c:
                r = c.execute("SELECT stamp FROM index_files WHERE root_id=? AND dir=?",
                              (source, dossier)).fetchone()
                if not marque or (r and r["stamp"] == marque):
                    return False
                try:
                    contenu = themes.lire_index(chemin)
                except (OSError, ValueError, themes.csv.Error):
                    return False
                if contenu is None:
                    return False
                for p in self._lignes_dossier(c, source, dossier):
                    noms, favori = contenu.get(themes.cle(os.path.basename(p["rel"])), (None, False))
                    if noms is None:
                        continue
                    if r:  # index déjà connu, donc modifié à la main : il fait foi
                        c.execute("DELETE FROM photo_themes WHERE photo_id=?", (p["id"],))
                    else:  # première lecture : compléter sans rien perdre
                        favori = favori or p["favorite"]
                    for nom in noms:
                        if index_mots(nom).strip():
                            c.execute("INSERT OR IGNORE INTO photo_themes VALUES(?,?)",
                                      (p["id"], self._theme_id(c, nom)))
                    c.execute("UPDATE photos SET favorite=? WHERE id=?", (int(bool(favori)), p["id"]))
                c.execute("INSERT OR REPLACE INTO index_files VALUES(?,?,?)", (source, dossier, marque))
            return True

    def _ecrire_un_index(self, source, racine, dossier):
        """Renvoie [] ou [chemin] si l'écriture a été refusée."""
        with self.verrou_index:
            chemin = os.path.join(racine, dossier, themes.INDEX)
            with self.db() as c:
                lignes = [(os.path.basename(p["rel"]), p["taken"][:16], p["themes"] or "",
                           "oui" if p["favorite"] else "") for p in self._lignes_dossier(c, source, dossier)]
                if not lignes:
                    return []
                try:
                    themes.ecrire_index(chemin, lignes)
                except OSError:  # protégé, ouvert dans Excel, disque débranché, ou pas à nous
                    return [chemin]
                c.execute("INSERT OR REPLACE INTO index_files VALUES(?,?,?)",
                          (source, dossier, themes.empreinte(chemin)))
            return []

    def _ecrire_tous_index(self, source, racine, tache):
        refuses = []
        for s, dossier in self._photos_par_dossier():
            if s == source:
                tache.verifier()
                tache.message = os.path.join(dossier, themes.INDEX)
                refuses += self._ecrire_un_index(source, racine, dossier)
        return refuses

    def regler_index(self, source, actif):
        with self.db() as c:
            c.execute("UPDATE roots SET index_disque=? WHERE id=?", (int(bool(actif)), source))

    def albums(self):
        with self.db() as c:
            return [dict(r) for r in c.execute(f"""SELECT a.id, a.name,
                COUNT(p.id) AS n, MIN(p.id) AS cover FROM albums a
                LEFT JOIN album_photos ap ON ap.album_id=a.id
                LEFT JOIN photos p ON p.id=ap.photo_id AND {VISIBLE} AND p.hidden=0
                GROUP BY a.id ORDER BY a.name COLLATE NOCASE""")]

    def creer_album(self, nom):
        nom = (nom or "").strip()
        if not nom:
            raise Erreur("Donnez un nom à l'album.")
        with self.db() as c:
            return c.execute("INSERT INTO albums(name,search) VALUES(?,?)",
                             (nom, index_mots(nom))).lastrowid

    def supprimer_album(self, id_):
        with self.db() as c:
            c.execute("DELETE FROM albums WHERE id=?", (id_,))

    def album_contenu(self, id_, ids, retirer=False):
        sql = ("DELETE FROM album_photos WHERE album_id=? AND photo_id=?" if retirer else
               "INSERT OR IGNORE INTO album_photos(album_id,photo_id) VALUES(?,?)")
        with self.db() as c:
            c.executemany(sql, [(id_, i) for i in ids])

    # -- doublons --------------------------------------------------------------
    def chercher_doublons(self, tache):
        with self.db() as c:
            lignes = c.execute(f"""SELECT p.id, p.rel, r.path FROM photos p
                JOIN roots r ON r.id=p.root_id WHERE {VISIBLE} AND p.hash IS NULL AND p.size IN
                (SELECT size FROM photos p WHERE {VISIBLE} GROUP BY size HAVING COUNT(*)>1)""").fetchall()
        tache.total = len(lignes)
        for r in lignes:
            tache.verifier()
            tache.fait += 1
            tache.message = r["rel"]
            h = hashlib.blake2b(digest_size=20)
            try:
                with open(os.path.join(r["path"], r["rel"]), "rb") as f:
                    while bloc := f.read(1 << 20):
                        h.update(bloc)
            except OSError:
                continue
            with self.db() as c:
                c.execute("UPDATE photos SET hash=? WHERE id=?", (h.hexdigest(), r["id"]))
        return {"groupes": len(self.doublons())}

    def doublons(self):
        with self.db() as c:
            lignes = c.execute(f"""SELECT {CHAMPS}, p.hash FROM photos p
                JOIN roots r ON r.id=p.root_id
                WHERE {VISIBLE} AND p.hidden=0 AND p.hash IN (SELECT hash FROM photos p
                  WHERE {VISIBLE} AND p.hidden=0 AND hash IS NOT NULL
                  GROUP BY hash HAVING COUNT(*)>1)
                ORDER BY p.size DESC, p.hash, length(p.rel)""").fetchall()
        groupes = {}
        for r in lignes:
            groupes.setdefault(r["hash"], []).append(dict(r))
        return list(groupes.values())

    # -- diaporamas --------------------------------------------------------------
    def composer(self, texte):
        """Choisit les photos correspondant à une demande en français."""
        d = Demande(texte)
        en_ligne = [s["id"] for s in self.sources() if s["online"]]
        with self.db() as c:
            ou, args, inconnus = self._filtre(c, d, strict=False)
            ou.append("p.hidden=0")
            ou.append(f"p.root_id IN ({','.join(map(str, en_ligne)) or 'NULL'})")
            lignes = c.execute(f"""SELECT {CHAMPS}, p.hash FROM photos p
                JOIN roots r ON r.id=p.root_id WHERE {' AND '.join(ou)}
                ORDER BY p.taken, p.id""", args).fetchall()
        par_photo = min(max(d.par_photo or 5, 1.5), 60)
        voulu = d.nombre or (round(d.duree / par_photo) if d.duree else 60)
        voulu = min(max(voulu, 1), 1000)
        choisies = choisir([dict(r) for r in lignes], voulu, d.ordre == "hasard")
        if d.ordre == "hasard":
            random.shuffle(choisies)
        if d.duree and not d.par_photo and choisies:
            # Trop peu de photos pour la durée voulue : les montrer plus longtemps.
            par_photo = min(max(round(d.duree / len(choisies), 1), 1.5), 10)
        return {"photos": choisies, "trouvees": len(lignes), "compris": d.resume()
                + [f"« {m} »" for m in d.mots if m not in inconnus],
                "inconnus": inconnus, "par_photo": par_photo}

    def diaporamas(self):
        with self.db() as c:
            return [{"id": r["id"], "name": r["name"], "updated": r["updated"],
                     "photo_ids": json.loads(r["photo_ids"]), "settings": json.loads(r["settings"])}
                    for r in c.execute("SELECT * FROM slideshows ORDER BY updated DESC")]

    def enregistrer_diaporama(self, id_, nom, ids, reglages):
        v = ((nom or "").strip() or "Sans titre", json.dumps(ids), json.dumps(reglages), _maintenant())
        with self.db() as c:
            if id_ and c.execute("UPDATE slideshows SET name=?,photo_ids=?,settings=?,updated=? "
                                 "WHERE id=?", (*v, id_)).rowcount:
                return id_
            return c.execute("INSERT INTO slideshows(name,photo_ids,settings,updated) "
                             "VALUES(?,?,?,?)", v).lastrowid

    def supprimer_diaporama(self, id_):
        with self.db() as c:
            c.execute("DELETE FROM slideshows WHERE id=?", (id_,))


def choisir(photos, voulu, hasard=False):
    """Réduit une liste chronologique à `voulu` photos réparties sur la période."""
    vues, uniques = set(), []
    for p in photos:
        cle = p.get("hash") or (p["size"], p["taken"])
        if cle not in vues:
            vues.add(cle)
            uniques.append(p)
    capture = re.compile(r"screenshot|capture|screen_shot", re.I)
    sans = [p for p in uniques if not capture.search(os.path.basename(p["rel"]))]
    uniques = sans or uniques
    if len(uniques) > voulu:
        # Rafales : une seule photo par série prise à moins de 3 secondes d'écart.
        gardees, precedent = [], None
        for p in uniques:
            t = time.mktime(time.strptime(p["taken"], "%Y-%m-%d %H:%M:%S")) if \
                p["date_source"] in ("exif", "nom") and not p["taken"].endswith("00:00:00") else None
            if t is not None and precedent is not None and t - precedent < 3:
                if p["favorite"] and not gardees[-1]["favorite"]:
                    gardees[-1] = p
            else:
                gardees.append(p)
            precedent = t
        if len(gardees) >= voulu:
            uniques = gardees
    n = len(uniques)
    if n <= voulu:
        return uniques
    if hasard:
        return random.sample(uniques, voulu)
    resultat = []
    for i in range(voulu):
        tranche = uniques[i * n // voulu:(i + 1) * n // voulu]
        favoris = [p for p in tranche if p["favorite"]]
        resultat.append(favoris[0] if favoris else tranche[len(tranche) // 2])
    return resultat
