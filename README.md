# Batocera Sunshine

[English quick start](#english-quick-start)

Diffuse EmulationStation et tes jeux vers Moonlight sur un autre PC. Depuis la **v4.2.0**, la même commande prépare l’affichage sous Xorg et sous Wayland avec labwc. Tu peux commencer avec le moniteur éteint, sans commutateur HDMI et sans capture préalable.

| Session | Comportement automatique |
| --- | --- |
| Xorg | Utilise l’écran actif et mémorise son profil localement. Sans écran, tente de présenter à Batocera une sortie HDMI ou DisplayPort en 1080p60. |
| Wayland avec labwc | Crée et surveille l’écran virtuel `SUNSHINE` en 1080p60, même si EmulationStation attend une sortie pour démarrer. |

Projet communautaire indépendant de [Batocera](https://batocera.org/) et de [Sunshine](https://github.com/SunshineStream/Sunshine). Les essais sur machine ont porté sur la sortie labwc d’une Radeon RX 9070 XT et le maintien HDMI avec le profil réel d’un écran sur Radeon 780M. L’automatisation de la v4.2.0, y compris le premier démarrage sans écran, a été vérifiée en simulation.

## Essai de la priorité aux manettes locales

Cette branche ajoute une option pour les profils Xorg et Wayland. Sunshine continue d'accepter les manettes de Moonlight. Quand Batocera détecte une manette locale USB ou Bluetooth, le service détache temporairement le pilote des manettes virtuelles Sunshine reconnues. Après le retrait de la dernière manette locale, il les rattache. La vidéo, le clavier et la souris de Moonlight restent disponibles. Les affectations enregistrées dans EmulationStation ne changent pas.

### Essai de deux minutes sans installation

Ouvre le menu d'EmulationStation dans Moonlight. Dans PuTTY, lance cette commande et laisse le terminal ouvert. L'essai se termine après 120 secondes ou avec **Ctrl+C**.

```bash
(f=$(mktemp) || exit 1; trap 'rm -f "$f"' EXIT; curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/test/local-pads/tools/local_pads.py -o "$f" && python3 -IBu "$f" test)
```

1. Allume une manette sur Batocera. Après la mention « Manette Moonlight suspendue », vérifie que la manette locale commande ta Toolbox.
2. Reviens dans ES et déconnecte toutes les manettes locales. Après la mention « Manette Moonlight rétablie », vérifie la navigation avec la manette du PC Windows.
3. Si le récepteur USB reste déclaré comme une manette après son extinction, retire le récepteur pour terminer l'essai. Si la manette distante ne revient pas, ferme la session de jeu Moonlight et reconnecte-toi.

Le test cible les manettes UHID portant à la fois le nom `Sunshine (libvirtualhid)` et le chemin `libvirtualhid/uhid/`, comme le profil Xbox Series. Les périphériques uinput et les profils sans ces deux marqueurs restent intacts. Le pilote de la manette locale reste chargé. Un jeu déjà ouvert peut conserver sa liste de joueurs jusqu'à son prochain lancement. Choisis tes manettes depuis le menu avant de lancer un jeu.

### Installation de la branche test

Quitte le jeu et la session Moonlight. L'installation peut redémarrer le service. Cette commande suspend ses mises à jour automatiques, car elles suivent `main` et pourraient remplacer le test. La priorité locale sera mémorisée dans `/userdata/system/sunshine-test/pads-local.on`.

```bash
(f=$(mktemp) || exit 1; trap 'rm -f "$f"' EXIT; curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/test/local-pads/install.sh -o "$f" && bash "$f" --test-pads --no-auto && /userdata/system/services/SUNSHINE pads on)
```

Une fois la branche installée, utilise ces commandes à chaud.

| Action | Commande SSH |
| --- | --- |
| Vérifier les manettes et la surveillance | `/userdata/system/services/SUNSHINE pads status` |
| Activer la priorité locale | `/userdata/system/services/SUNSHINE pads on` |
| Rétablir les manettes Moonlight | `/userdata/system/services/SUNSHINE pads off` |

Pour revenir à la version stable, quitte la session, lance `/userdata/system/services/SUNSHINE pads off`, puis utilise la commande d'installation de `main` ci-dessous. Si les mises à jour automatiques étaient actives, rétablis-les avec `/userdata/system/services/SUNSHINE auto on`.

## Installation en une commande

Sur **Batocera x86_64 43/44**, laisse démarrer la session graphique. L’écran peut rester éteint. Connecte-toi en SSH en root, puis colle cette ligne. Pour une mise à jour, quitte d’abord le jeu et la session Moonlight.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/main/install.sh -o "$f" && bash "$f" && rm -f "$f"
```

La même commande installe le service sur un deuxième PC ou migre la v3 sur le premier. L’installation standard se fait sans clonage Git, transfert d’AppImage ni redémarrage du PC. Le service démarre en arrière-plan et se relancera avec Batocera.

1. Consulte `/userdata/system/services/SUNSHINE status`. La mention `Capture x11` indique Xorg et `Capture wlr` indique Wayland. Le PID correspond au processus de démarrage, qui peut encore préparer le serveur web.
2. Sur Windows, ouvre le lien d’appairage en `https://` affiché par `status`. Privilégie celui avec l’IP locale de Batocera. Si le service vient de démarrer, attends quelques secondes puis relance `status`. Sur une installation neuve, crée tes identifiants Sunshine.
3. Dans [Moonlight](https://moonlight-stream.org/), sélectionne ce PC ou ajoute son IP. Saisis le PIN dans Sunshine, puis ouvre **Desktop** ou ta vignette **BATOCERA**. Utilise **Ctrl + Alt + Maj + X** pour basculer entre fenêtre et plein écran dans Moonlight sur PC.

Sur un nouveau PC, crée un nouvel appairage. Sur le même PC, l’installateur conserve les réglages de chaque profil ainsi que les identifiants, certificats et appairages Moonlight. Il n’envoie aucun de ces fichiers à GitHub. Si tu passes de Xorg à Wayland ou inversement, relance la commande d’installation dans la nouvelle session.

### Utilisation sans écran

**Xorg.** Le service observe les changements de connexion. Il évite de changer le mode pendant un jeu et reprend la détection au retour au menu. Si une seule sortie active fournit un profil d’écran (EDID) valide, le service l’enregistre dans `/userdata/system/sunshine-test/hdmi-profile.json`. Le profil reste sur ce PC. Un test HDMI de la v4.1.5 encore actif peut être repris sans couper l’affichage.

Si toutes les sorties sont déconnectées, le service cherche une correspondance fiable entre les connecteurs Xorg et le pilote. Il réutilise le profil de la même carte et du même port, ou génère en mémoire un EDID 1920 × 1080 à 60 Hz. Il vérifie la résolution dans Xorg et dans `batocera-resolution currentResolution`, dont dépend le lancement des jeux. L’installation standard laisse `/boot` et `/usr` intacts.

- Le pilote doit permettre la surcharge EDID par `debugfs` et le forçage de la sortie. Le service essaie les ports HDMI et DisplayPort directs des pilotes `amdgpu`, `i915`, `xe` et `nouveau`. La disponibilité dépend du matériel. Un profil noyau personnalisé, un forçage existant ou une attribution ambiguë peuvent empêcher l’activation.
- Quand l’écran éteint reste détecté et actif, Xorg garde le mode existant. Si le bureau est à 320 × 200 avec un seul écran détecté sans mode actif, le service essaie son mode 1080p60 annoncé.
- Le passage en mode virtuel peut faire clignoter l’image ou couper brièvement le flux. Si un autre écran physique devient actif sur un autre port, le service libère sa sortie simulée. Sur le même port, le pilote peut masquer le retour du moniteur et conserver le mode simulé jusqu’au redémarrage ou à la désactivation.
- Dans `/userdata/system/services/SUNSHINE status`, `EDID appliqué` indique une sortie gérée active et `(secours)` identifie le profil généré. Pour vérifier le résultat écran éteint, ouvre ES dans Moonlight, lance un jeu puis reviens au menu.

**Wayland.** Le service crée la sortie avec labwc. Il vérifie sa présence toutes les cinq secondes et la recrée si elle disparaît. Il laisse les modes des écrans physiques inchangés. Si le compositeur lui-même quitte et que Sunshine s’arrête avec lui, relance le service. Avec plusieurs écrans actifs, les applications peuvent rester sur un autre écran que celui capturé.

### Option de cadence Xorg si le pilote refuse la sortie simulée

La sortie simulée en 1080p60 fonctionne indépendamment de cette option. Le réglage suivant concerne uniquement le bureau de secours sans sortie active.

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
| Désactiver la simulation Xorg et supprimer le profil mémorisé | `/userdata/system/services/SUNSHINE hdmi off` |
| Réactiver la gestion automatique des sorties Xorg | `/userdata/system/services/SUNSHINE hdmi on` |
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
- **Wayland** requiert labwc avec les sorties virtuelles et un périphérique de rendu DRM. Le test VA-API est indicatif. Sur une installation neuve, Sunshine choisit l’encodeur. Les choix enregistrés sont conservés. Si `wtype` ou `wlr-randr` manque, il vérifie le SHA-256 du paquet Debian amd64 correspondant, puis extrait uniquement son exécutable dans le dossier privé de la version. Voir [wtype](https://packages.debian.org/trixie/amd64/wtype/download) et [wlr-randr](https://packages.debian.org/trixie/amd64/wlr-randr/download).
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

Au démarrage, la v4.2.0 sauvegarde et corrige automatiquement l’ancienne vignette si elle porte le chemin de l’icône historique, une seule paire de commandes identiques et aucun programme à lancer. Pour les autres variantes, la commande `repair-batocera` sauvegarde `apps.json` et retire uniquement la paire de commandes `do` et `undo` qui imposent toutes deux ce mode à la vignette **BATOCERA**. Elle retire aussi la référence à l’ancienne icône `/userdata/system/pro/sunshine/extras/batocera.png` si le fichier manque. Moonlight peut alors afficher une icône générique.

La réparation redémarre Sunshine s’il était actif. Attends quelques secondes puis rouvre **BATOCERA** dans Moonlight. Les autres applications, les commandes différentes et les appairages restent en place. La commande refuse de modifier une liste externe ou une vignette ambiguë.

### Image très floue sous Xorg sans écran connecté

Si l’activation d’une sortie est impossible et que Xorg reste à son minimum de 320 × 200 avec toutes les sorties déconnectées, le service attend deux secondes et vérifie à nouveau l’affichage. Si la situation persiste et si la taille maximale le permet, il demande `xrandr --fb 1920x1080` et vérifie le résultat avant de lancer Sunshine. Un refus du pilote est consigné dans le journal et Sunshine démarre quand même.

Ce réglage agrandit le bureau X11. Il ne crée ni sortie HDMI ni fréquence de rafraîchissement physique. Le service laisse les écrans connectés et les autres résolutions en place. Certains jeux peuvent alors refuser de démarrer. Consulte le journal pour connaître la raison du refus du pilote.

Pour désactiver la simulation Xorg et le redimensionnement de secours au prochain démarrage, lance `touch /userdata/system/sunshine-test/x11-headless.off`. Supprime ce fichier pour le réactiver.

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

Sous Wayland, Batocera peut régénérer `rc.xml` au démarrage. Le service attend labwc, restaure les raccourcis **Ctrl + Alt + F11** (créer) et **Ctrl + Alt + F12** (supprimer), puis vérifie la stabilité de l’écran virtuel `SUNSHINE`. Un raccourci en conflit bloque l’ajout. Consulte le journal en cas d’échec. La désinstallation laisse l’écran virtuel actif jusqu’à sa suppression manuelle ou au redémarrage du compositeur.

Le mode virtuel ne maintient pas la connexion HDMI physique du projecteur. La fluidité dépend aussi du réseau et de l’affichage du client. L’ordre des manettes reste celui d’EmulationStation.

## English quick start

On **Batocera 43/44 x86_64**, let the graphics session start and run the [one-line installer](#installation-en-une-commande) as root over SSH. The original AMD setup worked on a Radeon RX 9070 XT. The new installer has been tested with simulated devices and downloads.

The installer fetches the latest stable Sunshine AppImage, checks its SHA-256, enables the service and starts it in the background. The same command works with the monitor off. Under Wayland, the service creates and monitors a virtual 1080p60 labwc output. New configurations allow Sunshine to choose the encoder. Missing `wtype` and `wlr-randr` tools are installed locally only for Wayland. Both profiles need FUSE and a filesystem supporting symlinks. Existing settings and pairings are preserved. Open `https://YOUR-BATOCERA-IP:47990` to create credentials and pair Moonlight.

The AppImage may require `libwayland-client.so.0` even on Xorg. Starting with v4.1.1, the installer handles known missing libraries using SHA-256-verified Debian packages. Private copies stay inside each release. System libraries remain untouched.

Since v4.2.0, Xorg automatically learns an attached display’s EDID locally. If no screen is detected, it tries the saved EDID on the matching GPU and connector or a generated 1080p60 profile, even on first boot. This requires a compatible HDMI or DP port, a DRM driver supporting overrides and access to `debugfs`. Hotplug changes are handled outside games. A screen reconnected on the same forced port may retain the virtual mode. Run `/userdata/system/services/SUNSHINE hdmi off` to release it and remove the saved profile. Use `hdmi on` to re-enable automatic detection.

If no output can be activated, the Xorg service checks twice for a 320×200 minimum desktop with all outputs disconnected. If supported, it requests a 1920×1080 desktop at startup using `xrandr --fb`. This does not enable a physical output or set a refresh rate. Connected screens and other desktop sizes are left alone. To opt out, create `/userdata/system/sunshine-test/x11-headless.off`.

If EmulationStation drops to 1 FPS with VSync and no monitor, v4.1.4 adds an optional `--xorg-60` installer flag. On an existing Xorg installation, run `/userdata/system/services/SUNSHINE update` followed by `/userdata/system/services/SUNSHINE xorg-60 on`. This backs up any existing `/boot/postshare.sh` and adds a block to pass `-fakescreenfps 60` to Xorg through a temporary `xserverrc`. Reboot Batocera, then check `status` for `Configuré oui | Actif oui`. To undo, run `/userdata/system/services/SUNSHINE xorg-60 off` and reboot. Updates never opt you in.

Starting with v4.1.2, `/userdata/system/services/SUNSHINE status` shows local HTTPS pairing links. The service combines the host’s private LAN addresses and local names with configured CSRF origins at startup. Restart the service after an address change. On an untrusted network, create `/userdata/system/sunshine-test/lan-origins.off` and restart the service to opt out.

The service backs up and migrates the original **BATOCERA** tile with the legacy icon and identical HDMI-1 commands at startup. If another legacy **BATOCERA** tile fails because its startup and exit commands both force HDMI-1 to 1920×1080 with `xrandr`, run `/userdata/system/services/SUNSHINE repair-batocera` after updating. This optional command backs up `apps.json`, removes that command pair and a missing legacy icon reference, and restarts the service if active.

Automatic updates run at service start at most once every 24 hours. Updates trust and execute this repository’s `main` branch as root. To opt out during installation use `bash "$f" --no-auto` instead of `bash "$f"`. Run `/userdata/system/services/SUNSHINE` with `status`, `check`, `update`, `auto off`, `auto on`, `rollback` or `uninstall`. Manual updates restart a running service if something changed. Rollback pauses automatic updates. Configuration and pairing data stay in place.

## Tests

Sur un PC Linux x86_64 avec Python 3.10 ou plus récent, lance les simulations depuis la racine du dépôt, sans privilèges root.

```bash
python3 -B -m unittest discover -s tests -v
```
