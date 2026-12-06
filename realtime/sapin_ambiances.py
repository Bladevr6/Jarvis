"""Sapin Govee H6840 : fabrique le fichier de réglages Home Assistant des ambiances et des scènes Govee.

Ce fichier (un « package ») est écrit dans le dossier packages de Home Assistant par sapin_setup.py. Il contient :
  - la commande qui lance une scène par le service en ligne de Govee (clé dans secrets.yaml) ;
  - script.sapin_scene    : lance une scène de l'appli Govee ou un effet DIY enregistré, par son nom ;
  - script.sapin_ambiance : lance une des dix ambiances de la carte (c'est lui que Jarvis utilise à la voix) ;
  - de quoi retenir la dernière demande faite au sapin, pour que la carte l'affiche sur tous les écrans ;
  - une automatisation qui note quand la couleur du sapin a été changée sans passer par les ambiances.
Home Assistant ne peut pas relire la scène que joue le sapin : tout ceci retient ce qui lui a été DEMANDÉ.
"""
import json
import re
import unicodedata

ENTITE = "light.h6840"
MODELE = "H6840"
ACTUELLE, SCENE_GOVEE = "Couleur actuelle", "Scène Govee"   # états du choix d'ambiance hors des dix ambiances

# Les dix ambiances de la carte : nom, scène Govee qui lui ressemble le plus par son nom (None : aucune),
# réglage de repli envoyé par le réseau de la maison, et nom de ce repli. Les couleurs sont celles de la carte.
# Un effet DIY enregistré dans l'appli Govee sous le nom exact d'une ambiance passe avant tout le reste.
AMBIANCES = [
    ("Arc-en-ciel", "Rainbow", {"rgb_color": [255, 45, 45]}, "rouge uni"),
    ("Balle rebondissante", None, {"rgb_color": [70, 140, 255]}, "bleu uni"),
    ("Noël traditionnel", "Classic Christmas", {"rgb_color": [30, 200, 70]}, "vert uni"),
    ("Aurore boréale", "Aurora", {"rgb_color": [40, 225, 140]}, "vert émeraude uni"),
    ("Cascade", "Meteor Fall", {"rgb_color": [70, 160, 255]}, "bleu glacier uni"),
    ("Vague tournante", "Wave", {"rgb_color": [255, 70, 160]}, "rose uni"),
    ("Blanc chaud", None, {"color_temp_kelvin": 2700}, "blanc chaud uni"),
    ("Neige", "Snowfall", {"color_temp_kelvin": 6500}, "blanc froid uni"),
    ("Multicolore", "Colorful", None, None),
    ("Respiration", None, {"rgb_color": [40, 225, 140]}, "vert émeraude uni"),
]
# Scènes que le sapin sait aussi jouer sans Internet (effets de l'intégration Govee locale)
EFFETS_LOCAUX = {
    "Rainbow": "rainbow", "Meteor": "meteor", "Star": "star", "Bubble": "bubble", "Valentine's Day": "valentines_day",
    "Stack": "stack", "Lottery Machine": "lottery_machine", "Countdown": "countdown", "Ring Toss": "ring_toss",
    "Dodging": "dodging", "Poker": "poker", "Aircraft Battle": "aircraft_battle",
}


def simplifier(texte):
    """« Noël traditionnel » -> « noel_traditionnel » : pour comparer deux noms sans s'arrêter aux accents."""
    sans_accent = unicodedata.normalize("NFD", str(texte).lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", sans_accent).strip("_")


def scenes_du_sapin(liste):
    """{nom affiché: comment la lancer} à partir de la liste lue par sapin_govee.py (scènes de l'appli, puis DIY)."""
    scenes = {}
    for s in liste.get("scenes", []):
        if s["name"] not in scenes:   # Govee donne parfois deux fois le même nom : on garde la première
            scenes[s["name"]] = {"instance": "lightScene", "valeur": s["value"]}
            if s["name"] in EFFETS_LOCAUX:
                scenes[s["name"]]["effet"] = EFFETS_LOCAUX[s["name"]]
    for d in liste.get("diy", []):
        scenes[f"{d['name']} (DIY)"] = {"instance": "diyScene", "valeur": d["value"]}
    return scenes


def ambiances_du_sapin(scenes):
    """{ambiance: ce que reçoit le vrai sapin} et le texte court de chacune pour les menus."""
    diy = {simplifier(nom[:-6]): nom for nom in scenes if nom.endswith(" (DIY)")}
    table, libelles = {}, []
    for nom, scene, repli, nom_repli in AMBIANCES:
        choisie = diy.get(simplifier(nom)) or (scene if scene in scenes else None)
        if choisie:
            table[nom] = {"scene": choisie}
            court = ("effet DIY " if choisie.endswith(" (DIY)") else "scène Govee ") + choisie.replace(" (DIY)", "")
        elif repli:
            table[nom] = {"lumiere": repli, "dit": nom_repli}
            court = nom_repli
        else:
            table[nom] = {}
            court = "écran seulement"
        libelles.append({"value": nom, "label": f"{nom} — {court}"})
    return table, libelles


def j(valeur):
    """Une valeur écrite en JSON : c'est aussi du YAML, sans surprise de guillemets ni d'accents."""
    return json.dumps(valeur, ensure_ascii=False)


def construire(liste, adresse="https://openapi.api.govee.com", entite=ENTITE):
    """Le texte du package Home Assistant, d'après la liste des scènes du sapin (sapin_govee.json)."""
    scenes = scenes_du_sapin(liste)
    ambiances, libelles = ambiances_du_sapin(scenes)
    remplacements = {
        "@MODELE@": MODELE, "@ENTITE@": entite, "@ACTUELLE@": ACTUELLE, "@SCENE_GOVEE@": SCENE_GOVEE,
        "@ADRESSE@": adresse.rstrip("/"), "@SKU@": j(liste["sku"]), "@APPAREIL@": j(liste["device"]),
        "@OPTIONS_AMBIANCE@": j([ACTUELLE, SCENE_GOVEE] + [a[0] for a in AMBIANCES]),
        "@NOMS_SCENES@": j(list(scenes)), "@SCENES@": j(scenes), "@LIBELLES@": j(libelles), "@AMBIANCES@": j(ambiances),
    }
    texte = GABARIT
    for repere, valeur in remplacements.items():
        texte = texte.replace(repere, valeur)
    return texte


# Les repères @...@ sont remplacés par construire(). Tout le reste est du YAML Home Assistant ordinaire.
GABARIT = r"""# Sapin de Noël Govee @MODELE@ : ambiances, scènes Govee, dernière demande.
# Fichier écrit par realtime/sapin_setup.py d'après la liste lue par sapin_govee.py : ne pas le modifier à la main.
# Pour tout retirer : supprimer ce fichier puis redémarrer Home Assistant.

rest_command:
  sapin_govee:
    url: @ADRESSE@/router/api/v1/device/control
    method: post
    timeout: 15
    content_type: application/json
    headers:
      Govee-API-Key: !secret govee_api_key
    payload: >-
      {"requestId": "ha-{{ now().timestamp() | int }}", "payload": {"sku": @SKU@, "device": @APPAREIL@,
      "capability": {"type": "devices.capabilities.dynamic_scene", "instance": "{{ instance }}", "value": {{ valeur | tojson }}}}}

input_select:
  sapin_ambiance:
    name: Ambiance du sapin
    icon: mdi:pine-tree
    options: @OPTIONS_AMBIANCE@

input_text:
  sapin_scene:
    name: Sapin - scène Govee demandée
    max: 100
  sapin_reel:
    name: Sapin - dernière demande
    max: 255

input_datetime:
  sapin_demande:
    name: Sapin - heure de la dernière demande
    has_date: true
    has_time: true

script:
  sapin_scene:
    alias: "Sapin : scène Govee"
    icon: mdi:pine-tree
    description: >-
      Lance sur le sapin de Noël du jardin une scène de l'appli Govee ou un effet DIY enregistré, par son nom.
      Une douzaine sont jouées par le réseau de la maison, les autres passent par le service en ligne de Govee.
    mode: queued
    fields:
      scene:
        name: Scène
        required: true
        selector: {"select": {"mode": "dropdown", "options": @NOMS_SCENES@}}
      ambiance:
        name: Ambiance affichée
        description: Rempli seulement par le script des ambiances.
        selector:
          text:
    variables:
      scenes: @SCENES@
    sequence:
      - variables:
          choix: "{{ scenes.get(scene) }}"
          affichee: "{{ ambiance | default('@SCENE_GOVEE@', true) }}"
      - if: "{{ choix is none }}"
        then:
          - variables:
              reponse: >-
                {{ {"erreur": "Le sapin ne connaît pas la scène " ~ scene ~ "."} }}
          - stop: Scène inconnue
            response_variable: reponse
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_demande}
        data: {timestamp: "{{ now().timestamp() }}"}
      - if: "{{ 'effet' in choix }}"
        then:
          - action: light.turn_on
            target: {entity_id: @ENTITE@}
            data: {effect: "{{ choix.effet }}"}
        else:
          - if: "{{ state_attr('@ENTITE@', 'effect') not in (none, 'none') }}"
            then:   # Home Assistant oublie ainsi l'effet local en cours, que la scène Govee va remplacer
              - action: light.turn_on
                target: {entity_id: @ENTITE@}
                data: {effect: none}
              - delay: {milliseconds: 600}
          - if: "{{ not is_state('@ENTITE@', 'on') }}"
            then:
              - action: light.turn_on
                target: {entity_id: @ENTITE@}
              - delay: {seconds: 1}
          - action: rest_command.sapin_govee
            data:
              instance: "{{ choix.instance }}"
              valeur: "{{ choix.valeur }}"
            response_variable: retour
            continue_on_error: true
          - if: "{{ retour is not defined or retour.status != 200 or (retour.content.code | default(200)) != 200 }}"
            then:
              - variables:
                  reponse: >-
                    {{ {"erreur": "Le service en ligne de Govee n'a pas accepté la scène " ~ scene
                    ~ " (Internet coupé, ou trop de demandes). Le sapin n'a pas changé."} }}
              - stop: Govee n'a pas répondu
                response_variable: reponse
      - variables:
          fait: >-
            {{ ("effet « " ~ scene ~ " » du sapin (par le réseau de la maison)") if "effet" in choix
            else ("scène Govee « " ~ scene ~ " » (par Internet)") }}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_scene}
        data: {value: "{{ scene }}"}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_reel}
        data: {value: "{{ fait }}"}
      - action: input_select.select_option
        target: {entity_id: input_select.sapin_ambiance}
        data: {option: "{{ affichee }}"}
      - variables:
          reponse: >-
            {{ {"fait": "Le sapin a reçu : " ~ fait ~ "."} }}
      - stop: Fait
        response_variable: reponse

  sapin_ambiance:
    alias: "Sapin : ambiance"
    icon: mdi:pine-tree
    description: >-
      Change l'ambiance lumineuse du sapin de Noël du jardin : arc-en-ciel, balle rebondissante, Noël traditionnel, aurore
      boréale, cascade, vague tournante, blanc chaud, neige, multicolore, respiration. À utiliser quand on demande
      une ambiance du sapin : « active l'arc-en-ciel », « mets la balle rebondissante », « mode Noël traditionnel ».
      La réponse dit ce que le vrai sapin fait réellement : le répéter tel quel, sans rien ajouter.
    mode: queued
    fields:
      ambiance:
        name: Ambiance
        required: true
        selector: {"select": {"mode": "dropdown", "options": @LIBELLES@}}
    variables:
      ambiances: @AMBIANCES@
    sequence:
      - variables:
          choix: "{{ ambiances.get(ambiance) }}"
      - if: "{{ choix is none }}"
        then:
          - variables:
              reponse: >-
                {{ {"erreur": "Ambiance inconnue : " ~ ambiance ~ "."} }}
          - stop: Ambiance inconnue
            response_variable: reponse
      - if: "{{ 'scene' in choix }}"
        then:
          - action: script.sapin_scene
            data:
              scene: "{{ choix.scene }}"
              ambiance: "{{ ambiance }}"
            response_variable: reponse
          - stop: Fait
            response_variable: reponse
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_demande}
        data: {timestamp: "{{ now().timestamp() }}"}
      - if: "{{ 'lumiere' in choix and 'rgb_color' in choix.lumiere }}"
        then:
          - action: light.turn_on
            target: {entity_id: @ENTITE@}
            data: {rgb_color: "{{ choix.lumiere.rgb_color }}"}
      - if: "{{ 'lumiere' in choix and 'color_temp_kelvin' in choix.lumiere }}"
        then:
          - action: light.turn_on
            target: {entity_id: @ENTITE@}
            data: {color_temp_kelvin: "{{ choix.lumiere.color_temp_kelvin }}"}
      - variables:
          fait: >-
            {{ (choix.dit ~ " ; l'animation « " ~ ambiance ~ " » n'existe qu'à l'écran") if "lumiere" in choix
            else ("rien de changé ; l'animation « " ~ ambiance ~ " » n'existe qu'à l'écran") }}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_scene}
        data: {value: ""}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_reel}
        data: {value: "{{ fait }}"}
      - action: input_select.select_option
        target: {entity_id: input_select.sapin_ambiance}
        data: {option: "{{ ambiance }}"}
      - variables:
          reponse: >-
            {{ {"fait": "Le sapin a reçu : " ~ fait ~ "."} }}
      - stop: Fait
        response_variable: reponse

automation:
  - id: sapin_regle_ailleurs
    alias: "Sapin : réglé ailleurs"
    description: >-
      Quand la couleur ou l'effet du sapin change sans passer par les ambiances (autre carte, « mets le sapin en
      bleu »...), la carte du sapin revient sur « @ACTUELLE@ ». Créé par sapin_setup.py.
    mode: single
    triggers:
      - {trigger: state, entity_id: @ENTITE@, attribute: rgb_color}
      - {trigger: state, entity_id: @ENTITE@, attribute: color_temp_kelvin}
      - {trigger: state, entity_id: @ENTITE@, attribute: effect}
    conditions:
      - condition: template
        value_template: >-
          {{ trigger.from_state is not none and trigger.from_state.state == 'on' and trigger.to_state.state == 'on'
          and not is_state('input_select.sapin_ambiance', '@ACTUELLE@')
          and now().timestamp() - (state_attr('input_datetime.sapin_demande', 'timestamp') | float(0)) > 45 }}
    actions:
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_scene}
        data: {value: ""}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_reel}
        data: {value: ""}
      - action: input_select.select_option
        target: {entity_id: input_select.sapin_ambiance}
        data: {option: "@ACTUELLE@"}
"""
