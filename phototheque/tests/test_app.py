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
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
from PIL import Image  # noqa: E402

import app  # noqa: E402
import library  # noqa: E402
import tele  # noqa: E402
import themes  # noqa: E402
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


class Themes(Base):
    def index(self, dossier="Corse"):
        return self.disque / dossier / themes.INDEX

    def themes_de(self, nom):
        return next(p["themes"] for p in self.b.photos()["photos"] if p["rel"].endswith(nom))

    def ids(self, q):
        return [p["id"] for p in self.b.photos(q)["photos"]]

    def test_suggestions(self):
        s = lambda d, a="2023-03-01", b="2023-03-01", n=5: themes.suggerer(d, a, b, n)
        self.assertEqual(s("Photos/Vacances Corse"), "Vacances")
        self.assertEqual(s("Anniv Léa"), "Anniversaire")
        self.assertEqual(s("Mercredi"), None)
        self.assertEqual(s("100CANON", "2023-07-20", "2023-08-04", 80), "Vacances")
        self.assertEqual(s("100CANON", "2023-07-01", "2023-08-31", 80), None)

    def test_classer_et_chercher(self):
        self.b.classer_dossiers([{"source": self.source, "dossier": "Corse", "theme": "Vacances"}])
        self.b.classer(self.ids("a.jpg corse")[:1], "vacances")  # même thème, autre casse
        self.assertEqual([(t["name"], t["n"]) for t in self.b.themes()], [("Vacances", 2)])
        self.assertEqual(self.noms(self.b.photos("vacances 2023")), ["a.jpg", "b.jpg"])
        self.assertEqual(len(self.b.composer("vacances, 1 minute")["photos"]), 2)
        d = {x["dossier"]: x for x in self.b.dossiers()}
        self.assertEqual((d["Corse"]["sans_theme"], d["Noël 2019"]["suggestion"]), (0, "Noël"))
        self.assertFalse(self.index().exists())  # rien sur le disque sans accord
        self.b.classer(self.ids("juillet 2023"), "Noël")
        self.assertEqual(self.b.photos("noël 2023")["total"], 2)

    def test_index_suit_le_disque(self):
        self.b.regler_index(self.source, True)
        self.analyser()
        self.assertTrue(self.index().exists() and self.index("").exists())
        a = self.ids("14/07/2023")
        self.b.classer(a, "Vacances")
        self.b.classer(a, "Été, plage")
        self.b.marquer(a, "favorite", True)
        texte = self.index().read_text("utf-8-sig")
        self.assertIn("a.jpg;2023-07-14 10:00;Été plage, Vacances;oui", texte)
        autre = library.Bibliotheque(self.tmp / "autre_ordinateur")
        autre.ajouter_source(str(self.disque))
        autre.analyser(app.Tache("analyse"))
        self.assertEqual([p["rel"][-5:] for p in autre.photos("vacances", favoris=True)["photos"]], ["a.jpg"])

    def test_modification_dans_excel(self):
        self.b.regler_index(self.source, True)
        self.b.classer(self.ids("corse"), "Vacances")
        self.index().write_bytes("Fichier;Date;Thèmes;Favori\r\na.jpg;14/07/2023;Fête;x\r\n".encode("cp1252"))
        self.b.classer(self.ids("20/07/2023"), "Mer")  # ne doit pas écraser la saisie
        self.assertEqual((self.themes_de("a.jpg"), self.themes_de("b.jpg")), ("Fête", "Vacances, Mer"))
        self.assertIn("a.jpg;2023-07-14 10:00;Fête;oui", self.index().read_text("utf-8-sig"))
        avant = self.index().stat().st_mtime_ns
        self.assertEqual(self.analyser()["index_lus"], 0)
        self.assertEqual(self.index().stat().st_mtime_ns, avant)

    def test_fichier_etranger_respecte(self):
        self.index().write_text("mes notes")
        self.b.regler_index(self.source, True)
        self.assertEqual(self.analyser()["index_refuses"], [str(self.index())])
        self.assertEqual(self.index().read_text(), "mes notes")

    def test_photo_deplacee_garde_son_classement(self):
        i = self.ids("14/07/2023")
        self.b.classer(i, "Vacances")
        album = self.b.creer_album("Léa")
        self.b.album_contenu(album, i)
        (self.disque / "Rangé").mkdir()
        (self.disque / "Corse" / "a.jpg").rename(self.disque / "Rangé" / "renommee.jpg")
        r = self.analyser()
        self.assertEqual((r["deplacees"], r["ajoutees"], r["disparues"]), (1, 0, 0))
        self.assertEqual(self.themes_de("renommee.jpg"), "Vacances")
        self.assertEqual([p["id"] for p in self.b.photos(album=album)["photos"]], i)

    def test_ancienne_base(self):
        with self.b.db() as c:
            c.execute("ALTER TABLE roots DROP COLUMN index_disque")
        b = library.Bibliotheque(self.tmp / "donnees")
        self.assertEqual((b.sources()[0]["index_disque"], b.photos()["total"]), (0, 4))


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


class FausseTele:
    """Appareil DLNA minimal, qui vient chercher la vidéo comme une vraie télé."""

    def __init__(self):
        moi = self
        self.actions, self.video, self.uri = [], None, None

        class R(app.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def repondre(self, corps=b"", code=200):
                self.send_response(code)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def do_GET(self):
                self.repondre(b"""<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
                  <friendlyName>Salon</friendlyName><serviceList><service>
                  <serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
                  <controlURL>/ctl</controlURL></service></serviceList></device></root>""")

            def do_POST(self):
                xml = tele.ET.fromstring(self.rfile.read(int(self.headers["Content-Length"])))
                action = self.headers["SOAPACTION"].strip('"').split("#")[1]
                moi.actions.append(action)
                if action == "SetAVTransportURI":
                    moi.uri = next(x.text for x in xml.iter() if x.tag == "CurrentURI")
                    didl = next(x.text for x in xml.iter() if x.tag == "CurrentURIMetaData")
                    assert moi.uri in [x.text for x in tele.ET.fromstring(didl).iter()]
                if action == "Play" and moi.actions.count("Play") == 1:
                    return self.repondre(code=500)  # « pas encore prête »
                if action == "Play":
                    req = urllib.request.Request(moi.uri, headers={"Range": "bytes=4-"})
                    with tele._reseau.open(req) as f:
                        moi.video = (f.status, f.headers["Content-Range"], f.read())
                self.repondre()
        self.serveur = app.Serveur(("127.0.0.1", 0), R)
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.serveur.server_port}/dmr"

    def fermer(self):
        self.serveur.shutdown()
        self.serveur.server_close()


class Tele(Base):
    def setUp(self):
        super().setUp()
        self.tv = FausseTele()
        self.addCleanup(self.tv.fermer)
        (self.tmp / "exports").mkdir()
        (self.tmp / "exports" / "Été & Noël.mp4").write_bytes(b"0123456789")
        t = tele._decrire(self.tv.url)
        self.assertEqual((t["nom"], t["ip"]), ("Salon", "127.0.0.1"))
        self.id = t["commande"]
        self.appli.teles[self.id] = t

    def test_envoi(self):
        self.appli.envoyer_tele(self.id, "Été & Noël.mp4")
        d = self.appli.diffusion
        self.addCleanup(d.fermer)
        self.assertEqual(self.tv.actions, ["Stop", "SetAVTransportURI", "Play", "Play"])
        self.assertEqual(self.tv.video, (206, "bytes 4-9/10", b"456789"))
        self.appli.post("teles/commande", {"action": "Pause"})
        self.assertEqual(self.tv.actions[-1], "Pause")
        with self.assertRaises(urllib.error.HTTPError):  # sans le jeton
            tele._reseau.open(d.url.replace(d.jeton, "x"))
        d.tele = {**d.tele, "ip": "192.0.2.1"}  # une autre machine
        with self.assertRaises(urllib.error.HTTPError):
            tele._reseau.open(d.url)

    def test_seules_les_videos_creees(self):
        for nom in ("../Disque/Corse/a.jpg", "absente.mp4", None):
            with self.assertRaises(library.Erreur):
                self.appli.envoyer_tele(self.id, nom)

    def test_decouverte_par_ip(self):
        s = tele.socket.socket(tele.socket.AF_INET, tele.socket.SOCK_DGRAM)
        self.addCleanup(s.close)
        try:
            s.bind(("127.0.0.1", 1900))
        except OSError:
            self.skipTest("port 1900 occupé")

        def repondre():
            _, qui = s.recvfrom(2000)
            s.sendto(f"HTTP/1.1 200 OK\r\nLOCATION: {self.tv.url}\r\n\r\n".encode(), qui)
        threading.Thread(target=repondre, daemon=True).start()
        with mock.patch.object(tele, "_adresses_locales", lambda: {"127.0.0.1"}):
            self.assertEqual([t["nom"] for t in tele.chercher("127.0.0.1", 1)], ["Salon"])
        with self.assertRaises(library.Erreur):
            tele.chercher("exemple.fr")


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
