"""Envoi d'une vidéo vers une télé du réseau domestique (DLNA / UPnP AVTransport).

La télé vient chercher elle-même la vidéo : un petit serveur, distinct de l'interface,
lui donne accès à ce seul fichier, à une adresse secrète et depuis sa seule adresse IP."""
import os
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urljoin, urlsplit
from xml.sax.saxutils import escape

from library import Erreur

AVT = "urn:schemas-upnp-org:service:AVTransport:1"
DLNA = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"
RECHERCHE = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
             f"MX: 2\r\nST: {AVT}\r\n\r\n").encode()
_reseau = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _adresses_locales():
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        infos = []
    return {i[4][0] for i in infos if not i[4][0].startswith("127.")} or {""}


def _decrire(url):
    """Nom et adresse de commande d'un appareil, ou None s'il ne lit pas de vidéos."""
    try:
        with _reseau.open(url, timeout=4) as r:
            racine = ET.fromstring(r.read(1_000_000))
    except (OSError, ValueError, ET.ParseError):
        return None
    texte = lambda e, nom: next((x.text or "" for x in e.iter() if x.tag.endswith("}" + nom)), "")
    for service in racine.iter():
        if service.tag.endswith("}service") and ":AVTransport:" in texte(service, "serviceType"):
            commande = urljoin(texte(racine, "URLBase") or url, texte(service, "controlURL"))
            hote = urlsplit(url).hostname
            if urlsplit(commande).hostname != hote:
                return None
            return {"nom": texte(racine, "friendlyName") or hote, "ip": hote, "commande": commande}
    return None


def chercher(ip="", attente=3.5):
    """Télés du réseau. Avec `ip`, interroge directement cet appareil."""
    if ip and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", ip):
        raise Erreur("Adresse IP attendue, par exemple 192.168.1.25.")
    prises, urls = [], {f"http://{ip}:9197/dmr"} if ip else set()  # adresse usuelle des Samsung
    for locale in _adresses_locales():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((locale, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            for _ in range(2):  # UDP : un envoi peut se perdre
                s.sendto(RECHERCHE, (ip or "239.255.255.250", 1900))
            s.settimeout(0.2)
            prises.append(s)
        except OSError:
            s.close()
    fin = time.monotonic() + attente
    while prises and time.monotonic() < fin:
        for s in prises:
            try:
                donnees, (source, _) = s.recvfrom(8192)
            except OSError:
                continue
            m = re.search(rb"^location:\s*(http://\S+)", donnees, re.I | re.M)
            if m and urlsplit(m[1].decode("latin1")).hostname == source:
                urls.add(m[1].decode("latin1"))
    for s in prises:
        s.close()
    trouvees = {}
    for t in filter(None, map(_decrire, sorted(urls)[:30])):
        trouvees[t["commande"]] = t
    return sorted(trouvees.values(), key=lambda t: t["nom"].lower())


def _commander(tele, action, arguments="", delai=10):
    corps = ('<?xml version="1.0" encoding="utf-8"?>'
             '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
             's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
             f'<u:{action} xmlns:u="{AVT}"><InstanceID>0</InstanceID>{arguments}</u:{action}>'
             '</s:Body></s:Envelope>').encode()
    with _reseau.open(urllib.request.Request(tele["commande"], corps, {
            "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{AVT}#{action}"'}),
            timeout=delai) as r:
        r.read(1_000_000)


class Diffusion:
    """La vidéo en cours d'envoi vers une télé."""

    def __init__(self, tele, fichier, titre):
        self.tele, self.fichier = tele, fichier
        self.jeton = secrets.token_urlsafe(16)
        self.demandee = threading.Event()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((tele["ip"], 9))  # n'envoie rien : révèle notre adresse vue de la télé
            locale = s.getsockname()[0]
        self.serveur = ThreadingHTTPServer((locale, 0), self._gestionnaire())
        self.serveur.daemon_threads = True
        threading.Thread(target=self.serveur.serve_forever, daemon=True).start()
        self.url = f"http://{locale}:{self.serveur.server_port}/{self.jeton}/diaporama.mp4"
        try:
            self._demarrer(titre)
        except BaseException:
            self.fermer()
            raise

    def _demarrer(self, titre):
        didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" '
                'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                '<item id="1" parentID="0" restricted="1">'
                f'<dc:title>{escape(titre)}</dc:title><upnp:class>object.item.videoItem</upnp:class>'
                f'<res protocolInfo="http-get:*:video/mp4:{DLNA}" '
                f'size="{os.path.getsize(self.fichier)}">{self.url}</res></item></DIDL-Lite>')
        try:
            try:
                _commander(self.tele, "Stop", delai=5)
            except urllib.error.HTTPError:
                pass  # rien n'était en lecture
            # Délai long : la télé peut demander une autorisation à l'écran.
            _commander(self.tele, "SetAVTransportURI", f"<CurrentURI>{self.url}</CurrentURI>"
                       f"<CurrentURIMetaData>{escape(didl)}</CurrentURIMetaData>", delai=40)
            for essai in range(5):
                try:
                    _commander(self.tele, "Play", "<Speed>1</Speed>")
                    break
                except urllib.error.HTTPError:  # vidéo pas encore chargée
                    if essai == 4:
                        raise
                    time.sleep(1)
        except urllib.error.HTTPError:
            raise Erreur("La télé a refusé la vidéo. Acceptez la demande d'autorisation "
                         "affichée à l'écran, puis réessayez.") from None
        except OSError:
            raise Erreur("La télé ne répond pas. Vérifiez qu'elle est allumée et acceptez "
                         "la demande affichée à l'écran.") from None
        if not self.demandee.wait(12):
            raise Erreur("La télé n'arrive pas à joindre l'ordinateur. Dans le pare-feu Windows, "
                         "autorisez Python sur les réseaux privés, puis réessayez.")

    def commander(self, action):
        if action not in ("Play", "Pause", "Stop"):
            raise Erreur("Commande inconnue.")
        try:
            _commander(self.tele, action, "<Speed>1</Speed>" if action == "Play" else "")
        except OSError:
            raise Erreur("La télé n'a pas accepté la commande. Utilisez sa télécommande.") from None

    def fermer(self):
        self.serveur.shutdown()
        self.serveur.server_close()

    def _gestionnaire(diffusion):
        class Requete(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 120

            def log_message(self, *a):
                pass

            def _refuser(self, code):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_HEAD(self):
                self._servir(False)

            def do_GET(self):
                self._servir(True)

            def _servir(self, corps):
                if (self.client_address[0] != diffusion.tele["ip"]
                        or self.path != f"/{diffusion.jeton}/diaporama.mp4"):
                    return self._refuser(404)
                diffusion.demandee.set()
                try:
                    with open(diffusion.fichier, "rb") as f:
                        self._envoyer(f, corps)
                except FileNotFoundError:
                    self._refuser(404)
                except OSError:  # la télé coupe et reprend souvent la connexion
                    self.close_connection = True

            def _envoyer(self, f, corps):
                total = os.fstat(f.fileno()).st_size
                debut, fin, code = 0, total - 1, 200
                m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
                if m and (m[1] or m[2]):
                    code = 206
                    if m[1]:
                        debut, fin = int(m[1]), min(int(m[2] or fin), fin)
                    else:
                        debut = max(0, total - int(m[2]))
                    if debut > fin:
                        return self._refuser(416)
                self.send_response(code)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(fin - debut + 1))
                self.send_header("Accept-Ranges", "bytes")
                if code == 206:
                    self.send_header("Content-Range", f"bytes {debut}-{fin}/{total}")
                self.send_header("transferMode.dlna.org", "Streaming")
                self.send_header("contentFeatures.dlna.org", DLNA)
                self.end_headers()
                f.seek(debut)
                reste = fin - debut + 1
                while corps and reste and (bloc := f.read(min(reste, 1 << 18))):
                    self.wfile.write(bloc)
                    reste -= len(bloc)
        return Requete
