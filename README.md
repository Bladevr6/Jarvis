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
sleep 8; curl -sS http://127.0.0.1:8810/api/health; echo
tailscale serve status
sudo tailscale serve --bg 8810
tailscale serve status
```

- `curl` doit afficher `{"ok": true}`. Sinon : `journalctl -u jarvis-web -n 30 --no-pager`.
- Le premier `tailscale serve status` doit afficher `No serve config`. S'il montre déjà une adresse `https://…`,
  ne pas la remplacer : utiliser `sudo tailscale serve --bg --https=8443 8810` (l'adresse finit alors par `:8443/`).
- Si `tailscale serve` affiche un lien d'activation : l'ouvrir, activer, puis relancer la commande.
- Le second `tailscale serve status` affiche l'adresse de Jarvis : `https://<nom-du-pi>.<xxxx>.ts.net`.

### 3. Sur la tablette (ou un téléphone)

1. Application Tailscale installée et connectée au même compte.
2. Android : Paramètres → rechercher « VPN » → roue dentée à côté de Tailscale → activer **VPN permanent**
   (Samsung : « VPN toujours activé »). Laisser « Bloquer les connexions sans VPN » **désactivé**.
   Sans ce réglage, Tailscale ne se reconnecte pas tout seul après un redémarrage de la tablette.
3. Ouvrir l'adresse `https://<nom-du-pi>.<xxxx>.ts.net` dans Chrome. La toute première ouverture peut prendre
   jusqu'à une minute (création du certificat).
4. Appuyer sur le rond, autoriser le micro **de façon permanente**, attendre le bip, parler.
5. Menu de Chrome → « Ajouter à l'écran d'accueil » pour avoir Jarvis comme une application.

### Mise à jour

```
cd ~/jarvis && git pull && sudo systemctl restart jarvis-web
```

### Si ça ne marche pas

| Ce qui s'affiche | Cause probable |
|---|---|
| La page ne s'ouvre pas du tout | Tailscale déconnecté sur la tablette, ou Pi éteint |
| « Impossible de joindre le Raspberry Pi » | idem, ou service arrêté : `sudo systemctl restart jarvis-web` |
| « Le micro n'est autorisé que sur une adresse HTTPS » | page ouverte en `http://` : utiliser l'adresse `https://…ts.net` |
| « Micro refusé » | cadenas dans la barre d'adresse → Autorisations → Micro → Autoriser |
| « Clé OpenAI refusée », « Crédit OpenAI épuisé » | compte OpenAI : clé dans `config.env`, ou recharger le crédit |
| Autre message rouge | le recopier, et regarder `journalctl -u jarvis-web -n 30 --no-pager` |
