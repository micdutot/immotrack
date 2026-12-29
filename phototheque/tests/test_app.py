"""python -m unittest discover -s tests   (depuis le dossier phototheque)"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from PIL import Image  # noqa: E402

import app  # noqa: E402
import library  # noqa: E402
import video  # noqa: E402
from requetes import Demande  # noqa: E402

AUJ = date(2026, 5, 10)


def photo(chemin, quand=None, taille=(800, 600), couleur=(90, 120, 160), orientation=None):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    if quand:
        exif.get_ifd(0x8769)[36867] = quand
    if orientation:
        exif[0x0112] = orientation
    Image.new("RGB", taille, couleur).save(chemin, exif=exif)


class Demandes(unittest.TestCase):
    def d(self, t):
        return Demande(t, AUJ)

    def test_periode_lieu_duree(self):
        d = self.d("Un diaporama de l'été 2023 en Corse, 3 minutes")
        self.assertEqual((d.annees, d.duree, d.mots), ([2023], 180, ["corse"]))
        self.assertEqual(d.fenetres[0][:2], ("06-01", "08-31"))

    def test_dates(self):
        self.assertEqual(self.d("du 3 au 12 août 2023").fenetres[0][:2], ("08-03", "08-12"))
        self.assertEqual(self.d("14 juillet 2022").fenetres[0][:2], ("07-14", "07-14"))
        self.assertEqual(self.d("14/07/2022").intervalles, [("2022-07-14", "2022-07-14")])
        self.assertEqual(self.d("juin 2022 à mars 2023").intervalles, [("2022-06-01", "2023-03-31")])
        self.assertEqual(self.d("mois dernier").intervalles, [("2026-04-01", "2026-04-30")])

    def test_annees(self):
        self.assertEqual(self.d("de 2018 à 2020").annees, [2018, 2019, 2020])
        self.assertEqual(self.d("2018 et 2020").annees, [2018, 2020])
        self.assertEqual(self.d("depuis 2024").annees, [2024, 2025, 2026])
        self.assertEqual(self.d("années 90").annees, list(range(1990, 2000)))
        self.assertEqual(self.d("l'année dernière").annees, [2025])
        self.assertEqual(self.d("Noël dernier").annees, [2025])
        self.assertEqual(self.d("l'été dernier").annees, [2025])

    def test_quantites(self):
        d = self.d("40 photos favorites au hasard, 4 secondes par photo")
        self.assertEqual((d.nombre, d.favoris, d.ordre, d.par_photo, d.duree, d.mots),
                         (40, True, "hasard", 4, None, []))
        d = self.d("les 20 meilleures photos de 2023")
        self.assertEqual((d.nombre, d.favoris, d.annees), (20, True, [2023]))
        self.assertIsNone(self.d("été 2023 photos de Paul").nombre)
        self.assertEqual(self.d("2 min 30").duree, 150)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.disque = self.tmp / "Disque"
        photo(self.disque / "Corse" / "a.jpg", "2023:07:14 10:00:00")
        photo(self.disque / "Corse" / "b.jpg", "2023:07:20 10:00:00", couleur=(200, 90, 50))
        photo(self.disque / "Noël 2019" / "scan.jpg")
        os.utime(self.disque / "Noël 2019" / "scan.jpg", (1.6e9, 1.6e9))
        photo(self.disque / "IMG_20211224_203000.png")
        photo(self.disque / "icone.png", taille=(64, 64))
        (self.disque / "casse.jpg").write_bytes(b"pas une image")
        self.appli = app.Application(self.tmp / "donnees", self.tmp / "exports")
        self.b = self.appli.bib
        self.source = self.b.ajouter_source(str(self.disque))
        self.bilan = self.analyser()

    def analyser(self):
        return self.b.analyser(app.Tache("analyse"))

    def noms(self, r):
        return sorted(Path(p["rel"]).name for p in r["photos"])


class Photos(Base):
    def test_analyse(self):
        self.assertEqual((self.bilan["ajoutees"], self.bilan["illisibles"]), (4, 1))
        self.assertEqual(self.analyser()["ajoutees"], 0)
        dates = {Path(p["rel"]).name: (p["taken"][:10], p["date_source"]) for p in self.b.photos()["photos"]}
        self.assertEqual(dates["a.jpg"], ("2023-07-14", "exif"))
        self.assertEqual(dates["IMG_20211224_203000.png"], ("2021-12-24", "nom"))
        self.assertEqual(dates["scan.jpg"], ("2019-01-01", "dossier"))

    def test_recherche(self):
        self.assertEqual(self.noms(self.b.photos("corse")), ["a.jpg", "b.jpg"])
        self.assertEqual(self.noms(self.b.photos("noël")), ["IMG_20211224_203000.png", "scan.jpg"])
        self.assertEqual(self.noms(self.b.photos("Noël 2019")), ["scan.jpg"])
        self.assertEqual(self.b.photos("licorne")["total"], 0)

    def test_disque_debranche_garde_les_favoris(self):
        i = self.b.photos("corse")["photos"][0]["id"]
        self.b.marquer([i], "favorite", True)
        self.disque.rename(self.tmp / "Ailleurs")
        self.assertEqual(len(self.analyser()["hors_ligne"]), 1)
        self.assertEqual(self.b.photos()["total"], 4)
        self.assertEqual(self.b.composer("corse")["photos"], [])
        self.disque.mkdir()  # point de montage vide
        self.analyser()
        self.assertEqual(self.b.photos()["total"], 4)
        self.b.deplacer_source(self.source, str(self.tmp / "Ailleurs"))
        self.assertEqual(self.analyser()["ajoutees"], 0)
        self.assertEqual(self.b.photos(favoris=True)["photos"][0]["id"], i)

    def test_fichier_disparu_puis_revenu(self):
        f = self.disque / "Corse" / "a.jpg"
        f.rename(self.tmp / "a.jpg")
        self.assertEqual(self.analyser()["disparues"], 1)
        self.assertEqual(self.b.photos()["total"], 3)
        (self.tmp / "a.jpg").rename(f)
        self.analyser()
        self.assertEqual(self.b.photos()["total"], 4)

    def test_dossiers_imbriques_refuses(self):
        for c in (self.disque, self.disque / "Corse", self.tmp):
            with self.assertRaises(library.Erreur):
                self.b.ajouter_source(str(c))

    def test_doublons(self):
        shutil.copy2(self.disque / "Corse" / "a.jpg", self.disque / "copie.jpg")
        self.analyser()
        self.b.chercher_doublons(app.Tache("doublons"))
        self.assertEqual([len(g) for g in self.b.doublons()], [2])
        self.assertEqual(len(self.b.composer("juillet 2023")["photos"]), 2)

    def test_orientation(self):
        photo(self.disque / "portrait.jpg", orientation=6)
        self.analyser()
        p = self.b.photos("portrait")["photos"][0]
        self.assertEqual((p["width"], p["height"]), (600, 800))
        im = library.charger(str(self.disque / "portrait.jpg"), 400)
        self.assertEqual(im.size, (300, 400))

    def test_composer(self):
        r = self.b.composer("Corse licorne été 2023, 1 minute")
        self.assertEqual((len(r["photos"]), r["inconnus"], r["par_photo"]), (2, ["licorne"], 10))
        self.assertEqual(self.b.composer("licorne")["photos"], [])
        album = self.b.creer_album("Anniversaire Léa")
        self.b.album_contenu(album, [r["photos"][0]["id"]])
        self.assertEqual(len(self.b.composer("anniversaire de Léa")["photos"]), 1)

    def test_choisir_repartit_et_prefere_les_favoris(self):
        ph = [{"id": i, "rel": f"{i}.jpg", "size": i, "taken": f"2023-01-{i + 1:02d} 10:00:00",
               "date_source": "exif", "favorite": i == 7} for i in range(30)]
        ids = [p["id"] for p in library.choisir(ph, 5)]
        self.assertEqual(len(ids), 5)
        self.assertIn(7, ids)
        self.assertTrue(ids[0] < 6 and ids[-1] > 23)
        tirages = {frozenset(p["id"] for p in library.choisir(ph, 5, True)) for _ in range(20)}
        self.assertGreater(len(tirages), 1)


class Export(Base):
    def test_video(self):
        musique = self.tmp / "son.wav"
        subprocess.run([video.trouver_ffmpeg(), "-loglevel", "error", "-f", "lavfi", "-i",
                        "sine=d=1", str(musique)], check=True)
        avant = {f: f.read_bytes() for f in self.disque.rglob("*") if f.is_file()}
        photos = self.b.composer("corse")["photos"]
        for effet in ("zoom", "fondu", "aucun"):
            r = video.exporter(photos, "Été : Corse", {"par_photo": 1.5, "effet": effet, "hauteur": 720,
                               "dates": True, "carton": True, "musique": str(musique)},
                               self.tmp / "exports", app.Tache("export"))
            infos = subprocess.run([video.trouver_ffmpeg(), "-i", r["fichier"]],
                                   capture_output=True, text=True).stderr
            self.assertRegex(infos, r"Duration: 00:00:04\.[45]")
            self.assertIn("1280x720", infos)
            self.assertIn("Audio: aac", infos)
        self.assertEqual(len(list((self.tmp / "exports").iterdir())), 3)
        self.assertEqual(avant, {f: f.read_bytes() for f in self.disque.rglob("*") if f.is_file()})

    def test_arret(self):
        t = app.Tache("export")
        t.stop = True
        with self.assertRaises(app.Annulee):
            video.exporter(self.b.composer("corse")["photos"], "x", {}, self.tmp / "exports", t)
        self.assertEqual(list((self.tmp / "exports").iterdir()), [])


class Http(Base):
    def setUp(self):
        super().setUp()
        s = app.Serveur(("127.0.0.1", 0), app.gestionnaire(self.appli))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        self.url = f"http://127.0.0.1:{s.server_port}"

    def ouvrir(self, route, corps=None, **entetes):
        r = urllib.request.Request(self.url + route, corps,
                                   {k.replace("_", "-"): v for k, v in entetes.items()})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r) as f:
                return f.status, f.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_lecture(self):
        self.assertEqual(json.loads(self.ouvrir("/api/photos")[1])["total"], 4)
        i = self.b.photos()["photos"][0]["id"]
        self.assertEqual(self.ouvrir(f"/api/image/{i}")[1][:2], b"\xff\xd8")
        self.assertEqual(self.ouvrir("/../app.py")[0], 404)
        self.assertEqual(self.ouvrir("/api/audio?chemin=/etc/passwd")[0], 400)

    def test_autres_sites_refuses(self):
        self.assertEqual(self.ouvrir("/api/analyser", b"{}")[0], 403)
        self.assertEqual(self.ouvrir("/api/photos", Host="mechant.example")[0], 403)
        self.assertEqual(self.ouvrir("/api/photos", Sec_Fetch_Site="cross-site")[0], 403)
        self.assertEqual(self.ouvrir("/api/analyser", b"{}", X_Phototheque="1")[0], 200)


if __name__ == "__main__":
    unittest.main()
