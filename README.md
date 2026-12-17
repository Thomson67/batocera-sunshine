# Batocera Sunshine

[English quick start](#english-quick-start)

## Conserver le HDMI au redémarrage sous Xorg

**Version de test 4.1.5, activation volontaire.** Sur Batocera 43.1 avec le pilote AMD, une seule sortie HDMI et Xorg sur `:0`, cette option enregistre l’EDID de l’écran pour que Windows et les jeux puissent retrouver un affichage en 1920 × 1080 à 60 Hz après une coupure du commutateur. Le test temporaire a permis de relancer un jeu sous Wine. Le redémarrage automatique a été testé en simulation.

Depuis le menu ES, ferme la session Moonlight. Si l’essai HDMI fonctionne actuellement, **garde-le actif et lance cette ligne avant de redémarrer**. La mise à jour du service peut interrompre le flux.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/test/xorg-games/install.sh -o "$f" && bash "$f" --test-xorg --xorg-hdmi && rm -f "$f"
```

L’installateur reprend le test actif, ou utilise la copie privée `hdmi-source/` si tu en as conservé une. À défaut, il t’invite à sélectionner Batocera pendant 15 secondes puis à revenir sur Windows. Il enregistre le profil dans `/userdata/system/sunshine-test/hdmi-profile.json`. L’EDID reste sur le PC. Aucun réglage de `/boot` ou de Wayland ne change.

Redémarre avec le commutateur sur Windows et laisse ES se charger. La commande `/userdata/system/services/SUNSHINE status` doit indiquer `EDID appliqué`. Relance le jeu et contrôle le retour dans ES. Si l’écran est déjà connecté au démarrage, le service conserve son mode physique et attend sa déconnexion. Il évite de changer la sortie en cours de jeu. Après activation, le mode 1080p60 peut rester en place quand tu reviens au HDMI physique.

| Action | Commande depuis le menu ES |
| --- | --- |
| Enregistrer ou réutiliser le profil | `/userdata/system/services/SUNSHINE hdmi on` |
| Retirer le profil et rétablir la détection HDMI | `/userdata/system/services/SUNSHINE hdmi off` |
| Consulter les dernières opérations | `tail -40 /userdata/system/sunshine-test/sunshine-service.log` |

Une désactivation laisse la copie manuelle éventuelle dans `hdmi-source/`. Si le pilote attend un branchement après la désactivation, rebascule sur l’écran ou redémarre Batocera. En cas d’échec de la restauration au démarrage, Sunshine poursuit son lancement. Cette option ne nécessite ni `xorg-60` ni le test de remplacement de `batocera-resolution`.

Le paramètre `--test-xorg` sélectionne cette branche pour cette installation uniquement. Les vérifications automatiques continuent de consulter `main`. Le service refuse de rétrograder vers une version stable antérieure. Pour revenir à la version précédente, lance `/userdata/system/services/SUNSHINE rollback`. Le retour arrière suspend les mises à jour automatiques.

## Essai HDMI temporaire pour AMD sous Xorg

Si un jeu fonctionne avec l’écran branché et se ferme sans écran malgré un bureau en 1080p, cette branche propose un test pour Batocera 43 avec une seule sortie HDMI et le pilote `amdgpu`. Il reprend les informations d’affichage de ton propre écran (EDID). Le programme ne les envoie à aucun serveur.

1. Reviens au menu ES, sans jeu en cours. Sur Windows, ouvre PuTTY et exécute la commande ci-dessous en root si tu fais confiance à cette branche.
2. À l’invite, sélectionne Batocera sur le commutateur HDMI pendant 15 secondes, puis reviens sur Windows. Aucune saisie n’est nécessaire pendant ce temps.
3. Attends que PuTTY indique `Sortie HDMI active en 1080p60`. Si le flux s’est coupé, reconnecte Moonlight. Relance le même jeu avec les mêmes réglages et vérifie aussi le retour dans ES.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/test/xorg-games/tools/hdmi_test.py -o "$f" && python3 -I "$f" test && rm -f "$f"
```

Pour réutiliser une capture faite sur ce démarrage dans un répertoire privé `/run/bato-hdmi.XXXXXX` contenant `port` et `edid.bin`, ajoute le chemin du répertoire juste après `test`. Tu peux alors rester sur Windows.

Le programme vérifie les blocs de l’EDID et le connecteur. Si toutes les sorties sont déconnectées, il utilise temporairement `debugfs` pour fournir l’EDID au pilote, force le connecteur HDMI actif et demande le mode 1920 × 1080 à 60 Hz. Toute la session Xorg est concernée. L’image peut sauter et ES peut se relancer. Le test tente d’annuler les changements si la vérification échoue. Il laisse les réglages de démarrage et le service Sunshine intacts.

**Pour arrêter le test**, depuis ES, exécute `python3 -I /run/sunshine-hdmi/hdmi_test.py off`. Cela retire la surcharge et rétablit la détection automatique. Si le pilote attend un nouveau branchement, sélectionne à nouveau l’écran ou redémarre Batocera. Un redémarrage supprime tous les changements de cet essai. Les deux tests de cette branche sont indépendants.

## Essai temporaire pour les lancements de jeux sous Xorg sans écran

Sur cette branche de test, `tools/xorg_games.py` s’utilise indépendamment de l’installateur. Il cible Batocera 43 Xorg sur `:0` quand toutes les sorties sont déconnectées et que `batocera-resolution currentResolution` renvoie une ligne vide. Dans cette situation, `configgen` peut s’arrêter avant le démarrage du jeu avec `ValueError: invalid literal for int() with base 10: ''`.

Depuis le menu ES, sans jeu en cours, exécute en SSH sur Batocera la commande suivante si tu fais confiance à cette branche.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/test/xorg-games/tools/xorg_games.py -o "$f" && python3 -I "$f" test && rm -f "$f"
```

Le test vérifie l’empreinte du script de Batocera 43 et la géométrie du bureau. Il rétablit le bureau en 1080p si nécessaire puis monte une copie temporaire de `/run` sur `/usr/bin/batocera-resolution`. Tous les appels au programme passent par cette copie jusqu’à l’annulation ou au redémarrage. Le script d’origine reste intact. Sur le bureau 1080p sans écran, la copie conserve la taille au lancement et déclare un mode logique 1920 × 1080 à 60 Hz. Elle laisse les appels ciblant un connecteur et la gestion d’un écran reconnecté au code Batocera. Elle ne crée aucun connecteur physique et ne règle pas la cadence réelle de Xorg.

Vérifie `currentResolution = 1920x1080`, lance un jeu puis contrôle le retour dans ES. Pour annuler depuis le menu, lance `python3 -I /run/sunshine-xorg-games/xorg_games.py off`. La désactivation conserve la taille actuelle du bureau. Redémarrer Batocera supprime également le montage. Aucun changement de `/boot` ou d’overlay n’est nécessaire pour ce test.

## Présentation

Diffuse EmulationStation et tes jeux vers Moonlight sur un autre PC. Depuis la v4.1, une seule commande installe le profil correspondant à la session graphique de Batocera.

| Session | Écran diffusé | Encodage |
| --- | --- | --- |
| Xorg | Bureau X11 existant, avec passage de 320 × 200 à 1920 × 1080 si toutes les sorties sont déconnectées | Sunshine choisit un encodeur disponible |
| Wayland avec labwc | Écran virtuel `SUNSHINE` en 1920 × 1080 à 60 Hz, utilisable même sans HDMI | AMD VA-API |

**Sous Xorg**, le service peut diffuser le bureau même si le commutateur HDMI déconnecte le vidéoprojecteur. Avec plusieurs écrans, contrôle le bureau diffusé avant de jouer. Tu peux choisir un connecteur dans les paramètres vidéo de Sunshine.

Projet communautaire indépendant de [Batocera](https://batocera.org/) et de [Sunshine](https://github.com/SunshineStream/Sunshine). Le service d’origine a fonctionné sur une Radeon RX 9070 XT. Le nouvel installateur v4 a été testé en simulation. La validation sur machine réelle reste à faire.

## Installation en une commande

Sur **Batocera x86_64 43/44**, attends que le menu d’EmulationStation soit chargé. Connecte-toi en SSH en root, puis colle cette ligne. Si tu migres depuis la v3, quitte d’abord la session Moonlight.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/main/install.sh -o "$f" && bash "$f" && rm -f "$f"
```

La même commande installe le service sur un deuxième PC ou migre la v3 sur le premier. L’installation standard se fait sans clonage Git, transfert d’AppImage ni redémarrage du PC. Le service démarre en arrière-plan et se relancera avec Batocera. Si tu utilises Xorg sans écran, consulte [le réglage à 60 images/s](#xorg-sans-écran-à-60-images-par-seconde).

1. Consulte `/userdata/system/services/SUNSHINE status`. La mention `Capture x11` indique Xorg et `Capture wlr` indique Wayland. Le PID correspond au processus de démarrage, qui peut encore préparer le serveur web.
2. Sur Windows, ouvre le lien d’appairage en `https://` affiché par `status`. Privilégie celui avec l’IP locale de Batocera. Si le service vient de démarrer, attends quelques secondes puis relance `status`. Sur une installation neuve, crée tes identifiants Sunshine.
3. Dans [Moonlight](https://moonlight-stream.org/), sélectionne ce PC ou ajoute son IP. Saisis le PIN dans Sunshine, puis ouvre **Desktop** ou ta vignette **BATOCERA**. Utilise **Ctrl + Alt + Maj + X** pour basculer entre fenêtre et plein écran dans Moonlight sur PC.

Sur un nouveau PC, crée un nouvel appairage. Sur le même PC, l’installateur conserve les réglages de chaque profil ainsi que les identifiants, certificats et appairages Moonlight. Il n’envoie aucun de ces fichiers à GitHub. Si tu passes de Xorg à Wayland ou inversement, relance la commande d’installation dans la nouvelle session.

### Xorg sans écran à 60 images par seconde

Quand toutes les sorties sont déconnectées, EmulationStation peut tomber à **1 image/s avec la synchronisation verticale** alors que Moonlight reçoit 60 images/s. Depuis la v4.1.4, tu peux demander à Xorg une cadence de secours de 60 images/s avec `-fakescreenfps 60`. Cette option complète le rétablissement du bureau en 1080p. Elle laisse les modes des écrans physiques et le réglage de synchronisation verticale d’ES inchangés.

**Sur une installation v4 existante**, quitte le flux puis lance cette commande en SSH.

```bash
S=/userdata/system/services/SUNSHINE && "$S" update && "$S" xorg-60 on
```

**Pour une installation neuve sous Xorg**, ajoute `--xorg-60` dès l’installation.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/main/install.sh -o "$f" && bash "$f" --xorg-60 && rm -f "$f"
```

**Redémarre Batocera** après activation. Xorg se lance avant le service Sunshine. Vérifie ensuite le résultat avec `/userdata/system/services/SUNSHINE status`. La ligne `Xorg -fakescreenfps 60 | Configuré oui | Actif oui` confirme que le serveur a reçu l’option. Pour mesurer son effet, réactive la synchronisation verticale dans ES et observe son compteur d’images pendant le défilement, avec le HDMI déconnecté.

Cette option est volontaire. Une mise à jour seule conserve ton choix. Elle nécessite le lancement standard par `startx` et un serveur X qui accepte `-fakescreenfps`. L’installateur sauvegarde le script `/boot/postshare.sh` s’il existe, puis y insère un bloc délimité. Si la partition était en lecture seule, il la remet en lecture seule après écriture. Au démarrage, ce bloc prépare `/etc/X11/xinit/xserverrc` dans le système temporaire de Batocera avant le lancement de Xorg. Il laisse les lanceurs personnalisés en place. Aucun enregistrement de l’overlay n’est nécessaire.

**Pour annuler**, lance `/userdata/system/services/SUNSHINE xorg-60 off`, puis redémarre Batocera. La désinstallation du service et le retour à une version antérieure à la v4.1.4 retirent aussi le bloc. Si tu l’as modifié à la main, l’outil refuse de l’écraser.

### Appairage et protection CSRF

Depuis la v4.1.2, le service ajoute à `csrf_allowed_origins` les adresses HTTPS locales de Batocera à chaque démarrage, sous Xorg et Wayland. Il utilise les IPv4 privées détectées sur les interfaces actives, le nom d’hôte simple et sa forme `.local`, avec le port de l’interface web (47990 par défaut). Les liens par nom dépendent de la résolution de noms sur ton réseau.

Le service transmet ces adresses à Sunshine en mémoire. Il conserve les origines HTTPS configurées à la main et ne réécrit pas le fichier de configuration. Après un changement d’IP, de port ou d’origines, lance `batocera-services restart SUNSHINE` puis `/userdata/system/services/SUNSHINE status`. Les adresses de proxy restent à configurer manuellement.

Réserve cette fonction à un réseau local de confiance. La protection CSRF reste active et le service respecte `origin_web_ui_allowed = pc`. Pour désactiver les ajouts automatiques, lance `touch /userdata/system/sunshine-test/lan-origins.off` puis redémarre le service. Supprime ce fichier et redémarre le service pour les réactiver.

## Mises à jour

**Activées par défaut à la première installation.** Au démarrage du service, une vérification a lieu si la dernière tentative remonte à au moins 24 h. Le service récupère l’intégration depuis `main` et la dernière AppImage stable officielle de Sunshine. Il prépare les changements avant de lancer Sunshine. Un échec de téléchargement ou de validation laisse la version locale disponible. Sur une machine qui reste allumée, la prochaine vérification automatique attend le prochain démarrage du service.

| Action | Commande SSH |
| --- | --- |
| Afficher les versions, le PID, le réglage automatique et les liens d’appairage | `/userdata/system/services/SUNSHINE status` |
| Chercher les mises à jour sans les installer | `/userdata/system/services/SUNSHINE check` |
| Mettre à jour maintenant | `/userdata/system/services/SUNSHINE update` |
| Activer la cadence de secours de Xorg au prochain démarrage | `/userdata/system/services/SUNSHINE xorg-60 on` |
| Rétablir le comportement d’origine au prochain démarrage | `/userdata/system/services/SUNSHINE xorg-60 off` |
| Réparer l’ancienne vignette BATOCERA qui force HDMI-1 en 1080p | `/userdata/system/services/SUNSHINE repair-batocera` |
| Désactiver les vérifications automatiques | `/userdata/system/services/SUNSHINE auto off` |
| Les réactiver | `/userdata/system/services/SUNSHINE auto on` |
| Revenir à la version précédente et suspendre les mises à jour automatiques | `/userdata/system/services/SUNSHINE rollback` |
| Redémarrer le service | `batocera-services restart SUNSHINE` |
| Retirer le service en gardant les fichiers et les appairages | `/userdata/system/services/SUNSHINE uninstall` |

Une mise à jour manuelle redémarre le service actif uniquement si elle installe un changement. Ce redémarrage, comme `rollback`, coupe un flux en cours. Le retour arrière est disponible après une première mise à jour gérée par la v4. Il échange les versions des scripts et de l’AppImage, sans restaurer les données personnelles. Le réglage `auto off` persiste après redémarrage ou réinstallation.

### Sources et dépendances

- Le programme d’installation et les contrôles de mise à jour téléchargent par HTTPS les scripts de la branche `main` de ce dépôt et les exécutent en root. Active l’automatisation uniquement si tu fais confiance à cette branche. Pour démarrer sans automatisation, remplace `bash "$f"` par `bash "$f" --no-auto` dans la commande initiale.
- L’installateur sélectionne l’AppImage x86_64 de la [dernière version stable de Sunshine](https://github.com/SunshineStream/Sunshine/releases/latest) via l’API GitHub. Il vérifie la taille et l’empreinte SHA-256 publiées, contrôle l’architecture et lance `--version` dans un répertoire temporaire. Une AppImage existante dont l’empreinte correspond est réutilisée.
- **Xorg** utilise `xrandr --query` pour vérifier l’accès à l’écran local d’EmulationStation. Le service récupère `DISPLAY` et, si nécessaire, `XAUTHORITY` à chaque lancement. Il n’installe aucun outil Wayland et ne force aucun pilote AMD.
- **Bibliothèques de l’AppImage**. Même sous Xorg, le binaire peut demander `libwayland-client.so.0` avant d’ouvrir sa configuration. Depuis la v4.1.1, si `--version` signale une bibliothèque absente, l’installateur vérifie si elle figure dans la liste de `assets.py`. Il télécharge alors le paquet Debian 13 amd64 correspondant, contrôle son SHA-256 et extrait uniquement la bibliothèque dans `current/lib/`. Il relance le test pour détecter les dépendances suivantes. Le service utilise ces fichiers localement, sans modifier `/usr` ni démarrer de compositeur Wayland. Une dépendance inconnue arrête l’installation avant le remplacement du service.
- **Wayland** requiert labwc et le pilote AMD `radeonsi` avec encodage H.264. L’installateur teste VA-API avec `vainfo` quand disponible. Si `wtype` ou `wlr-randr` manque, il vérifie le SHA-256 du paquet Debian amd64 correspondant, puis extrait uniquement son exécutable dans le dossier privé de la version. Voir [wtype](https://packages.debian.org/trixie/amd64/wtype/download) et [wlr-randr](https://packages.debian.org/trixie/amd64/wlr-randr/download).
- Batocera fournit Bash, Python 3, curl, les certificats HTTPS, les utilitaires système, FUSE et les pilotes graphiques. L’installateur tente de charger les modules fournis par le noyau pour `uinput`, `uhid` et `fuse` si les périphériques manquent.
- `/userdata` doit accepter les liens symboliques et les exécutables, par exemple sur ext4. Prévois de la place pour deux versions installées, la version en préparation et une éventuelle ancienne AppImage v3.

Pour utiliser des sources déjà copiées sur Batocera et une AppImage locale de confiance, lance cette commande depuis la racine du dépôt. Remplace le chemin par celui de ton fichier.

```bash
bash install.sh --local --no-auto /userdata/system/sunshine-test/sunshine.AppImage
```

Cette variante fonctionne hors ligne lorsque les outils et bibliothèques nécessaires sont déjà disponibles sur le système ou dans le cache de la version installée. L’AppImage locale est choisie par l’utilisateur, sans vérification de provenance via GitHub. Une mise à jour manuelle ou la réactivation du mode automatique fera à nouveau suivre les versions stables officielles.

## Diagnostic et sauvegardes

```bash
batocera-services list user | grep SUNSHINE
/userdata/system/services/SUNSHINE status
tail -60 /userdata/system/sunshine-test/sunshine-service.log
```

### Moonlight affiche « Failed to start the specified application (Error 0) »

Si le journal indique que `xrandr --output HDMI-1 --mode 1920x1080` échoue avec le code 1 à l’ouverture de **BATOCERA**, quitte le flux puis lance cette ligne sur une installation v4.

```bash
S=/userdata/system/services/SUNSHINE && "$S" update && "$S" repair-batocera
```

La mise à jour seule conserve tes applications. La commande `repair-batocera` sauvegarde `apps.json` et retire uniquement la paire de commandes `do` et `undo` qui imposent toutes deux ce mode à la vignette **BATOCERA**. Elle retire aussi la référence à l’ancienne icône `/userdata/system/pro/sunshine/extras/batocera.png` si le fichier manque. Moonlight peut alors afficher une icône générique.

La réparation redémarre Sunshine s’il était actif. Attends quelques secondes puis rouvre **BATOCERA** dans Moonlight. Les autres applications, les commandes différentes et les appairages restent en place. La commande refuse de modifier une liste externe ou une vignette ambiguë.

### Image très floue sous Xorg sans écran connecté

Depuis la v4.1.3, si Xorg démarre à son minimum de 320 × 200 avec toutes les sorties déconnectées, le service attend deux secondes et vérifie à nouveau l’affichage. Si la situation persiste et si la taille maximale le permet, il demande `xrandr --fb 1920x1080` et vérifie le résultat avant de lancer Sunshine. Un refus du pilote est consigné dans le journal et Sunshine démarre quand même.

Ce réglage agrandit le bureau X11. Il ne crée ni sortie HDMI ni fréquence de rafraîchissement physique. Le service laisse les écrans connectés et les autres résolutions en place. Il ne surveille pas les changements de source en cours de jeu. Si le bureau retombe à 320 × 200 après une déconnexion, quitte le flux puis lance `batocera-services restart SUNSHINE`.

Pour désactiver ce comportement au prochain démarrage, lance `touch /userdata/system/sunshine-test/x11-headless.off`. Supprime ce fichier pour le réactiver.

### Écran et fichiers

Pour contrôler l’écran virtuel, sous Wayland uniquement, lance cette commande.

```bash
PATH="$PATH:/userdata/system/sunshine-test/current/bin" XDG_RUNTIME_DIR=/run WAYLAND_DISPLAY=wayland-0 wlr-randr
```

| Fichier ou dossier | Utilité |
| --- | --- |
| `/userdata/system/services/SUNSHINE` | Seul lanceur installé dans le dossier des services |
| `/userdata/system/sunshine-test/sunshine-x11.conf` | Réglages Xorg |
| `/userdata/system/sunshine-test/sunshine.conf` | Réglages Wayland |
| `/userdata/system/.config/sunshine/` | Identifiants, certificats et appairages privés |
| `/userdata/system/sunshine-test/current/` | Scripts et AppImage actifs |
| `/userdata/system/sunshine-test/current/lib/` | Bibliothèques privées, uniquement si nécessaires |
| `/userdata/system/sunshine-test/current/packages/` | Paquets des bibliothèques, vérifiés à chaque réutilisation |
| `/userdata/system/sunshine-test/previous/` | Version précédente après mise à jour |
| `/userdata/system/sunshine-test/service-backups/` | Sauvegarde de l’ancien lanceur, hors du dossier des services |
| `/userdata/system/sunshine-test/app-backups/` | Copie de `apps.json` avant réparation de la vignette BATOCERA |
| `/userdata/system/sunshine-test/boot-backups/` | Copies du script `postshare.sh` préexistant avant modification |
| `/userdata/system/.config/labwc/rc.xml.bak-sunshine-service` | Copie de la configuration labwc avant insertion des raccourcis |

Sous Wayland, Batocera peut régénérer `rc.xml` au démarrage. Le service attend labwc et EmulationStation, restaure les raccourcis **Ctrl + Alt + F11** (créer) et **Ctrl + Alt + F12** (supprimer), puis vérifie la stabilité de l’écran virtuel `SUNSHINE`. Un raccourci en conflit bloque l’ajout. Consulte le journal en cas d’échec. La désinstallation laisse l’écran virtuel actif jusqu’à sa suppression manuelle ou au redémarrage du compositeur.

Le mode virtuel ne maintient pas la connexion HDMI physique du projecteur. La fluidité dépend aussi du réseau et de l’affichage du client. L’ordre des manettes reste celui d’EmulationStation.

## English quick start

For the optional AMD Xorg HDMI profile on this test branch, use the [installation command above](#conserver-le-hdmi-au-redémarrage-sous-xorg) from the ES menu before rebooting. It reuses the active test or waits for you to switch to Batocera for 15 seconds and back. The service stores the display EDID locally, checks the GPU and port, and requests 1080p60 when the HDMI display is absent. Run `/userdata/system/services/SUNSHINE hdmi off` to remove the profile and restore automatic detection. Wayland is unaffected.

For **Batocera 43/44 x86_64**, wait for EmulationStation, then run the [one-line installer](#installation-en-une-commande) as root over SSH. The original AMD setup worked on a Radeon RX 9070 XT. The new installer has been tested with simulated devices and downloads.

The installer fetches the latest stable Sunshine AppImage, checks its SHA-256, enables the service and starts it in the background. Xorg uses `xrandr` and captures the existing desktop, so HDMI disconnection can affect streaming. Wayland uses labwc and AMD VA-API with a virtual 1080p60 display. Missing `wtype` and `wlr-randr` tools are installed locally only for Wayland. Both profiles need FUSE and a filesystem supporting symlinks. Existing settings and pairings are preserved. Open `https://YOUR-BATOCERA-IP:47990` to create credentials and pair Moonlight.

The AppImage may require `libwayland-client.so.0` even on Xorg. Starting with v4.1.1, the installer handles known missing libraries using SHA-256-verified Debian packages. Private copies stay inside each release. System libraries remain untouched.

Starting with v4.1.3, the Xorg service checks twice for a 320×200 minimum desktop with all outputs disconnected. If supported, it requests a 1920×1080 desktop at startup using `xrandr --fb`. This does not enable a physical output or set a refresh rate. Connected screens and other desktop sizes are left alone. To opt out, create `/userdata/system/sunshine-test/x11-headless.off`.

If EmulationStation drops to 1 FPS with VSync and no monitor, v4.1.4 adds an optional `--xorg-60` installer flag. On an existing Xorg installation, run `/userdata/system/services/SUNSHINE update` followed by `/userdata/system/services/SUNSHINE xorg-60 on`. This backs up any existing `/boot/postshare.sh` and adds a block to pass `-fakescreenfps 60` to Xorg through a temporary `xserverrc`. Reboot Batocera, then check `status` for `Configuré oui | Actif oui`. To undo, run `/userdata/system/services/SUNSHINE xorg-60 off` and reboot. Updates never opt you in.

Starting with v4.1.2, `/userdata/system/services/SUNSHINE status` shows local HTTPS pairing links. The service combines the host’s private LAN addresses and local names with configured CSRF origins at startup. Restart the service after an address change. On an untrusted network, create `/userdata/system/sunshine-test/lan-origins.off` and restart the service to opt out.

If a legacy **BATOCERA** tile fails because its startup and exit commands both force HDMI-1 to 1920×1080 with `xrandr`, run `/userdata/system/services/SUNSHINE repair-batocera` after updating. This optional command backs up `apps.json`, removes that command pair and a missing legacy icon reference, and restarts the service if active.

Automatic updates run at service start at most once every 24 hours. Updates trust and execute this repository’s `main` branch as root. To opt out during installation use `bash "$f" --no-auto` instead of `bash "$f"`. Run `/userdata/system/services/SUNSHINE` with `status`, `check`, `update`, `auto off`, `auto on`, `rollback` or `uninstall`. Manual updates restart a running service if something changed. Rollback pauses automatic updates. Configuration and pairing data stay in place.

## Tests

Sur un PC Linux x86_64 avec Python 3.10 ou plus récent, lance les simulations depuis la racine du dépôt, sans privilèges root.

```bash
python3 -B -m unittest discover -s tests -v
```
