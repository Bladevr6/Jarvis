# Tableau de bord Jarvis

Trois fichiers :

- `jarvis_theme.yaml` : thème sombre « verre fumé » (dossier `themes/` de HA)
- `jarvis_package.yaml` : helpers + scripts (annonce Alexa, bonne nuit, on part, mode cinéma)
- `jarvis.yaml` : le tableau de bord lui-même (à coller dans l'éditeur brut d'un nouveau tableau de bord)

## 1. Cartes HACS à installer (HACS → Frontend → Explorer)

- Bubble Card
- Mushroom
- button-card
- card-mod
- ApexCharts Card (optionnel, pour plus tard)

Après installation, recharger la page du navigateur (Ctrl+F5).

## 2. Copier le thème et le package sur le Pi

```
cd ~/jarvis && git pull
sudo mkdir -p /home/jarvis/ha/themes /home/jarvis/ha/packages
sudo cp dashboard/jarvis_theme.yaml /home/jarvis/ha/themes/jarvis.yaml
sudo cp dashboard/jarvis_package.yaml /home/jarvis/ha/packages/jarvis.yaml
```

Puis déclarer les deux dossiers dans `configuration.yaml` (une seule fois) :

```
sudo nano /home/jarvis/ha/configuration.yaml
```

Ajouter / compléter :

```yaml
frontend:
  themes: !include_dir_merge_named themes

homeassistant:
  packages: !include_dir_named packages
```

(si une ligne `homeassistant:` ou `frontend:` existe déjà, ajouter seulement la sous-ligne dedans).

Redémarrer HA : Paramètres → Système → Redémarrer. Ensuite, dans le profil utilisateur (clic sur le
nom en bas à gauche) → Thème : choisir **Jarvis**, mode sombre.

## 3. Créer le tableau de bord

Paramètres → Tableaux de bord → **Ajouter un tableau de bord** → « Nouveau tableau de bord à partir
de zéro », titre `Jarvis`, icône `mdi:robot-outline`. L'ouvrir → crayon (en haut à droite) → menu ⋮ →
**Éditeur de configuration brute** → tout effacer, coller le contenu de `jarvis.yaml` → Enregistrer.

Pour afficher le fichier sur le Pi afin de le copier : `cat ~/jarvis/dashboard/jarvis.yaml`
(ou l'ouvrir sur GitHub depuis le PC et copier).

## 4. À adapter

- `person.jose` / `person.maman` : vos vraies entités `person.*` (Paramètres → Personnes), avec une
  photo chacune.
- `camera.*` : noms réels des caméras Blink.
- `todo.liste_de_courses` : créer une liste de tâches (Paramètres → Appareils et services → Helpers →
  Créer → Liste de tâches locale, nom « Liste de courses »).
- Bouton « Parler à Jarvis » : remplacer `https://ADRESSE-DE-JARVIS.ts.net/` (présente **deux fois** dans
  `jarvis.yaml`) par l'adresse affichée par `tailscale serve status` sur le Pi (voir « Jarvis sur la tablette »
  dans le README principal). Cette adresse est privée : ne pas l'enregistrer dans le dépôt. Un `git pull` ne met pas à jour le tableau de bord : il faut recoller `jarvis.yaml` dans l'éditeur
  de configuration brute.
- Les boutons ajoutés par `eclairage_nuit.py … --carte` (une prise ou une lumière réglée du coucher au lever du
  soleil) ne sont pas dans `jarvis.yaml` : après l'avoir recollé, relancer la même commande pour les remettre
  à leur place (sans risque : rien n'est ajouté deux fois).

## 5. Carte du sapin extérieur

Une carte maison (aucune installation HACS) : un sapin dessiné dans la neige dont les LED s'allument et
clignotent quand le sapin est allumé, avec le bouton Allumer/Éteindre. Toucher le sapin l'allume ou l'éteint aussi.
Selon ce que sait faire le sapin, la carte ajoute la luminosité, les couleurs et la liste des animations.
Elle marche avec une lumière (`light.*`, par exemple une guirlande Govee, Twinkly, Hue…) comme avec une simple
prise connectée (`switch.*`) : dans ce cas, seulement allumer/éteindre.

### Installation (une seule fois)

Sur le Pi :

```
cd ~/jarvis && git pull
sudo mkdir -p /home/jarvis/ha/www
sudo cp dashboard/www/sapin-card.js /home/jarvis/ha/www/
```

Si le dossier `www` n'existait pas encore, redémarrer Home Assistant (Paramètres → Système → Redémarrer).

Puis dans Home Assistant : **Paramètres → Tableaux de bord → menu ⋮ (en haut à droite) → Ressources →
Ajouter une ressource** :

- URL : `/local/sapin-card.js?v=1`
- Type : **Module JavaScript**

(si « Ressources » n'apparaît pas : profil utilisateur → activer le **mode avancé**).

Recoller ensuite `jarvis.yaml` dans l'éditeur de configuration brute, et recharger la page (Ctrl+F5 ;
sur la tablette, fermer et rouvrir l'application).

### Régler la carte

Dans `jarvis.yaml`, remplacer `light.sapin_exterieur` par la vraie entité du sapin
(Paramètres → Appareils et services → Entités, chercher « sapin »). Si l'entité est fausse, la carte l'affiche
en rouge. Options en plus, toutes facultatives :

```yaml
- type: custom:sapin-card
  entity: light.sapin_exterieur
  name: Sapin extérieur
  power_entity: sensor.sapin_puissance        # consommation en W, si la prise la mesure
  couleur_led: "#ffc77a"                      # couleur des LED dessinées pour une prise (sinon multicolore)
  # Réglages Govee comme sur la vidéo, s'ils existent :
  scene_entity: select.sapin_scene
  music_switch: switch.sapin_music_mode
  music_mode_entity: select.sapin_music_mode
  sensitivity_entity: number.sapin_music_sensitivity
  refresh_entity: button.sapin_refresh_scenes
  # Ou n'importe quelle autre entité (select, switch, number, button, script) :
  extras:
    - entity: switch.sapin_minuterie
      name: Minuterie
```

### Mise à jour de la carte

```
cd ~/jarvis && git pull && sudo cp dashboard/www/sapin-card.js /home/jarvis/ha/www/
```

Puis dans Ressources, changer la fin de l'URL (`?v=1` → `?v=2`, etc.) pour que la tablette prenne la nouvelle version.
