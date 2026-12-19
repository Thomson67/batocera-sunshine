# Batocera Sunshine · 4.5.1

[English quick start](#english-quick-start)

Joue à distance avec [Moonlight](https://moonlight-stream.org/). Batocera exécute les jeux et [Sunshine](https://github.com/SunshineStream/Sunshine) diffuse le son et l’image d’EmulationStation et des jeux. Ce service communautaire fonctionne sous **Batocera 43/44 x86_64**, avec Xorg ou Wayland et labwc.

## Installation en une commande

Attends le démarrage de la session graphique de Batocera, même si l’écran est éteint. Connecte-toi en SSH avec le compte `root` et lance cette ligne.

```bash
f=$(mktemp) && curl -fsSL https://raw.githubusercontent.com/Thomson67/batocera-sunshine/main/install.sh -o "$f" && bash "$f" && rm -f "$f"
```

Le service démarre aussitôt et se relance avec Batocera. Si tu passes de Xorg à Wayland ou inversement, relance l’installation dans la nouvelle session.

**Installation existante** — Quitte le jeu et la session Moonlight, puis lance `/userdata/system/services/SUNSHINE update`. La mise à jour renomme automatiquement l’ancien dossier en `/userdata/system/sunshine`. Laisse le service déplacer les fichiers. Tes réglages et tes appairages restent sur ce PC.

La migration retire les anciens rapports reconnus et range les copies de lanceurs dans `service-backups/`. Si les deux dossiers contiennent des données, elle s’arrête pour éviter d’écraser tes fichiers. Si une coupure a interrompu le déplacement, relance la commande d’installation.

### Appairer Moonlight

1. Lance `/userdata/system/services/SUNSHINE status`. Si le service vient de démarrer, attends quelques secondes puis relance la commande pour obtenir les liens.
2. Sur un réseau local de confiance, ouvre le lien HTTPS avec l’IP de Batocera sur le PC client. Le port par défaut est `47990`. Crée tes identifiants Sunshine à la première connexion.
3. Ouvre Moonlight et attends quelques secondes que Batocera apparaisse. Sélectionne le PC puis entre le PIN affiché par Moonlight dans Sunshine. Ouvre **Desktop** ou **BATOCERA**. Sur PC, **Ctrl + Alt + Maj + X** bascule entre fenêtre et plein écran.

Le service autorise les origines HTTPS locales de Batocera au démarrage et conserve la protection CSRF. Après un changement d’IP ou de port, lance `batocera-services restart SUNSHINE` pour actualiser les liens et les origines de l’interface web. Pour désactiver les ajouts automatiques, crée `/userdata/system/sunshine/lan-origins.off` puis redémarre le service.

### Détection automatique dans Moonlight

Sous Xorg et Wayland, Sunshine annonce son port actuel via mDNS, y compris un port personnalisé ou choisi après un conflit. Sur un PC doté d’une seule IPv4 privée admissible, le service publie aussi cette adresse via Avahi pour les clients qui reçoivent les annonces en IPv6. Il suit les changements d’adresse et retire son annonce à l’arrêt de Sunshine.

Le complément utilise `ip`, `avahi-browse` et `avahi-publish` sans modifier la configuration système. L’annonce s’applique aux interfaces autorisées par Avahi. En présence de plusieurs IPv4 locales admissibles, d’une adresse d’écoute incompatible ou d’un outil manquant, Sunshine conserve sa découverte native. Pour désactiver le complément, crée `/userdata/system/sunshine/mdns.off` puis redémarre le service. Supprime ce fichier et redémarre le service pour le réactiver.

La détection nécessite que le réseau laisse passer le multicast mDNS entre les deux appareils. Si ton PC reste absent, utilise **Ajouter un PC** avec l’IP et le port Moonlight indiqués par `status`, par exemple `192.168.1.50:27989`.

### Conflits de ports sous Xorg et Wayland

L’installateur et le service vérifient les quatre ports TCP et les trois ports UDP de Sunshine. Le contrôle se répète à chaque démarrage du service, même si les mises à jour automatiques sont désactivées. Il inclut le port UDP de contrôle que Sunshine ouvre seulement à la connexion de Moonlight.

| Port | Réglage par défaut | Premier choix de secours |
| --- | --- | --- |
| Ajouter un PC dans Moonlight | `47989` | `27989` |
| Interface web HTTPS | `47990` | `27990` |
| RTSP sur TCP | `48010` | `28010` |
| Contrôle sur UDP | `47999` | `27999` |

Si un autre service, par exemple NFS, utilise un port, Sunshine essaie un groupe libre en dehors des ports dynamiques et réservés de Linux. Consulte `/userdata/system/services/SUNSHINE status` pour connaître le choix effectif. Les appairages, les profils et les autres services sont conservés.

- Sans réglage `port`, le service mémorise le port de secours dans `sunshine-x11.conf.port` ou `sunshine.conf.port`, à côté du profil. Pour revenir au port par défaut, retire ce fichier puis redémarre le service.
- Si tu as fixé un `port` dans le profil, il reste prioritaire à chaque démarrage. En cas de conflit, le service utilise un autre port pour ce lancement uniquement.
- Le contrôle libère immédiatement les ports testés. Si un autre programme occupe ensuite un port UDP avant la connexion, relance `batocera-services restart SUNSHINE` pour refaire la sélection. Si tous les groupes sont indisponibles, choisis un autre port de base dans le profil.

### Donner la priorité aux manettes locales

```bash
/userdata/system/services/SUNSHINE pads on
```

Dès que Batocera détecte une manette USB ou Bluetooth locale, le service masque les manettes virtuelles Sunshine reconnues. Elles reviennent environ deux secondes après le retrait de la dernière manette locale. Le flux, le clavier et la souris restent disponibles. Le service mémorise ce choix et laisse les affectations d’EmulationStation intactes.

- Vérifie les manettes détectées avec `/userdata/system/services/SUNSHINE pads status`.
- Pour jouer avec des manettes locales et distantes en même temps, utilise `/userdata/system/services/SUNSHINE pads off`. C’est le réglage par défaut.

Choisis tes manettes avant de lancer un jeu. Certains jeux ne lisent la liste des joueurs qu’au démarrage. Un récepteur USB peut rester visible après l’extinction de la manette. Dans ce cas, débranche le récepteur ou utilise `pads off`. La priorité concerne les manettes UHID identifiées par Sunshine et libvirtualhid, dont le profil Xbox Series. Les profils uinput restent visibles.

## Jouer sans écran

| Session indiquée par `status` | Comportement |
| --- | --- |
| `Capture x11` · Xorg | Conserve l’écran actif et mémorise son profil EDID quand il peut identifier une sortie unique. Sans écran, tente de réutiliser ce profil sur le même port ou de simuler une sortie HDMI ou DisplayPort en 1080p60. |
| `Capture wlr` · Wayland | Crée une sortie labwc `SUNSHINE` en 1080p60 et la recrée si elle disparaît. Avec plusieurs écrans actifs, une application peut s’ouvrir sur un autre écran. |

**Xorg** — La simulation dépend du pilote et du connecteur. Un changement de sortie peut interrompre brièvement le flux. Si l’écran reste en mode simulé après reconnexion, `/userdata/system/services/SUNSHINE hdmi off` libère la sortie et supprime le profil mémorisé. Utilise `hdmi on` pour réactiver la détection. Le fichier `/userdata/system/sunshine/x11-headless.off` désactive à la fois la simulation et le redimensionnement de secours au démarrage. Retire ce fichier avant de réactiver la fonction.

Si la simulation est indisponible, le service tente d’agrandir un bureau de 320 × 200 à 1920 × 1080. Certains jeux exigent une sortie active. Si les menus restent à une image par seconde avec la synchronisation verticale, active `/userdata/system/services/SUNSHINE xorg-60 on` ou ajoute `--xorg-60` à l’installation. Cette option requiert `startx` et le support de `-fakescreenfps 60`. Elle sauvegarde `/boot/postshare.sh` s’il existe et y ajoute un bloc de démarrage. Pour le retirer, utilise `xorg-60 off`. **Redémarre Batocera après chaque changement de cette option.**

**Wayland** — Le service réserve **Ctrl + Alt + F11** et **Ctrl + Alt + F12** pour créer et retirer la sortie virtuelle. Un conflit de raccourcis dans labwc bloque l’ajout. Le service sauvegarde `rc.xml` avant modification.

## Captures d’écran

Utilise `batocera-screenshot` ou ton raccourci habituel. Les images sont enregistrées par défaut dans `/userdata/screenshots/`.

Sous Xorg, un jeu peut créer un autre écran X. Le service utilise le bureau transmis à Moonlight pour les captures. La ligne **Captures Batocera** de `/userdata/system/services/SUNSHINE status` indique l’écran retenu, par exemple `Xorg :0`. La mention `Sélection native` indique que Batocera choisit lui-même l’écran.

Sur les versions compatibles, le service monte temporairement une copie de la commande sur `/usr/bin/batocera-screenshot`. Il conserve le fichier d’origine et retire le montage à l’arrêt. Wayland garde sa gestion habituelle. Pour désactiver la correction, lance `touch /userdata/system/sunshine/x11-screenshot.off` puis redémarre le service. Pour la réactiver, supprime ce fichier et redémarre le service.

## Mises à jour et gestion du service

Les mises à jour automatiques sont activées par défaut à la première installation. Le service vérifie au démarrage si la dernière tentative remonte à au moins 24 h. La préférence persiste après une réinstallation. Quitte le jeu et le flux avant une opération qui redémarre Sunshine.

| Action | Commande SSH |
| --- | --- |
| Consulter l’état et les liens d’appairage | `/userdata/system/services/SUNSHINE status` |
| Vérifier les mises à jour | `/userdata/system/services/SUNSHINE check` |
| Installer la mise à jour | `/userdata/system/services/SUNSHINE update` |
| Activer les mises à jour automatiques | `/userdata/system/services/SUNSHINE auto on` |
| Les suspendre | `/userdata/system/services/SUNSHINE auto off` |
| Revenir à la version précédente et suspendre les mises à jour automatiques | `/userdata/system/services/SUNSHINE rollback` |
| Réparer la vignette BATOCERA qui force HDMI-1 en 1080p | `/userdata/system/services/SUNSHINE repair-batocera` |
| Redémarrer le service | `batocera-services restart SUNSHINE` |
| Retirer le service en conservant les réglages et les appairages | `/userdata/system/services/SUNSHINE uninstall` |

Le retour arrière nécessite une version précédente disponible. Il restaure les scripts et l’AppImage. Les réglages personnels restent ceux du PC.

### Fichiers et dépendances

| Emplacement | Contenu |
| --- | --- |
| `/userdata/system/services/SUNSHINE` | Lanceur du service |
| `/userdata/system/sunshine/` | Profils `sunshine-x11.conf` et `sunshine.conf`, préférences et sauvegardes |
| `/userdata/system/sunshine/current/` | Version active et dépendances privées |
| `/userdata/system/sunshine/previous/` | Version de retour arrière |
| `/userdata/system/.config/sunshine/` | Identifiants, certificats et appairages privés. Garde ce dossier sur la machine. |

Par défaut, Sunshine écrit son journal en mémoire dans `/run/batocera-sunshine/`. Il disparaît au redémarrage. Un chemin `log_path` choisi dans ta configuration reste prioritaire.

L’installation et les mises à jour exécutent des scripts de la branche `main` en root. Utilise cette commande uniquement si tu fais confiance au dépôt. L’installateur vérifie le SHA-256 de l’AppImage stable officielle et des dépendances téléchargées. Batocera doit fournir FUSE et les pilotes graphiques. Prévois une partition `/userdata` qui autorise les exécutables et les liens symboliques, avec assez de place pour deux versions et une mise à jour.

Pour désactiver l’automatisation dès l’installation, remplace `bash "$f"` par `bash "$f" --no-auto`. Pour utiliser une copie du dépôt et ta propre AppImage de confiance, lance `bash install.sh --local --no-auto /chemin/vers/Sunshine.AppImage` depuis la racine du dépôt. Les dépendances manquantes peuvent nécessiter Internet. Une mise à jour ultérieure reprend l’AppImage officielle.

## English quick start

On **Batocera 43/44 x86_64**, wait for the Xorg or Wayland/labwc session to start. Run the [one-line installer](#installation-en-une-commande) as root over SSH. Only use it if you trust this repository. Installation and updates execute code from `main` as root. The installer verifies the SHA-256 of the stable Sunshine AppImage and downloaded dependencies. FUSE, graphics drivers and a filesystem supporting executables and symlinks are required.

1. Run `/userdata/system/services/SUNSHINE status`. Open the local HTTPS link on a trusted network, create your Sunshine credentials, then enter the PIN from Moonlight. Open **Desktop** or **BATOCERA**. Press **Ctrl + Alt + Shift + X** to toggle fullscreen on PC.
2. For local USB and Bluetooth gamepad priority, run `/userdata/system/services/SUNSHINE pads on`. Supported Sunshine UHID controllers return when the last local pad disconnects. Use `pads status` to check detection or `pads off` for mixed play. Select your gamepads before opening a game.
3. With the monitor off, labwc creates a virtual 1080p60 output. Xorg tries an EDID override on compatible HDMI or DisplayPort connectors. Some games require an active output. Use `hdmi off` to release the simulated output and erase the saved profile. Use `hdmi on` to re-enable it.

On Xorg and Wayland, the installer and each service start check all four TCP and three UDP ports. If another service occupies one of them, Sunshine tries a free set outside Linux’s dynamic and reserved ranges. Run `/userdata/system/services/SUNSHINE status` for the actual Moonlight address and web links. The service remembers the fallback next to each profile in a `.conf.port` file. An explicit `port` setting takes priority at each start. If a port is taken later, restart the service to check again.

Moonlight can discover the current port automatically. When there is one eligible private LAN IPv4 address, the service uses `ip`, `avahi-browse` and `avahi-publish` to advertise that address to IPv6 mDNS listeners on Avahi-enabled interfaces. It follows DHCP changes. To keep only native discovery, create `/userdata/system/sunshine/mdns.off` and restart the service. If your network blocks mDNS, use **Add PC** with the address and port shown by `status`, for example `192.168.1.50:27989`.

If EmulationStation drops to one frame per second on Xorg with no active output, run `/userdata/system/services/SUNSHINE xorg-60 on`. This backs up any existing `/boot/postshare.sh` and adds a startup block for `-fakescreenfps 60`. Use `xorg-60 off` to remove it. Reboot after either change.

For an existing installation, close the game and stream, then run `/userdata/system/services/SUNSHINE update`. The update moves the installation to `/userdata/system/sunshine/` automatically and removes known obsolete reports. If both directories contain data, the migration stops to protect your files. Keep private pairing data in `/userdata/system/.config/sunshine/`. Sunshine logs stay in RAM until reboot unless you set a custom `log_path`.

Use `batocera-screenshot` or the usual hotkey. On supported Xorg systems, a temporary bind mount directs screenshots to the streamed desktop even when another X display exists. Stopping the service restores native selection. To opt out, create `/userdata/system/sunshine/x11-screenshot.off` and restart the service. Wayland is unaffected.

Automatic updates run at service start at most once every 24 hours. Use `/userdata/system/services/SUNSHINE auto off` to pause them or `auto on` to resume. If a previous build is available, `/userdata/system/services/SUNSHINE rollback` restores it and pauses automatic updates. Settings and pairings stay in place.
