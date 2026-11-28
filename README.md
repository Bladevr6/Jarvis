# Jarvis

Assistant vocal maison : « Hey Jarvis » → OpenAI Realtime → haut-parleur du Pi, avec pilotage de Home Assistant.

- `realtime/jarvis.py` : programme principal (micro, mot d'activation, session Realtime, lecture audio)
- `realtime/ha_tools.py` : outils Home Assistant (lister_appareils, etat, commander)
- `realtime/config.env.example` : réglages à copier en `config.env`
- `realtime/jarvis-realtime.service` : service systemd
- `realtime/web.py`, `realtime/web/` : Jarvis sur la tablette (appui pour parler, HTTPS via Tailscale), service `jarvis-web.service`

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
