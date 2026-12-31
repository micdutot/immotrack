# Photothèque

Retrouver, trier et projeter les photos rangées sur vos disques durs. L'application tourne sur votre
ordinateur et s'affiche dans votre navigateur. Aucune photo n'est envoyée sur Internet.

## Démarrer

Il faut [Python](https://www.python.org/downloads/) 3.10 ou plus récent. Sous Windows, cochez
« Add Python to PATH » pendant l'installation.

| Système | Lancement |
|---|---|
| Windows | double-clic sur `lancer.bat` |
| macOS | double-clic sur `lancer.command` (la première fois : clic droit, puis Ouvrir) |
| Linux | `./lancer.command` |

Le premier lancement installe les composants nécessaires et demande une connexion Internet. Ensuite,
l'application fonctionne hors ligne. Laissez la fenêtre noire ouverte ; fermez-la pour quitter.

## Ce qu'elle fait

- **Disques** : ajoutez un dossier ou un disque entier. Un disque débranché garde ses favoris, ses
  thèmes et ses albums ; s'il change de lettre ou de nom, utilisez « Changer l'emplacement ».
- **Photos** : classement par mois, recherche (« été 2023 », « Corse », « Noël »), favoris, photos masquées.
- **Thèmes** : classez des dossiers entiers ou des photos (Vacances, Famille…). Des thèmes sont proposés
  d'après le nom ou les dates des dossiers ; rien n'est appliqué sans votre accord. Un thème s'utilise dans
  la recherche et dans les demandes de diaporama.
- **Index sur le disque** (option, dans Disques) : un fichier `index-photos.csv` par dossier, voir plus bas.
- **Albums** : regroupez des photos sans déplacer les fichiers.
- **Doublons** : liste les fichiers strictement identiques. La suppression reste à votre charge.
- **Diaporamas** : décrivez ce que vous voulez, ajustez, puis lancez en plein écran ou créez une vidéo MP4,
  avec musique si vous le souhaitez. Les vidéos vont dans le dossier `Diaporamas` de votre dossier personnel.

Exemples de demandes : « Été 2023 en Corse, 3 minutes », « Noël, toutes les années »,
« 40 photos favorites au hasard », « du 3 au 12 août 2022, 4 secondes par photo », « depuis 2020, Léa ».

## Sur une télé (Samsung ou autre)

- **Par le réseau** : créez la vidéo MP4, puis « Envoyer à la télé ». La télé et l'ordinateur doivent être
  sur le même réseau. La première fois, autorisez Python sur les réseaux privés dans le pare-feu Windows,
  et acceptez la demande affichée sur la télé. L'application doit rester ouverte pendant la lecture.
- **Par clé USB** : copiez la vidéo MP4 sur une clé et branchez-la sur la télé.
- **Par recopie d'écran** : touches Windows + K, choisissez la télé, puis « Lire » dans l'application.

Pendant l'envoi, seule la télé choisie peut lire cette vidéo ; le reste de la photothèque n'est jamais
accessible depuis le réseau.

## Limites

- La recherche porte sur les dates et sur les noms (dossiers, fichiers, thèmes, albums, appareil), pas sur le
  contenu des images : « plage » ne trouve que ce qui est nommé ainsi.
- Formats lus : JPEG, PNG, WebP, GIF, BMP, TIFF, HEIC. Ni les fichiers RAW ni les vidéos.
- Sans date dans la photo, la date vient du nom du fichier, puis du dossier, puis du fichier lui-même.

## L'index dans chaque dossier

Une fois l'option activée pour un disque, chaque dossier contenant des photos reçoit `index-photos.csv` :

    Fichier;Date;Thèmes;Favori
    IMG_0001.jpg;2023-07-14 10:00;Famille, Vacances;oui

- L'application le met à jour à chaque changement. Vous pouvez aussi modifier « Thèmes » et « Favori »
  dans Excel ; cliquez ensuite sur « Chercher les nouvelles photos » pour que ce soit pris en compte.
- Le classement suit le disque : sur un autre ordinateur, il est relu à l'ajout du dossier.
- Vous pouvez déplacer ou renommer des dossiers dans l'explorateur : après une nouvelle analyse, les photos
  gardent thèmes, favoris et albums.
- Un fichier du même nom créé par un autre logiciel n'est jamais remplacé.

## Données

L'index, les favoris, les albums et les vignettes sont dans le dossier `.phototheque` de votre dossier
personnel. Les photos sont seulement lues ; seuls les
fichiers `index-photos.csv` sont écrits à côté d'elles, si vous activez l'option.

Tests : `python -m unittest discover -s tests`
