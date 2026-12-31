"""Thèmes des photos, et fichiers index gardés sur le disque (un par dossier)."""
import csv
import io
import os
import re
import unicodedata

from requetes import index_mots

INDEX = "index-photos.csv"
ENTETE = ["Fichier", "Date", "Thèmes", "Favori"]

# Mots reconnus dans les noms de dossiers, du plus précis au plus général.
SUGGESTIONS = [
    ("Mariage", "mariage noces"), ("Anniversaire", "anniversaire anniv"),
    ("Naissance", "naissance maternite bapteme"),
    ("Noël", "noel"), ("Fêtes", "fete halloween reveillon carnaval paques nouvel"),
    ("École", "ecole classe college lycee kermesse"),
    ("Randonnée", "rando randonnee trek"),
    ("Sport", "sport foot football match tennis velo judo natation course"),
    ("Animaux", "chat chien animaux animal cheval zoo"),
    ("Jardin", "jardin fleur potager"), ("Maison", "maison travaux appartement chantier"),
    ("Vacances", "vacance voyage sejour camping plage mer ski montagne croisiere weekend "
                 "roadtrip location"),
    ("Famille", "famille cousin papi mamie grand"),
]


def nettoyer(nom):
    """Nom de thème sans les séparateurs utilisés dans l'index."""
    return re.sub(r"\s+", " ", re.sub(r"[,;\r\n\t]", " ", nom or "")).strip()[:60]


def suggerer(dossier, debut, fin, n):
    """Thème probable d'un dossier : d'après son nom, sinon ses dates. Ou None."""
    for partie in reversed(re.split(r"[\\/]", dossier)):
        mots = {m[:-1] if len(m) > 3 and m[-1] == "s" else m for m in index_mots(partie).split()}
        for theme, cles in SUGGESTIONS:
            if mots & set(cles.split()):
                return theme
    # Quelques jours à quelques semaines de photos en plein été.
    if debut and n >= 15 and debut[:4] == fin[:4] and {debut[5:7], fin[5:7]} <= {"07", "08"} \
            and debut[:10] != fin[:10] and (int(fin[5:7]) - int(debut[5:7])) * 31 \
            + int(fin[8:10]) - int(debut[8:10]) <= 31:
        return "Vacances"
    return None


def cle(nom):
    return unicodedata.normalize("NFC", nom)


def empreinte(chemin):
    try:
        s = os.stat(chemin)
        return f"{s.st_size}-{s.st_mtime_ns}"
    except OSError:
        return None


def lire_index(chemin):
    """{fichier: (thèmes, favori)}, ou None si ce n'est pas un de nos index."""
    with open(chemin, "rb") as f:
        brut = f.read(50_000_000)
    try:
        texte = brut.decode("utf-8-sig")
    except UnicodeDecodeError:  # réenregistré par Excel
        texte = brut.decode("cp1252", "replace")
    lignes = csv.reader(io.StringIO(texte, newline=""),
                        delimiter=";" if ";" in texte.split("\n", 1)[0] else ",")
    entete = [index_mots(c).strip() for c in next(lignes, [])]
    if "fichier" not in entete or "theme" not in [e.rstrip("s") for e in entete]:
        return None
    i_nom = entete.index("fichier")
    i_themes = next(i for i, e in enumerate(entete) if e in ("theme", "themes"))
    i_fav = entete.index("favori") if "favori" in entete else None
    resultat = {}
    for ligne in lignes:
        case = lambda i: ligne[i].strip() if i is not None and i < len(ligne) else ""
        if case(i_nom):
            noms = [t for t in map(nettoyer, re.split(r"[,;]", case(i_themes))) if t]
            resultat[cle(case(i_nom))] = (noms, case(i_fav).lower() in ("oui", "x", "1", "vrai"))
    return resultat


def texte_index(lignes):
    s = io.StringIO(newline="")
    w = csv.writer(s, delimiter=";", lineterminator="\r\n")
    w.writerow(ENTETE)
    w.writerows(lignes)
    return s.getvalue().encode("utf-8-sig")  # la marque initiale fait lire les accents à Excel


def ecrire_index(chemin, lignes):
    """Écrit l'index s'il a changé. Lève FileExistsError si le fichier n'est pas à nous."""
    donnees = texte_index(lignes)
    if os.path.exists(chemin):
        with open(chemin, "rb") as f:
            if f.read(len(donnees) + 1) == donnees:
                return
        if lire_index(chemin) is None:
            raise FileExistsError(chemin)
    tmp = chemin + ".tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(donnees)
        os.replace(tmp, chemin)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
