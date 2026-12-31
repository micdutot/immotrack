"""Comprend une demande en français (« été 2023 en Corse, 3 minutes ») et la
traduit en critères de recherche."""
import re
import unicodedata
from datetime import date, timedelta

MOIS = {"janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
        "juillet": 7, "aout": 8, "septembre": 9, "octobre": 10, "novembre": 11,
        "decembre": 12}
NOMS_MOIS = ["", "janvier", "février", "mars", "avril", "mai", "juin", "juillet",
             "août", "septembre", "octobre", "novembre", "décembre"]
# Périodes de l'année : (début, fin) en MM-JJ ; fin < début = passe le 1er janvier.
PERIODES = {"printemps": ("03-01", "05-31", "printemps"),
            "ete": ("06-01", "08-31", "été"),
            "automne": ("09-01", "11-30", "automne"),
            "hiver": ("12-01", "02-29", "hiver"),
            "noel": ("12-20", "12-26", "Noël"),
            "halloween": ("10-31", "10-31", "Halloween")}
FETES = {"noel", "halloween"}  # aussi reconnues dans les noms de dossiers

M = "(" + "|".join(MOIS) + ")"
A = r"((?:19|20)\d\d)"
J = r"(\d{1,2})(?:er)?"
VIDES = set("""a ai ainsi alors annee annees au aux avec beau beaux belle belles ce ces
cet cette chez comme cree creer creez d dans date dates de depuis derniere dernieres dernier
derniers des diapo diaporama diaporamas du duree dure durant elle en entre environ est et
faire fais faut film heure il image images j je jour jours jusqu l la le les leur ma mes minute
minutes moi mois mon montre montrer n nos notre nous on ou par pas pendant photo photos plus
pour pres prise prises pris prochain qu que qui s sa se secondes ses son sont souvenir souvenirs
sur ta tes ton tous tout toute toutes un une uniquement seulement video voir voudrais veux vos
votre y""".split())


# Mot présent dans le chemin de la photo (alias p) ou dans l'un de ses thèmes.
MOT_OU_THEME = ("(p.search LIKE ? OR p.id IN (SELECT pt.photo_id FROM photo_themes pt "
                "JOIN themes t ON t.id=pt.theme_id WHERE t.search LIKE ?))")


def normaliser(texte):
    t = unicodedata.normalize("NFD", texte.lower().replace("œ", "oe"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def index_mots(texte):
    """Texte cherchable : « mot mot mot » avec une espace devant chaque mot."""
    return " " + " ".join(re.findall(r"[a-z]+|\d+", normaliser(texte))) + " "


def _mmjj(mois, jour):
    return f"{int(mois):02d}-{int(jour):02d}"


def _jour(mmjj):
    m, j = map(int, mmjj.split("-"))
    return f"{'1er' if j == 1 else j} {NOMS_MOIS[m]}"


class Demande:
    def __init__(self, texte="", aujourdhui=None):
        self.auj = aujourdhui or date.today()
        self.fenetres = []     # (debut MM-JJ, fin MM-JJ, libellé, mot de fête ou None)
        self.annees = []       # années retenues
        self.intervalles = []  # (AAAA-MM-JJ, AAAA-MM-JJ) inclus
        self.favoris = False
        self.nombre = self.duree = self.par_photo = None
        self.ordre = "chrono"
        self.mots = []
        self._t = re.sub(r"[’'\"«»():;!?]", " ", normaliser(texte))
        self._lire()

    def _prendre(self, motif):
        """Renvoie les groupes de la première occurrence et l'efface du texte."""
        m = re.search(r"\b" + motif + r"(?![\w])", self._t)
        if m:
            self._t = self._t[:m.start()] + " , " + self._t[m.end():]
        return m

    def _plage(self, y1, m1, j1, y2, m2, j2):
        a, b = f"{int(y1):04d}-{_mmjj(m1, j1)}", f"{int(y2):04d}-{_mmjj(m2, j2)}"
        self.intervalles.append((min(a, b), max(a, b)))

    def _fenetre(self, m1, j1, m2, j2, libelle=None):
        a, b = _mmjj(m1, j1), _mmjj(m2, j2)
        self.fenetres.append((a, b, libelle or f"du {_jour(a)} au {_jour(b)}", None))

    def _lire(self):
        p, auj = self._prendre, self.auj
        nb = lambda s: float(s.replace(",", "."))
        # Durées et quantités
        if m := p(r"(\d+(?:[.,]\d+)?)\s*(?:s|sec|secondes?)\s*(?:par|/|chaque)\s*(?:photo|image)s?"):
            self.par_photo = nb(m[1])
        if m := p(r"(\d+)\s*(?:min|mn|minutes?)\s*(?:et\s*)?(\d+)\s*(?:s|sec|secondes?)?"):
            self.duree = int(m[1]) * 60 + int(m[2])
        elif m := p(r"(\d+(?:[.,]\d+)?|une)\s*(minutes?|min|mn|secondes?|sec|s|heures?|h)"):
            facteur = {"m": 60, "s": 1, "h": 3600}[m[2][0]]
            self.duree = (1 if m[1] == "une" else nb(m[1])) * facteur
        if m := p(r"(?!(?:19|20)\d\d\b)(\d+)\s*(?:(?:meilleure?s?|belles?|plus|favorites?)\s+)*(?:photos?|images?)"):
            self.nombre = int(m[1])
            if "favorite" in m[0] or "meilleur" in m[0]:
                self.favoris = True
        if p(r"(?:au hasard|aleatoires?|melangees?|en desordre)"):
            self.ordre = "hasard"
        while p(r"(?:favorites?|favoris?|preferee?s?|coups? de coeur|meilleure?s?)"):
            self.favoris = True

        # Dates relatives
        if m := p(r"(\d+)\s*(?:dernier|derniere)s?\s*(jours?|semaines?|mois|ans?|annees?)"):
            n = int(m[1]) * {"j": 1, "s": 7, "m": 30.44, "a": 365.25}[m[2][0]]
            debut = auj - timedelta(days=min(int(n), 40000))
            self.intervalles.append((debut.isoformat(), auj.isoformat()))
        if p(r"semaine (?:derniere|passee)"):
            self.intervalles.append(((auj - timedelta(days=7)).isoformat(), auj.isoformat()))
        if p(r"mois (?:dernier|passe)"):
            fin = auj.replace(day=1) - timedelta(days=1)
            self._plage(fin.year, fin.month, 1, fin.year, fin.month, fin.day)
        if p(r"ce mois(?:[ -]ci)?"):
            self._plage(auj.year, auj.month, 1, auj.year, auj.month, 31)
        if p(r"(?:an|annee) (?:derniere?|passee?)"):
            self.annees.append(auj.year - 1)
        if p(r"cette annee"):
            self.annees.append(auj.year)
        mot = r"(" + "|".join([*PERIODES, *MOIS]) + ")"
        if m := p(mot + r" (?:dernier|passe)"):
            self._ajouter_periode(m[1])
            self.annees.append(auj.year - (self.fenetres[-1][0] > auj.strftime("%m-%d")))
        if m := p(r"cet(?:te)? " + mot):
            self._ajouter_periode(m[1])
            self.annees.append(auj.year)

        # Dates explicites, de la plus précise à la plus vague
        while m := p(A + r"-(\d\d)-(\d\d)"):
            self._plage(m[1], m[2], m[3], m[1], m[2], m[3])
        while m := p(r"(\d{1,2})[/.](\d{1,2})[/.]" + A):
            self._plage(m[3], m[2], m[1], m[3], m[2], m[1])
        if m := p(f"{J} {M} {A} (?:a|au|et) (?:le )?{J} {M} {A}"):
            self._plage(m[3], MOIS[m[2]], m[1], m[6], MOIS[m[5]], m[4])
        if m := p(f"{M} {A} (?:a|au|et|jusqu a|jusqu en) {M} {A}"):
            self._plage(m[2], MOIS[m[1]], 1, m[4], MOIS[m[3]], 31)
        if m := p(f"du {J}(?: {M})? au {J} {M}"):
            self._fenetre(MOIS[m[2] or m[4]], m[1], MOIS[m[4]], m[3])
        while m := p(f"{J} {M}"):
            self._fenetre(MOIS[m[2]], m[1], MOIS[m[2]], m[1],
                          _jour(_mmjj(MOIS[m[2]], m[1])))
        if m := p(f"(?:de|d|entre) {M} (?:a|au|et) {M}"):
            self._fenetre(MOIS[m[1]], 1, MOIS[m[2]], 31, f"{NOMS_MOIS[MOIS[m[1]]]} à "
                          f"{NOMS_MOIS[MOIS[m[2]]]}")
        while m := p(mot):
            self._ajouter_periode(m[1])

        # Années
        if m := (p(f"(?:de |entre )?{A} ?(?:a|au|-|jusqu a|jusqu en) ?{A}") or p(f"entre {A} et {A}")):
            a, b = sorted((int(m[1]), int(m[2])))
            self.annees += range(a, b + 1)
        if m := p(r"annees (?:(19|20))?(\d)0"):
            siecle = int(m[1]) if m[1] else (20 if int(m[2]) < 3 else 19)
            debut = siecle * 100 + int(m[2]) * 10
            self.annees += range(debut, debut + 10)
        if m := p(f"(?:depuis|a partir de) {A}"):
            self.annees += range(int(m[1]), max(auj.year, int(m[1])) + 1)
        if m := p(f"apres {A}"):
            self.annees += range(int(m[1]) + 1, max(auj.year, int(m[1]) + 1) + 1)
        if m := p(f"avant {A}"):
            self.annees += range(1900, max(int(m[1]), 1901))
        while m := p(A):
            self.annees.append(int(m[1]))
        self.annees = sorted(set(self.annees))

        for mot in re.findall(r"[a-z]+|\d+", self._t):
            if mot in VIDES or (len(mot) < 2):
                continue
            if len(mot) > 3 and mot[-1] in "sx":
                mot = mot[:-1]
            if mot not in self.mots:
                self.mots.append(mot)

    def _ajouter_periode(self, mot):
        if mot in MOIS:
            self._fenetre(MOIS[mot], 1, MOIS[mot], 31, NOMS_MOIS[MOIS[mot]])
        else:
            a, b, nom = PERIODES[mot]
            self.fenetres.append((a, b, nom, mot if mot in FETES else None))

    # -- traduction SQL -------------------------------------------------
    def sql_dates(self):
        """(condition, paramètres) sur la table photos, ou (None, [])."""
        ou, args = [], []
        for a, b in self.intervalles:
            ou.append("taken BETWEEN ? AND ?")
            args += [a, b + " 99"]
        for a, b, _, fete in self.fenetres:
            if self.annees:
                for y in self.annees:
                    ou.append("taken BETWEEN ? AND ?")
                    args += [f"{y}-{a}", f"{y + (b < a)}-{b} 99"]
                if fete:  # dossier « Noël 2019 » aux dates imprécises
                    ou.append(f"({MOT_OU_THEME} AND substr(taken,1,4) IN (%s))"
                              % ",".join("?" * len(self.annees)))
                    args += [f"% {fete}%"] * 2 + [*map(str, self.annees)]
            else:
                lien = "OR" if b < a else "AND"
                ou.append(f"(substr(taken,6,5) >= ? {lien} substr(taken,6,5) <= ?)")
                args += [a, b]
                if fete:
                    ou.append(MOT_OU_THEME)
                    args += [f"% {fete}%"] * 2
        if self.annees and not self.fenetres:
            ou.append("substr(taken,1,4) IN (%s)" % ",".join("?" * len(self.annees)))
            args += map(str, self.annees)
        return ("(" + " OR ".join(ou) + ")" if ou else None), args

    def resume(self):
        """Ce qui a été compris, pour l'afficher à l'utilisateur."""
        r = []
        for a, b in self.intervalles:
            f = lambda d: "/".join(reversed(d.split("-")))
            r.append(f(a) if a == b else f"du {f(a)} au {f(b)}")
        r += [f[2] for f in self.fenetres]
        ys = self.annees
        if len(ys) > 2 and ys[-1] - ys[0] == len(ys) - 1:
            r.append(f"avant {ys[-1] + 1}" if ys[0] == 1900 else f"{ys[0]} à {ys[-1]}")
        else:
            r += map(str, ys)
        if self.favoris:
            r.append("favoris")
        if self.nombre:
            r.append(f"{self.nombre} photos")
        if self.duree:
            mn, s = divmod(int(self.duree), 60)
            r.append(" ".join(x for x in (f"{mn} min" if mn else "", f"{s} s" if s else "") if x))
        if self.par_photo:
            r.append(f"{self.par_photo:g} s par photo")
        if self.ordre == "hasard":
            r.append("ordre aléatoire")
        return r
