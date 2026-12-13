# Jarvis

Assistant vocal maison : « Hey Jarvis » → OpenAI Realtime → haut-parleur du Pi, avec pilotage de Home Assistant.

- `realtime/jarvis.py` : programme principal (micro, mot d'activation, session Realtime, lecture audio)
- `realtime/ha_tools.py` : outils Home Assistant (lister_appareils, etat, commander)
- `realtime/config.env.example` : réglages à copier en `config.env`
- `realtime/jarvis-realtime.service` : service systemd
- `realtime/web.py`, `realtime/web/` : Jarvis sur la tablette (appui pour parler, HTTPS via Tailscale), service `jarvis-web.service`
- `realtime/assist_setup.py` : « Hey Jarvis » sans les mains, par l'application Home Assistant de la tablette (voir plus bas)
- `realtime/eclairage_nuit.py` : allume une prise ou une lumière du coucher au lever du soleil (crée l'automatisation dans Home Assistant ;
  l'appareil se désigne par son nom, par exemple `python3 eclairage_nuit.py guirlande exterieur` ; `--carte` ajoute son bouton au tableau de bord)
- `realtime/ha_maj.py` : mise à jour de Home Assistant en conteneur. Sans option : état des lieux (lecture seule). `--maj` : range
  l'ancienne version et le dossier dans `~/sauvegardes-ha`, installe la nouvelle, revient seule à l'ancienne en cas d'échec.
  `--suivi` : réaffiche le déroulement. `--retour` : revient à la version d'avant
- `realtime/agenda_etat.py` : dit quels agendas Home Assistant connaît, lesquels la carte du tableau de bord demande, et s'il arrive à lire leurs rendez-vous (lecture seule)
- `realtime/sapin_essai.py` : essai du sapin Govee H6840 en direct (couleur, luminosité, ses 12 effets) pour savoir ce qu'il sait vraiment faire ; ne modifie rien dans Home Assistant
- `realtime/sapin_setup.py` : donne à Home Assistant la couleur, le blanc réglable, la luminosité et les 12 effets du sapin Govee H6840 (sauvegarde, ajout du dossier `sapin/custom_components/govee_light_local` avant Home Assistant 2026.11, redémarrage, contrôle ; `--retirer` pour revenir en arrière), puis installe la carte « Sapin de Noël »
- `realtime/sapin_govee.py` : liste ce que le service en ligne de Govee sait lancer sur le sapin (scènes de l'appli, effets DIY enregistrés, instantanés) avec la clé API gratuite ; lecture seule
- `realtime/sapin_ambiances.py` : fabrique le fichier `packages/sapin.yaml` de Home Assistant (scripts `sapin_ambiance` et `sapin_scene`, commande vers le service Govee, dernière demande faite au sapin) ; écrit par `sapin_setup.py` une fois les scènes lues par `sapin_govee.py`
- `dashboard/sapin-noel-card.js` : carte « Sapin de Noël » du tableau de bord (sapin miniature animé LED par LED, marche/arrêt, ambiances, luminosité, vue détaillée) ; elle dit toujours ce que fait le vrai sapin et ce qui n'existe qu'à l'écran. Installée par `realtime/sapin_setup.py`

Logs : `journalctl -u jarvis-realtime -f` (micro du salon) et `journalctl -u jarvis-web -f` (tablette)

## Jarvis sur la tablette

Une page web avec un gros bouton : on appuie, on parle, Jarvis répond par le haut-parleur de la tablette.
Rien n'écoute en permanence. La page n'est visible que par les appareils connectés au réseau privé Tailscale.

### 1. Une seule fois, dans la console Tailscale (https://login.tailscale.com/admin)

- onglet **DNS** : MagicDNS activé, puis **Enable HTTPS** ;
- onglet **Machines** : sur la ligne du Pi, menu « … » → **Disable key expiry**. Sans cela le Pi sort du
  réseau privé au bout de 180 jours et la page ne s'ouvre plus. Faire de même pour la tablette.

### 2. Sur le Pi

```
cd ~/jarvis && git pull
sudo cp realtime/jarvis-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis-web
sudo systemctl restart jarvis-web
sudo systemctl try-restart jarvis-realtime
sleep 8; curl -sS http://127.0.0.1:8810/api/health; echo
tailscale serve status
```

- `try-restart jarvis-realtime` redémarre « Hey Jarvis » s'il tourne : il partage ses outils et ses sécurités
  (garage) avec la tablette et ne prend la nouvelle version qu'au redémarrage.
- `curl` doit afficher `{"ok": true}`. Sinon : `journalctl -u jarvis-web -n 30 --no-pager`.
- Regarder ce qu'affiche `tailscale serve status`, puis lancer **un seul** des deux blocs ci-dessous.

S'il affiche `No serve config` :

```
sudo tailscale serve --bg 8810
tailscale serve status
```

S'il affiche déjà une adresse `https://…` (le Pi publie déjà autre chose que Jarvis : ne pas le remplacer) :

```
sudo tailscale serve --bg --https=8443 8810
tailscale serve status
```

- Si un lien d'activation s'affiche : l'ouvrir, activer, puis relancer le même bloc.
- Le dernier `tailscale serve status` affiche l'adresse de Jarvis : `https://<nom-du-pi>.<xxxx>.ts.net`
  (avec le second bloc, c'est celle qui finit par `:8443`).

### 3. Sur la tablette (ou un téléphone)

1. Application Tailscale installée et connectée au même compte.
2. Android : Paramètres → rechercher « VPN » → roue dentée à côté de Tailscale → activer **VPN permanent**
   (Samsung : « VPN toujours activé »). Laisser « Bloquer les connexions sans VPN » **désactivé**.
   Sans ce réglage, Tailscale ne se reconnecte pas tout seul après un redémarrage de la tablette.
3. Ouvrir l'adresse `https://<nom-du-pi>.<xxxx>.ts.net` dans Chrome. La toute première ouverture peut prendre
   jusqu'à une minute (création du certificat).
4. Appuyer sur le rond, autoriser le micro **de façon permanente**, attendre le bip, parler.
5. Menu de Chrome (⋮) → « Installer et créer un raccourci » (sur un Chrome plus ancien : « Ajouter à l'écran
   d'accueil »), puis « Installer » : Jarvis devient une application avec son icône, qui s'ouvre en plein écran,
   sans barre d'adresse ni onglets. Sur iPhone : Safari → bouton Partager → « Sur l'écran d'accueil ».

### Mise à jour

```
cd ~/jarvis && git pull && sudo systemctl restart jarvis-web && sudo systemctl try-restart jarvis-realtime
```

Les deux programmes sont redémarrés : la tablette (jarvis-web) et « Hey Jarvis » (jarvis-realtime, s'il tourne)
partagent les mêmes outils et les mêmes sécurités ; un programme non redémarré garde l'ancienne version en mémoire.
Jarvis est indisponible quelques secondes et les minuteurs en cours sont perdus.

### Si ça ne marche pas

| Ce qui s'affiche | Cause probable |
|---|---|
| La page ne s'ouvre pas du tout | Tailscale déconnecté sur la tablette, ou Pi éteint |
| « Cette page ne fonctionne pas » (HTTP ERROR 502), ou « Le service Jarvis du Pi ne répond pas (erreur 502) » | service arrêté ou en train de démarrer sur le Pi : attendre 10 secondes ; sinon `sudo systemctl restart jarvis-web`, puis `journalctl -u jarvis-web -n 30 --no-pager` |
| « Impossible de joindre le Raspberry Pi » | Tailscale déconnecté sur la tablette, ou Pi éteint |
| « Le micro n'est autorisé que sur une adresse HTTPS » | page ouverte en `http://` : utiliser l'adresse `https://…ts.net` |
| « Micro refusé » | cadenas dans la barre d'adresse → Autorisations → Micro → Autoriser |
| « Clé OpenAI refusée », « Crédit OpenAI épuisé » | compte OpenAI : corriger la clé dans `realtime/config.env` puis `sudo systemctl restart jarvis-web && sudo systemctl try-restart jarvis-realtime` (le fichier n'est lu qu'au démarrage), ou recharger le crédit |
| Autre message rouge | le recopier, et regarder `journalctl -u jarvis-web -n 30 --no-pager` |

## « Hey Jarvis » dans l'application Home Assistant

Sans les mains : l'application Android de Home Assistant (2026.2.3 ou plus récente) écoute « Hey Jarvis » toute seule,
même écran éteint, puis passe la demande à l'assistant vocal de Home Assistant (2026.3 ou plus récent). Home Assistant
indique que cette fonction est encore « expérimentale ». Pas d'abonnement : l'écoute, les réponses et la voix utilisent
la clé OpenAI du `config.env`, facturée à l'usage.

### 1. Sur le Pi (une seule fois)

```bash
cd ~/jarvis && git pull && cd realtime && python3 assist_setup.py
```

Le script règle tout dans Home Assistant et affiche une ligne par étape :

- il ajoute l'intégration officielle « OpenAI » (avec la clé du `config.env`) et y met l'écoute en français,
  les consignes et la voix de Jarvis ;
- il crée l'assistant vocal « Jarvis » et le choisit par défaut. Les phrases simples (« allume la lumière du salon »)
  sont comprises directement par Home Assistant, les autres par OpenAI ;
- il donne à Jarvis de quoi ajouter des rendez-vous à l'agenda (Home Assistant ne sait que le lire à la voix) :
  un script « Jarvis : ajouter un rendez-vous », sur le même agenda que la page tablette (`CALENDAR_WRITE_ENTITY`) ;
- il met la porte de garage, le portail, les serrures et l'alarme **hors de portée de la voix**
  (le garage et le portail restent pilotables seulement si `ALLOW_GARAGE_OPEN=1`).

Il ne supprime rien et peut être relancé sans risque : il remet alors les réglages de Jarvis d'origine. Le relancer après
l'ajout d'un garage, d'un portail, d'une serrure ou d'une alarme : Home Assistant rend les nouveaux volets pilotables
par la voix d'office.

Voir l'état sans rien changer : `cd ~/jarvis/realtime && python3 assist_setup.py --etat`

Changer la voix (effet immédiat, seulement pour « Hey Jarvis » dans l'application ; le Jarvis du Pi et la page
« Jarvis sur la tablette » gardent la leur) :

```bash
cd ~/jarvis/realtime && python3 assist_setup.py --voix          # la liste des voix
cd ~/jarvis/realtime && python3 assist_setup.py --voix marin    # en essayer une, puis dire « Hey Jarvis, bonjour »
```

Voir où part le temps entre la fin de la phrase et la réponse (ne change aucun réglage ; fait fabriquer une courte
phrase d'essai à OpenAI, qui n'est jouée nulle part) : `cd ~/jarvis/realtime && python3 assist_setup.py --chrono`

Depuis Home Assistant 2026.12, le modèle d'OpenAI « réfléchit » avant chaque réponse : le script règle Jarvis sur des
réponses rapides et courtes (sans réflexion), et affiche ce qu'il remplace. Le débit de la voix et la réflexion se
règlent par `ASSIST_VITESSE` et `ASSIST_REFLEXION` dans `config.env` (voir `config.env.example`), puis
`python3 assist_setup.py`. Si Jarvis répond par une erreur après ce réglage, revenir aux réglages d'origine :

```bash
cd ~/jarvis/realtime && sed -i '/^ASSIST_REFLEXION=/d' config.env && printf '\nASSIST_REFLEXION=auto\n' >> config.env && python3 assist_setup.py
```

### 2. Sur la tablette, dans l'application Home Assistant

1. **Paramètres → Application compagnon → Assist pour Android**.
2. Toucher **Définir par défaut** et choisir Home Assistant comme assistant.
3. Activer **Activer la détection du mot d'activation**, autoriser le micro, choisir **Hey Jarvis**.
4. Dire « Hey Jarvis », attendre le signal, puis « allume la lumière du salon ».

Si la fenêtre qui s'ouvre attend du texte au lieu d'écouter : toucher le nom de l'assistant en haut de cette fenêtre et
choisir « Jarvis » (l'application reprend le dernier assistant utilisé).

### À savoir

- Ce que la voix peut piloter se choisit dans Home Assistant : **Paramètres → Assistants vocaux → Exposer**.
- Pour arrêter : éteindre **Activer la détection du mot d'activation** sur la tablette. Pour reprendre l'ancien assistant
  par défaut : Paramètres → Assistants vocaux, menu de l'assistant voulu.
- Pour enchaîner plusieurs demandes sans redire « Hey Jarvis » : mettre `ASSIST_SUITE=1` dans `config.env` et relancer
  le script. Jarvis termine alors par « Autre chose ? » et réécoute ; dire « non merci » pour finir. En échange, chaque
  demande passe par OpenAI (un peu plus lent). Activer, puis revenir en arrière :

  ```bash
  cd ~/jarvis/realtime && printf '\nASSIST_SUITE=1\n' >> config.env && python3 assist_setup.py
  cd ~/jarvis/realtime && sed -i 's/^ASSIST_SUITE=.*/ASSIST_SUITE=0/' config.env && python3 assist_setup.py
  ```
- Ce n'est pas le même moteur que la page « Jarvis sur la tablette » : la réponse arrive après quelques secondes, on ne
  peut pas couper la parole, et les mails, les annonces et « demande à Claude » n'y sont pas.
