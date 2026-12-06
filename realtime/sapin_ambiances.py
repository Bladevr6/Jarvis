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
    ("Noël traditionnel", "Christmas", {"rgb_color": [30, 200, 70]}, "vert uni"),   # « Classic Christmas » n'a rien fait sur le vrai sapin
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
    """{nom affiché: comment la lancer} à partir de la liste lue par sapin_govee.py (scènes de l'appli, puis DIY).
    Deux scènes de même nom sont numérotées ; un nom que Home Assistant prendrait pour un gabarit est écarté."""
    scenes = {}

    def ajouter(nom, lancement):
        nom = " ".join(str(nom).split())[:90]
        if not nom or any(marque in nom for marque in ("{{", "{%", "{#")):
            return
        libre, n = nom, 2
        while libre in scenes:
            libre, n = f"{nom} ({n})", n + 1
        scenes[libre] = lancement

    for s in liste.get("scenes", []):
        lancement = {"instance": "lightScene", "valeur": s["value"]}
        if s["name"] in EFFETS_LOCAUX and s["name"] not in scenes:
            lancement["effet"] = EFFETS_LOCAUX[s["name"]]
        ajouter(s["name"], lancement)
    for d in liste.get("diy", []):
        ajouter(f"{' '.join(str(d['name']).split())[:80]} (DIY)", {"instance": "diyScene", "valeur": d["value"]})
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
# Pour tout retirer : python3 sapin_setup.py --retirer (ou supprimer ce fichier puis redémarrer Home Assistant).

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
    max: 255
  sapin_reel:
    name: Sapin - dernière demande
    max: 255

input_datetime:
  sapin_demande:
    name: Sapin - heure de la dernière demande aboutie
    has_date: true
    has_time: true
  sapin_marque:
    name: Sapin - marque des scripts (usage interne)
    has_date: true
    has_time: true

script:
  sapin_scene:
    alias: "Sapin : scène Govee"
    icon: mdi:pine-tree
    description: >-
      Lance sur le sapin de Noël du jardin une scène de l'appli Govee ou un effet DIY enregistré, par son nom.
      Une douzaine sont envoyées par le réseau de la maison, les autres passent par le service en ligne de Govee.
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
          etait_allume: "{{ is_state('@ENTITE@', 'on') }}"
      - if: "{{ choix is none }}"
        then:
          - variables:
              reponse: >-
                {{ {"erreur": "Le sapin ne connaît pas la scène " ~ scene ~ "."} }}
          - stop: Scène inconnue
            response_variable: reponse
      - if: "{{ states('@ENTITE@') in ('unavailable', 'unknown') }}"
        then:   # Home Assistant ignorerait la demande sans rien dire : on ne note pas une demande jamais partie
          - variables:
              reponse: >-
                {{ {"erreur": "Home Assistant ne joint pas le sapin (débranché ou hors Wi-Fi) : rien ne lui a été envoyé."} }}
          - stop: Sapin injoignable
            response_variable: reponse
      # La marque dit à l'automatisation « réglé ailleurs » que les changements qui suivent viennent d'ici
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_marque}
        data: {timestamp: "{{ now().timestamp() }}"}
      - if: "{{ 'effet' in choix }}"
        then:
          - action: light.turn_on
            target: {entity_id: @ENTITE@}
            data: {effect: "{{ choix.effet }}"}
          - if: "{{ state_attr('@ENTITE@', 'effect') != choix.effet }}"
            then:
              - variables:
                  reponse: >-
                    {{ {"erreur": "Home Assistant n'a pas pu envoyer l'effet " ~ scene ~ " au sapin. Rien n'a été noté."} }}
              - stop: Effet refusé
                response_variable: reponse
        else:
          - if: "{{ not etait_allume }}"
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
          - if: >-
              {{ retour is not defined or retour.status != 200 or retour.content is not mapping
              or retour.content.code | default(0) != 200 }}
            then:
              - if: "{{ not etait_allume }}"
                then:   # il était éteint : on le remet comme il était
                  - action: light.turn_off
                    target: {entity_id: @ENTITE@}
              - variables:
                  reponse: >-
                    {% set statut = retour.status if retour is defined else 0 %}
                    {% set dit = (retour.content.msg | default(retour.content.message | default("", true), true))
                    if retour is defined and retour.content is mapping else "" %}
                    {{ {"erreur": ("La clé Govee est refusée : relancer sapin_govee.py sur le Pi."
                    if statut in (401, 403) else
                    "Govee demande d'attendre (trop de demandes rapprochées) : réessayer dans une minute. Le sapin n'a pas changé."
                    if statut == 429 else
                    "Le service en ligne de Govee ne répond pas (Internet coupé ?). Le sapin n'a pas changé."
                    if statut == 0 else
                    "Govee a refusé la scène " ~ scene ~ " (réponse " ~ statut ~ " " ~ dit ~ "). Le sapin n'a pas changé.")} }}
              - stop: Govee n'a pas lancé la scène
                response_variable: reponse
      - variables:
          fait: >-
            {{ ("effet « " ~ scene ~ " », par le réseau de la maison") if "effet" in choix
            else ("scène Govee « " ~ scene ~ " », par Internet (acceptée par Govee)") }}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_scene}
        data: {value: "{{ scene }}"}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_reel}
        data: {value: "{{ fait }}"}
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_demande}
        data: {timestamp: "{{ now().timestamp() }}"}
      - action: input_select.select_option
        target: {entity_id: input_select.sapin_ambiance}
        data: {option: "{{ affichee }}"}
      - variables:
          reponse: >-
            {{ {"fait": "Demandé au sapin : " ~ fait ~ "."} }}
      - stop: Fait
        response_variable: reponse

  sapin_ambiance:
    alias: "Sapin : ambiance"
    icon: mdi:pine-tree
    description: >-
      Change l'ambiance lumineuse du sapin de Noël du jardin : arc-en-ciel, balle rebondissante, Noël traditionnel,
      aurore boréale, cascade, vague tournante, blanc chaud, neige, multicolore, respiration. À utiliser quand on
      demande une ambiance du sapin : « active l'arc-en-ciel », « mets la balle rebondissante », « mode Noël
      traditionnel ». La réponse dit ce qui a été demandé au sapin, ou pourquoi rien n'est parti : la répéter telle
      quelle, sans rien ajouter. Home Assistant ne peut pas vérifier ce que le sapin joue ensuite.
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
      - if: "{{ states('@ENTITE@') in ('unavailable', 'unknown') }}"
        then:
          - variables:
              reponse: >-
                {{ {"erreur": "Home Assistant ne joint pas le sapin (débranché ou hors Wi-Fi) : rien ne lui a été envoyé."} }}
          - stop: Sapin injoignable
            response_variable: reponse
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_marque}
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
            {{ (choix.dit ~ ", par le réseau de la maison ; l'animation « " ~ ambiance ~ " » n'existe qu'à l'écran")
            if "lumiere" in choix else ("rien de changé sur le sapin ; l'animation « " ~ ambiance ~ " » n'existe qu'à l'écran") }}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_scene}
        data: {value: ""}
      - action: input_text.set_value
        target: {entity_id: input_text.sapin_reel}
        data: {value: "{{ fait }}"}
      - action: input_datetime.set_datetime
        target: {entity_id: input_datetime.sapin_demande}
        data: {timestamp: "{{ now().timestamp() }}"}
      - action: input_select.select_option
        target: {entity_id: input_select.sapin_ambiance}
        data: {option: "{{ ambiance }}"}
      - variables:
          reponse: >-
            {{ {"fait": "Demandé au sapin : " ~ fait ~ "."} }}
      - stop: Fait
        response_variable: reponse

automation:
  - id: sapin_regle_ailleurs
    alias: "Sapin : réglé ailleurs"
    description: >-
      Quand la couleur ou l'effet du sapin est changé sans passer par les ambiances (autre carte, « mets le sapin en
      bleu », appli Govee vue par Home Assistant), la carte du sapin revient sur « @ACTUELLE@ ». Créé par sapin_setup.py.
    mode: single
    max_exceeded: silent
    triggers:
      # une couleur ou un effet demandé au sapin par Home Assistant, d'où que vienne la demande
      - trigger: event
        event_type: call_service
        event_data: {domain: light, service: turn_on}
        id: commande
      # une couleur que Home Assistant relit différente sur le sapin
      - {trigger: state, entity_id: @ENTITE@, attribute: rgb_color, id: relu}
      - {trigger: state, entity_id: @ENTITE@, attribute: color_temp_kelvin, id: relu}
    conditions:
      - condition: template
        value_template: "{{ not is_state('input_select.sapin_ambiance', '@ACTUELLE@') }}"
      - condition: template
        value_template: >-
          {% set marque = states.input_datetime.sapin_marque %}
          {% set nous = marque.context.id if marque else '' %}
          {% if trigger.id == 'commande' %}
            {% set d = trigger.event.data.service_data | default({}, true) %}
            {% set cibles = d.entity_id | default([], true) %}
            {% set cibles = [cibles] if cibles is string else cibles %}
            {{ '@ENTITE@' in cibles and trigger.event.context.id != nous
               and d.keys() | select('in', ['rgb_color', 'color_temp_kelvin', 'effect', 'hs_color', 'xy_color', 'color_name',
               'kelvin', 'color_temp', 'rgbw_color', 'rgbww_color', 'white']) | list | count > 0 }}
          {% else %}
            {% set c = trigger.to_state.context %}
            {{ trigger.from_state is not none and trigger.from_state.state == 'on' and trigger.to_state.state == 'on'
               and c.id != nous
               and (c.user_id is not none or c.parent_id is not none
               or now().timestamp() - (state_attr('input_datetime.sapin_marque', 'timestamp') | float(0)) > 45) }}
          {% endif %}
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
