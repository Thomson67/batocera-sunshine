# Batocera Sunshine

[English quick start](#english-quick-start)

Diffuse EmulationStation et tes jeux vers Moonlight sur un autre PC, même quand un switch HDMI déconnecte le vidéoprojecteur. Le service `SUNSHINE` crée un écran virtuel **1920 × 1080 à 60 Hz** avec labwc. Sunshine capture cet écran via Wayland et utilise l’encodage matériel AMD VA-API.

Projet communautaire indépendant de [Batocera](https://batocera.org/) et de [Sunshine](https://github.com/SunshineStream/Sunshine). Le service d’origine a fonctionné sur une Radeon RX 9070 XT. Le nouvel installateur v4 a été testé en simulation. La validation sur machine réelle reste à faire.

## Installation en une commande

Sur **Batocera x86_64 43/44, Wayland avec labwc et GPU AMD**, attends que le menu d’EmulationStation soit chargé. Connecte-toi en SSH en root, puis colle cette ligne. Si tu migres depuis la v3, quitte d’abord la session Moonlight.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/main/install.sh -o "$f" && bash "$f" && rm -f "$f"
```

La même commande installe le service sur un deuxième PC ou migre la v3 sur le premier. Aucun clonage Git, transfert d’AppImage ou redémarrage du PC n’est nécessaire. Le service démarre en arrière-plan et se relancera avec Batocera.

1. Consulte `/userdata/system/services/SUNSHINE status`. Le PID indique que le processus est lancé. L’écran virtuel et le serveur web peuvent encore être en préparation.
2. Sur Windows, ouvre `https://IP-DE-BATOCERA:47990` en remplaçant `IP-DE-BATOCERA` par l’adresse de ce PC. Sur une installation neuve, crée tes identifiants Sunshine.
3. Dans [Moonlight](https://moonlight-stream.org/), sélectionne ce PC ou ajoute son IP. Saisis le PIN dans Sunshine, puis ouvre **Desktop**. Utilise **Ctrl + Alt + Maj + X** pour basculer entre fenêtre et plein écran dans Moonlight sur PC.

Sur un nouveau PC, crée un nouvel appairage. Sur le même PC, l’installateur conserve `sunshine.conf` ainsi que le dossier des identifiants, certificats et appairages Moonlight. Il n’envoie aucun de ces fichiers à GitHub.

## Mises à jour

**Activées par défaut à la première installation.** Au démarrage du service, une vérification a lieu si la dernière tentative remonte à au moins 24 h. Le service récupère l’intégration depuis `main` et la dernière AppImage stable officielle de Sunshine. Il prépare les changements avant de lancer Sunshine. Un échec de téléchargement ou de validation laisse la version locale disponible. Sur une machine qui reste allumée, la prochaine vérification automatique attend le prochain démarrage du service.

| Action | Commande SSH |
| --- | --- |
| Afficher les versions, le PID et le réglage automatique | `/userdata/system/services/SUNSHINE status` |
| Chercher les mises à jour sans les installer | `/userdata/system/services/SUNSHINE check` |
| Mettre à jour maintenant | `/userdata/system/services/SUNSHINE update` |
| Désactiver les vérifications automatiques | `/userdata/system/services/SUNSHINE auto off` |
| Les réactiver | `/userdata/system/services/SUNSHINE auto on` |
| Revenir à la version précédente et suspendre les mises à jour automatiques | `/userdata/system/services/SUNSHINE rollback` |
| Redémarrer le service | `batocera-services restart SUNSHINE` |
| Retirer le service en gardant les fichiers et les appairages | `/userdata/system/services/SUNSHINE uninstall` |

Une mise à jour manuelle redémarre le service actif uniquement si elle installe un changement. Ce redémarrage, comme `rollback`, coupe un flux en cours. Le retour arrière est disponible après une première mise à jour gérée par la v4. Il échange les versions des scripts et de l’AppImage, sans restaurer les données personnelles. Le réglage `auto off` persiste après redémarrage ou réinstallation.

### Sources et dépendances

- Le programme d’installation et les contrôles de mise à jour téléchargent par HTTPS les scripts de la branche `main` de ce dépôt et les exécutent en root. Active l’automatisation uniquement si tu fais confiance à cette branche. Pour démarrer sans automatisation, remplace `bash "$f"` par `bash "$f" --no-auto` dans la commande initiale.
- L’installateur sélectionne l’AppImage x86_64 de la [dernière version stable de Sunshine](https://github.com/SunshineStream/Sunshine/releases/latest) via l’API GitHub. Il vérifie la taille et l’empreinte SHA-256 publiées, contrôle l’architecture et lance `--version` dans un répertoire temporaire. Une AppImage existante dont l’empreinte correspond est réutilisée.
- Les commandes natives `wtype` et `wlr-randr` ont priorité. Si l’une manque, l’installateur vérifie le SHA-256 du paquet Debian amd64 correspondant, puis extrait uniquement son exécutable dans le dossier privé de la version. Voir [wtype](https://packages.debian.org/trixie/amd64/wtype/download) et [wlr-randr](https://packages.debian.org/trixie/amd64/wlr-randr/download). Aucune commande `apt` et aucune installation dans `/usr`.
- Batocera doit fournir Bash, Python 3, curl, les certificats HTTPS, les utilitaires système, labwc, les bibliothèques Wayland, FUSE pour l’AppImage et le pilote AMD `radeonsi` avec encodage H.264. L’installateur tente de charger les modules fournis par le noyau pour `uinput`, `uhid` et `fuse` si les périphériques manquent. Il teste VA-API avec `vainfo` quand disponible. Les pilotes graphiques et le système restent gérés par Batocera.
- `/userdata` doit accepter les liens symboliques et les exécutables, par exemple sur ext4. Prévois de la place pour deux versions installées, la version en préparation et une éventuelle ancienne AppImage v3.

Pour utiliser des sources déjà copiées sur Batocera et une AppImage locale de confiance, lance cette commande depuis la racine du dépôt. Remplace le chemin par celui de ton fichier.

```bash
bash install.sh --local --no-auto /userdata/system/sunshine-test/sunshine.AppImage
```

Cette variante fonctionne hors ligne lorsque les deux utilitaires Wayland sont déjà disponibles. L’AppImage locale est choisie par l’utilisateur, sans vérification de provenance via GitHub. Une mise à jour manuelle ou la réactivation du mode automatique fera à nouveau suivre les versions stables officielles.

## Diagnostic et sauvegardes

```bash
batocera-services list user | grep SUNSHINE
/userdata/system/services/SUNSHINE status
tail -60 /userdata/system/sunshine-test/sunshine-service.log
PATH="$PATH:/userdata/system/sunshine-test/current/bin" XDG_RUNTIME_DIR=/run WAYLAND_DISPLAY=wayland-0 wlr-randr
```

| Fichier ou dossier | Utilité |
| --- | --- |
| `/userdata/system/services/SUNSHINE` | Seul lanceur installé dans le dossier des services |
| `/userdata/system/sunshine-test/sunshine.conf` | Réglages, créés uniquement en l’absence du fichier |
| `/userdata/system/.config/sunshine/` | Identifiants, certificats et appairages privés |
| `/userdata/system/sunshine-test/current/` | Scripts et AppImage actifs |
| `/userdata/system/sunshine-test/previous/` | Version précédente après mise à jour |
| `/userdata/system/sunshine-test/service-backups/` | Sauvegarde de l’ancien lanceur, hors du dossier des services |
| `/userdata/system/.config/labwc/rc.xml.bak-sunshine-service` | Copie de la configuration labwc avant insertion des raccourcis |

Au démarrage, Batocera peut régénérer `rc.xml`. Le service attend Wayland et EmulationStation, restaure les raccourcis **Ctrl + Alt + F11** (créer) et **Ctrl + Alt + F12** (supprimer), puis vérifie la stabilité de l’écran virtuel `SUNSHINE`. Un raccourci en conflit bloque l’ajout. Consulte le journal en cas d’échec. La désinstallation laisse l’écran virtuel actif jusqu’à sa suppression manuelle ou au redémarrage du compositeur.

Le mode virtuel ne maintient pas la connexion HDMI physique du projecteur. La fluidité dépend aussi du réseau et de l’affichage du client. L’ordre des manettes reste celui d’EmulationStation. Xorg, Intel et NVIDIA ne sont pas pris en charge par ce profil.

## English quick start

For **Batocera 43/44 x86_64 with Wayland/labwc and AMD VA-API**, wait for EmulationStation, then run the [one-line installer](#installation-en-une-commande) as root over SSH. The original AMD setup worked on a Radeon RX 9070 XT. The new installer has been tested with simulated devices and downloads.

The installer fetches the latest stable Sunshine AppImage, checks its SHA-256, installs missing `wtype` or `wlr-randr` tools locally, enables the service and starts it in the background. OS libraries, the AMD graphics driver, FUSE and a filesystem supporting symlinks are required. Existing settings and pairings are preserved. Open `https://YOUR-BATOCERA-IP:47990` to create credentials and pair Moonlight.

Automatic updates run at service start at most once every 24 hours. Updates trust and execute this repository’s `main` branch as root. To opt out during installation use `bash "$f" --no-auto` instead of `bash "$f"`. Run `/userdata/system/services/SUNSHINE` with `status`, `check`, `update`, `auto off`, `auto on`, `rollback` or `uninstall`. Manual updates restart a running service if something changed. Rollback pauses automatic updates. Configuration and pairing data stay in place.

## Tests

Sur un PC Linux x86_64 avec Python 3.10 ou plus récent, lance les simulations depuis la racine du dépôt, sans privilèges root.

```bash
python3 -B -m unittest discover -s tests -v
```
