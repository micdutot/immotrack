"""Export d'un diaporama en vidéo MP4 : images calculées ici, encodées par ffmpeg."""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from library import Erreur, charger
from requetes import NOMS_MOIS

IPS = 25
ZOOM = 1.10


def trouver_ffmpeg():
    if f := shutil.which("ffmpeg"):
        return f
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        raise Erreur("ffmpeg est introuvable : installez-le pour exporter en vidéo.") from None


def date_lisible(taken):
    a, m, j = taken[:10].split("-")
    return f"{'1er' if int(j) == 1 else int(j)} {NOMS_MOIS[int(m)]} {a}"


def police(taille):
    for nom in ("arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf", "DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(nom, taille)
        except OSError:
            pass
    return ImageFont.load_default(taille)


def composer_image(chemin, taille):
    """Photo entière sur un fond flou tiré d'elle-même."""
    L, H = taille
    photo = charger(chemin, max(L, H))
    ech = min(L / photo.width, H / photo.height)
    dim = (max(1, round(photo.width * ech)), max(1, round(photo.height * ech)))
    if dim != photo.size:
        photo = photo.resize(dim, Image.Resampling.LANCZOS)
    if dim[0] >= L - 2 and dim[1] >= H - 2:
        return photo.resize(taille)
    petit = photo.resize((160, 90), box=_recadrer(photo.size, 16 / 9))
    fond = petit.filter(ImageFilter.GaussianBlur(6)).resize(taille, Image.Resampling.BICUBIC)
    fond = ImageEnhance.Brightness(fond).enhance(0.45)
    fond.paste(photo, ((L - dim[0]) // 2, (H - dim[1]) // 2))
    return fond


def _recadrer(taille, ratio):
    w, h = taille
    if w / h > ratio:
        x = (w - h * ratio) / 2
        return (x, 0, w - x, h)
    y = (h - w / ratio) / 2
    return (0, y, w, h - y)


def carton(titre, taille):
    L, H = taille
    im = Image.new("RGB", taille, (18, 20, 22))
    d = ImageDraw.Draw(im)
    corps = H // 11
    while corps > 12 and d.textlength(titre, font=police(corps)) > L * 0.86:
        corps -= 2
    d.text((L / 2, H / 2), titre, font=police(corps), fill=(242, 240, 235), anchor="mm")
    return im


class Vue:
    """Une photo prête à être dessinée à n'importe quel instant (0 à 1)."""

    def __init__(self, image, taille, zoom, sens, legende=None):
        self.taille, self.zoom, self.sens = taille, zoom, sens
        self.image, self.legende = image, None
        if legende:
            L, H = taille
            f = police(H // 30)
            calque = Image.new("RGBA", taille, (0, 0, 0, 0))
            d = ImageDraw.Draw(calque)
            pos = (L - H // 24, H - H // 24)
            d.text(pos, legende, font=f, fill=(0, 0, 0, 190), anchor="rs")
            calque = calque.filter(ImageFilter.GaussianBlur(H // 300 + 1))
            ImageDraw.Draw(calque).text(pos, legende, font=f, fill=(255, 255, 255, 235), anchor="rs")
            boite = calque.getbbox()
            self.legende = (calque.crop(boite), boite[:2])
        self.fixe = None if zoom else self._finir(image)

    def _finir(self, im):
        if self.legende:
            im = im.copy() if im is self.image else im
            im.paste(self.legende[0], self.legende[1], self.legende[0])
        return im

    def a(self, t):
        if self.fixe:
            return self.fixe
        t = t if self.sens else 1 - t
        z = 1 + (ZOOM - 1) * t
        W, H = self.image.size
        w, h = W / z, H / z
        x, y = (W - w) / 2, (H - h) / 2
        return self._finir(self.image.resize(self.taille, Image.Resampling.BILINEAR,
                                             box=(x, y, x + w, y + h)))


def nom_fichier(titre, dossier):
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", titre).strip(" .")[:80] or "Diaporama"
    n, chemin = 1, Path(dossier) / f"{base}.mp4"
    while chemin.exists():
        n += 1
        chemin = Path(dossier) / f"{base} ({n}).mp4"
    return chemin


def exporter(photos, titre, reglages, dossier, tache):
    """Écrit la vidéo et renvoie son chemin. `photos` : dicts avec root, rel, taken."""
    ffmpeg = trouver_ffmpeg()
    presentes = [p for p in photos if os.path.exists(os.path.join(p["root"], p["rel"]))]
    if not presentes:
        raise Erreur("Aucune photo accessible : le disque est-il branché ?")
    H = 720 if reglages.get("hauteur") == 720 else 1080
    taille = (H * 16 // 9, H)
    effet = reglages.get("effet", "zoom")
    par_photo = min(max(float(reglages.get("par_photo") or 5), 1.5), 60)
    n_fondu = 0 if effet == "aucun" else round(min(1.0, par_photo / 3) * IPS)
    n_photo = round(par_photo * IPS)

    grand = tuple(round(x * ZOOM / 2) * 2 for x in taille) if effet == "zoom" else taille
    vues = [("titre", None)] if reglages.get("carton") and titre else []
    vues += [("photo", p) for p in presentes]
    total = len(vues) * n_photo
    duree = total / IPS
    tache.total, tache.fait = total, 0

    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    sortie = nom_fichier(titre, dossier)
    partiel = sortie.with_name(sortie.stem + ".partiel.mp4")
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{taille[0]}x{taille[1]}", "-r", str(IPS), "-i", "-"]
    musique = reglages.get("musique")
    if musique:
        if not os.path.isfile(musique):
            raise Erreur("Le fichier de musique est introuvable.")
        cmd += ["-stream_loop", "-1", "-i", musique, "-map", "0:v:0", "-map", "1:a:0",
                "-af", f"afade=t=out:st={max(0, duree - 3):.2f}:d=3", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-t", f"{duree:.3f}", "-movflags", "+faststart", str(partiel)]

    ignorees = 0

    def preparer(i):
        nonlocal ignorees
        genre, p = vues[i]
        if genre == "titre":
            return Vue(carton(titre, taille), taille, False, True)
        try:
            im = composer_image(os.path.join(p["root"], p["rel"]), grand)
        except Exception:  # photo abîmée : un écran noir plutôt qu'un export perdu
            ignorees += 1
            return Vue(Image.new("RGB", taille), taille, False, True)
        return Vue(im, taille, effet == "zoom", i % 2 == 0,
                   date_lisible(p["taken"]) if reglages.get("dates") else None)

    with tempfile.TemporaryFile() as journal:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=journal)
        try:
            # Chaque vue reste visible pendant le fondu vers la suivante.
            vie = n_photo + n_fondu
            precedente = None
            for i in range(len(vues)):
                vue = preparer(i)
                tache.message = f"Photo {i + 1} sur {len(vues)}"
                fige = None
                for k in range(n_photo):
                    tache.verifier()
                    if precedente and k < n_fondu:
                        im = Image.blend(precedente.a((n_photo + k) / vie), vue.a(k / vie),
                                         (k + 1) / (n_fondu + 1))
                        donnees = im.tobytes()
                    elif vue.fixe:
                        donnees = fige = fige or vue.fixe.tobytes()
                    else:
                        donnees = vue.a(k / vie).tobytes()
                    proc.stdin.write(donnees)
                    tache.fait += 1
                precedente = vue
            proc.stdin.close()
            proc.wait()
            echec = proc.returncode != 0
        except (BrokenPipeError, OSError):
            echec = True
            proc.kill()
            proc.wait()
        except BaseException:
            proc.kill()
            proc.wait()
            try:
                proc.stdin.close()
            except OSError:
                pass
            partiel.unlink(missing_ok=True)
            raise
        if echec:
            partiel.unlink(missing_ok=True)
            journal.seek(0)
            detail = journal.read().decode("utf-8", "replace").strip().splitlines()
            raise Erreur("L'export a échoué : " + (detail[-1] if detail else "erreur ffmpeg"))
    os.replace(partiel, sortie)
    return {"fichier": str(sortie), "ignorees": ignorees + len(photos) - len(presentes)}
