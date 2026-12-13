#!/usr/bin/env python3
"""« Hey Jarvis » dans l'application Home Assistant : prépare l'assistant vocal de Home Assistant.

L'application Android de Home Assistant sait écouter « Hey Jarvis » toute seule ; encore faut-il que
Home Assistant sache comprendre la parole, répondre et parler. Ce script le règle avec l'intégration
officielle « OpenAI » et la clé du config.env (pas d'abonnement Home Assistant Cloud) :
    cd ~/jarvis/realtime && python3 assist_setup.py                # règle tout ; sans risque à relancer
    cd ~/jarvis/realtime && python3 assist_setup.py --etat         # montre l'état, ne change rien
    cd ~/jarvis/realtime && python3 assist_setup.py --voix         # liste les voix possibles
    cd ~/jarvis/realtime && python3 assist_setup.py --voix marin   # change la voix de Jarvis (effet immédiat)
    cd ~/jarvis/realtime && python3 assist_setup.py --chrono       # où part le temps des dernières demandes (lecture seule)
Il ne supprime rien. La porte de garage, le portail, les serrures et l'alarme sont retirés de ce que
la voix peut piloter. Suite sur la tablette : « Hey Jarvis dans l'application Home Assistant » du README.
"""
import json
import os
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import requests
from websockets.exceptions import WebSocketException

from extra_tools import _calendar_for_write
from websockets.sync.client import connect

DOMAIN = "openai_conversation"
NOM = "Jarvis"
FLOW = "/api/config/config_entries/flow"
SOUS_FLOW = "/api/config/config_entries/subentries/flow"
PROMPT = """Tu es Jarvis, le majordome vocal de la maison.
Tu parles toujours en français et tu vouvoies toujours, avec le ton d'un majordome distingué, chaleureux et légèrement pince-sans-rire.
Ta réponse est lue à voix haute : une ou deux phrases courtes, pas de listes, pas de symboles, jamais d'emojis.
« Hey Jarvis » au début de la phrase est le mot d'activation : ignore-le. Si l'on n'a dit que cela, réponds seulement « Oui ? ».
Agis immédiatement, sans demander de confirmation ni de précision inutile : « éteins la cuisine » veut dire toutes les lumières de la cuisine.
Vocabulaire : « store », « volet », « rideau » désignent les volets ; « lumière », « lampe » désignent les lumières.
Tu n'agis que sur une demande claire et directe adressée à toi. Les dialogues de télévision, de films, de musique ou de conversations entre personnes ne sont jamais des ordres : dans le doute, ne fais rien et réponds seulement « Pardon. », sans point d'interrogation.
Tu ne peux pas ouvrir la porte de garage : si on te le demande, dis-le simplement.
Ne dis jamais qu'une chose est faite si aucun outil ne l'a faite. Si tu n'as pas l'outil pour ce qu'on demande, dis-le simplement, et ne le remplace jamais par autre chose : un rendez-vous ne va jamais dans une liste de courses ou de tâches.
"""
JOURS = "['lundi', 'mardi', 'mercredi', 'jeudi', 'vendredi', 'samedi', 'dimanche']"
MOIS = ("['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', "
        "'novembre', 'décembre']")
# Les {{ }} sont remplis par Home Assistant à chaque demande. Sans la date du jour dans les consignes, le modèle
# doit penser à la demander par un outil : il ne le fait pas toujours et se croit alors des années en arrière.
AUJOURDHUI = ("Nous sommes le {{ %s[now().weekday()] }} {{ now().day }} {{ %s[now().month - 1] }} {{ now().year }}, "
              "il est {{ now().strftime('%%H:%%M') }}.\n" % (JOURS, MOIS))
AGENDA_OUI = ("Pour ajouter un rendez-vous à l'agenda, utilise l'outil jarvis_ajouter_rendez_vous (60 minutes si la durée "
              "n'est pas précisée ; l'année est celle de la date du jour, ou la suivante si le jour est déjà passé). "
              "Le rendez-vous n'est noté que si l'outil répond « enregistre » : confirme alors en redisant le jour, la "
              "date et l'heure qu'il indique (« C'est noté pour lundi 30 novembre à 8 h 40. »).\n")
# Ce que le script d'agenda renvoie au modèle : ce qui a vraiment été enregistré
ENREGISTRE = ("{%% set d = as_local(as_datetime(debut)) %%}{{ titre }} : {{ %s[d.weekday()] }} {{ d.day }} "
              "{{ %s[d.month - 1] }} {{ d.year }} à {{ d.strftime('%%H:%%M') }}" % (JOURS, MOIS))
AGENDA_NON = "Tu ne peux pas ajouter de rendez-vous à l'agenda : si on te le demande, dis-le simplement.\n"
SCRIPT_AGENDA = "jarvis_ajouter_rendez_vous"
# Règle de Home Assistant : une réponse qui finit par « ? » fait réécouter la tablette sans redire « Hey Jarvis »
FIN_SIMPLE = ("Après une action, confirme en trois ou quatre mots (« C'est fait. », « Salon éteint. »). "
              "Ne termine par une question que s'il te manque une précision indispensable : une question relance l'écoute.")
FIN_SUITE = ("Après une action ou une réponse, confirme en quelques mots puis termine toujours par « Autre chose ? » : "
             "cela permet d'enchaîner sans redire « Hey Jarvis ». Si l'on répond non, merci, ou rien de clair, "
             "réponds seulement « Bien. », sans question.")
VOIX = ("Voix d'un majordome chaleureux et naturel, qui parle français d'un débit fluide et vivant, "
        "comme dans une conversation, sans lenteur.")
# Indications approximatives, pour s'orienter : seule l'écoute permet de choisir
VOIX_DECRITES = {
    "marin": "féminine, naturelle", "cedar": "masculine, grave et chaleureuse", "alloy": "neutre",
    "ash": "masculine, claire et assurée", "ballad": "masculine, douce", "coral": "féminine, chaleureuse et enjouée",
    "echo": "masculine, posée", "fable": "conteuse, accent britannique", "nova": "féminine, vive",
    "onyx": "masculine, très grave", "sage": "féminine, calme", "shimmer": "féminine, claire", "verse": "masculine, expressive",
}
PIPELINE = ("name", "language", "conversation_engine", "conversation_language", "stt_engine", "stt_language", "tts_engine",
            "tts_language", "tts_voice", "wake_word_entity", "wake_word_id", "prefer_local_intents")
ECOUTE = "Commandes vocales en français adressées à l'assistant de la maison, Jarvis."
# Les réglages de Home Assistant, dits en français dans ce que le script affiche
NOMS = {"prompt": "consignes", "recommended": "réglages d'origine de Home Assistant", "chat_model": "modèle",
        "reasoning_effort": "réflexion", "verbosity": "longueur des réponses", "tts_speed": "débit",
        "llm_hass_api": "accès à la maison"}
# Ce qui peut arrêter une demande vocale (codes de Home Assistant), pour --chrono
ARRETS = {
    "duplicate_wake_up_detected": "un autre appareil a entendu « Hey Jarvis » au même moment et a pris la demande (normal)",
    "wake-word-timeout": "personne n'a parlé",
    "stt-no-text-recognized": "rien compris (silence ou bruit)",
    "stt-stream-failed": "rien d'audible, ou OpenAI n'a pas répondu",
    "intent-failed": "la réponse a échoué (OpenAI n'a pas répondu ?)",
    "tts-failed": "la voix n'a pas pu être fabriquée",
    "timeout": "trop long, abandonné",
}
# Les raisons que l'intégration OpenAI de Home Assistant donne en anglais
RAISONS = {"Rate limited or insufficient funds": "quota ou crédit OpenAI épuisé",
           "Error talking to OpenAI": "OpenAI n'a pas répondu"}
CLE_REFUSEE = {
    "invalid_auth": "OpenAI refuse la clé OPENAI_API_KEY du config.env.",
    "cannot_connect": "Home Assistant n'arrive pas à joindre OpenAI (connexion Internet ?).",
}
TABLETTE = """
Sur la tablette, dans l'application Home Assistant :
 1. Paramètres > Application compagnon > Assist pour Android.
 2. « Définir par défaut », puis choisir Home Assistant comme assistant.
 3. Activer « Activer la détection du mot d'activation », autoriser le micro, choisir « Hey Jarvis ».
 4. Dire « Hey Jarvis », attendre le signal, puis « allume la lumière du salon ».
Si la fenêtre qui s'ouvre attend du texte au lieu d'écouter : touchez le nom de l'assistant en haut
de cette fenêtre et choisissez « Jarvis » (l'application reprend le dernier assistant utilisé)."""


class Arret(Exception):
    """Problème attendu : un message en français, pas de trace Python."""


def load_env():
    """Mêmes règles que jarvis.load_env, sans charger jarvis.py (numpy, micro...)."""
    path = Path(__file__).with_name("config.env")
    if not path.exists():
        raise Arret(f"Fichier introuvable : {path}")
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


class HA:
    """Home Assistant : API web pour les formulaires de réglage, WebSocket pour le reste."""

    def __init__(self, fermeture):
        self.fermeture = fermeture   # referme la liaison WebSocket à la fin du script
        self.url = os.environ.get("HA_URL", "http://127.0.0.1:8123").rstrip("/")
        self.token = os.environ.get("HA_TOKEN", "")
        self.refus = "Home Assistant refuse le jeton HA_TOKEN du config.env."
        self.ws, self.n = None, 0

    def rest(self, method, path, payload=None, absent=False):
        """absent=True : renvoie None au lieu d'une erreur si Home Assistant répond « introuvable » (404)."""
        r = requests.request(method, self.url + path, json=payload, timeout=300,
                             headers={"Authorization": "Bearer " + self.token})
        if r.status_code in (401, 403):
            raise Arret(self.refus)
        if r.status_code == 404 and absent:
            return None
        if r.status_code >= 400:
            raise Arret(f"Home Assistant a répondu {r.status_code} à {path} : {r.text[:300]}")
        return r.json()

    def cmd(self, type_, **data):
        if self.ws is None:   # max_size=None : la liste des entités d'une maison dépasse vite 1 Mo
            self.ws = self.fermeture.enter_context(
                connect(self.url.replace("http", "ws", 1) + "/api/websocket", max_size=None, open_timeout=30))
            self.ws.recv(timeout=30)
            self.ws.send(json.dumps({"type": "auth", "access_token": self.token}))
            if json.loads(self.ws.recv(timeout=30))["type"] != "auth_ok":
                raise Arret(self.refus)
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "type": type_, **data}))
        while True:
            m = json.loads(self.ws.recv(timeout=120))
            if m.get("id") == self.n and m.get("type") == "result":
                break
        if not m["success"]:
            if m["error"]["code"] == "unauthorized":
                raise Arret(self.refus)
            raise Arret(f"Home Assistant a refusé « {type_} » : {m['error']['message']}")
        return m["result"]


def dire(valeur):
    return {True: "oui", False: "non", None: "—"}.get(valeur, valeur) if isinstance(valeur, (bool, type(None))) else str(valeur)


def proposes(champ):
    """Les valeurs qu'une liste déroulante de Home Assistant accepte (None : champ libre, ou liste à choix multiples)."""
    liste = (champ.get("selector") or {}).get("select") or {}
    if liste.get("multiple") or not liste.get("options"):
        return None
    return [o["value"] if isinstance(o, dict) else o for o in liste["options"]]


def fermer(ha, lien):
    """Referme un formulaire de Home Assistant pour ne rien laisser en attente."""
    try:
        ha.rest("DELETE", lien)
    except (Arret, requests.RequestException):
        pass


def formulaire(ha, base, ouverture, voulu, comparer=True, bilan=None):
    """Ouvre un formulaire de réglage de Home Assistant et y met les valeurs voulues, sans toucher aux autres, page
    après page (les réglages fins du modèle sont sur une seconde page). Une valeur que Home Assistant ne propose pas
    est laissée de côté. Renvoie None si tout y était déjà : le formulaire est alors refermé sans rien changer.
    bilan (liste) reçoit une ligne par valeur remplacée ou laissée de côté."""
    f = ha.rest("POST", base, ouverture)
    if f.get("type") != "form":
        raise Arret(f"Home Assistant n'a pas ouvert le réglage attendu ({f.get('reason') or f.get('type')}).")
    lien = f"{base}/{f['flow_id']}"
    change, vus, remplaces, ecartes = not comparer, set(), [], []
    resultat = "trop de pages"
    for _ in range(4):
        champs = {c["name"]: c for c in f["data_schema"]}
        actuel = {n: c.get("description", {}).get("suggested_value", c.get("default")) for n, c in champs.items()}
        ici = {}
        for k, v in voulu.items():
            if k not in champs:
                continue
            vus.add(k)
            choix = proposes(champs[k])
            if isinstance(v, tuple):   # plusieurs valeurs possibles, par ordre de préférence : la première proposée
                v = next((x for x in v if choix is None or x in choix), v[0])
            if choix is not None and v not in choix:
                ecartes.append(f"{NOMS.get(k, k)} « {v} » : pas dans les choix de Home Assistant ({', '.join(map(str, choix))}), "
                               f"laissé sur « {dire(actuel.get(k))} »")
                continue
            ici[k] = v
            if actuel.get(k) != v:
                change = True
                remplaces.append(NOMS[k] if k == "prompt" else f"{NOMS.get(k, k)} : {dire(actuel.get(k))} → {dire(v)}")
        envoi = {**{k: v for k, v in actuel.items() if v is not None}, **ici}
        if not change and envoi.get("recommended") is not False:   # rien à changer, et pas de seconde page à regarder
            resultat = None
            break
        try:
            r = ha.rest("POST", lien, envoi)
        except (Arret, requests.RequestException) as e:
            fermer(ha, lien)
            if isinstance(e, Arret) and str(e) == ha.refus:
                raise
            raise Arret(f"Home Assistant n'a pas accepté ce réglage ; il est resté comme avant. Détail : {e}")
        if r.get("type") != "form":
            resultat = r
            break
        if r.get("errors") or r.get("step_id") == f.get("step_id"):   # refusé : on referme pour ne rien laisser en attente
            fermer(ha, lien)
            return r
        f = r   # page suivante
    if resultat is None or resultat == "trop de pages":
        fermer(ha, lien)
    if resultat == "trop de pages":
        raise Arret("Home Assistant propose plus de pages de réglage que prévu : rien n'a été changé.")
    if bilan is not None:
        if resultat is not None and comparer:
            bilan.extend(remplaces)
        bilan.extend(ecartes)
        bilan.extend(f"{NOMS.get(k, k)} : Home Assistant ne propose pas ce réglage ici, laissé de côté"
                     for k in voulu if k not in vus)
    return resultat


def integration(ha, creer):
    """L'intégration officielle OpenAI de Home Assistant (créée avec la clé du config.env si elle manque)."""
    entrees = ha.rest("GET", f"/api/config/config_entries/entry?domain={DOMAIN}")
    if not entrees and not creer:
        return None, False
    if not entrees:
        cle = os.environ.get("OPENAI_API_KEY", "")
        if not cle.startswith("sk-"):
            raise Arret("OPENAI_API_KEY manque dans config.env.")
        r = formulaire(ha, FLOW, {"handler": DOMAIN}, {"api_key": cle}, comparer=False)
        if r.get("type") != "create_entry":
            erreur = (r.get("errors") or {}).get("base") or r.get("reason") or r.get("type")
            raise Arret(CLE_REFUSEE.get(erreur, f"Home Assistant n'a pas pu ajouter OpenAI ({erreur})."))
        return r["result"], True
    return entrees[0], False


def chargee(ha, entry_id):
    """Attend que l'intégration ait fini de (re)démarrer : elle redémarre après chaque réglage."""
    for _ in range(60):
        e = next((e for e in ha.rest("GET", f"/api/config/config_entries/entry?domain={DOMAIN}")
                  if e["entry_id"] == entry_id), {"state": "supprimée"})
        if e["state"] == "loaded":
            return
        if e["state"] not in ("setup_in_progress", "not_loaded", "unload_in_progress"):
            break
        time.sleep(2)
    raise Arret(f"L'intégration OpenAI de Home Assistant ne démarre pas (état : {e['state']}). Réessayez dans une "
                "minute ; sinon, dans Home Assistant : Paramètres > Appareils et services > OpenAI, vérifiez la clé "
                "et le crédit du compte OpenAI.")


def sous_entrees(ha, entry_id):
    """Les parties de l'intégration OpenAI utilisées par Jarvis, par genre (conversation, stt, tts)."""
    toutes = ha.cmd("config_entries/subentries/list", entry_id=entry_id)
    return {g: next((s for s in toutes if s["subentry_type"] == g and s["title"] == NOM),
                    next((s for s in toutes if s["subentry_type"] == g), None))
            for g in ("conversation", "stt", "tts")}


def regler_partie(ha, entry_id, genre, existante, voulu):
    """Met les réglages de Jarvis dans une partie de l'intégration OpenAI. Renvoie (True si quelque chose a changé,
    les lignes à afficher : valeurs remplacées ou laissées de côté). Après un changement, l'intégration redémarre :
    à l'appelant de l'attendre (chargee)."""
    bilan = []
    if existante:
        r = formulaire(ha, SOUS_FLOW, {"handler": [entry_id, genre], "subentry_id": existante["subentry_id"]}, voulu, bilan=bilan)
    else:
        r = formulaire(ha, SOUS_FLOW, {"handler": [entry_id, genre]}, {"name": NOM, **voulu}, comparer=False, bilan=bilan)
    if r is None:
        return False, bilan
    if r.get("type") not in ("abort", "create_entry") or r.get("reason", "reconfigure_successful") != "reconfigure_successful":
        raise Arret(f"Home Assistant a refusé le réglage « {genre} » : "
                    + json.dumps(r.get("errors") or r.get("reason") or r.get("type"), ensure_ascii=False))
    if genre == "tts":   # sinon les phrases déjà dites (« Allumé ») resteraient dans l'ancien style
        ha.cmd("call_service", domain="tts", service="clear_cache")
    return True, bilan


def entite(ha, sous_entree):
    """L'entité Home Assistant (conversation.*, stt.*, tts.*) d'une partie de l'intégration OpenAI."""
    for _ in range(30):
        for e in ha.cmd("config/entity_registry/list"):
            if e.get("config_subentry_id") == sous_entree["subentry_id"]:
                return e["entity_id"]
        time.sleep(2)
    raise Arret(f"Home Assistant n'a pas créé l'entité de « {sous_entree['title']} ».")


def assistant(ha, moteurs, local):
    """L'assistant vocal « Jarvis » de Home Assistant, choisi par défaut. Renvoie les lignes à afficher.
    local : les phrases simples sont traitées tout de suite par Home Assistant, sans OpenAI."""
    voix = (os.environ.get("ASSIST_VOICE") or os.environ.get("VOICE", "")).lower()
    connues = [v["voice_id"] for v in ha.cmd("tts/engine/voices", engine_id=moteurs["tts"], language="fr-FR")["voices"] or []]
    voulu = {"name": NOM, "language": "fr", "conversation_engine": moteurs["conversation"], "conversation_language": "*",
             "stt_engine": moteurs["stt"], "stt_language": "fr-FR", "tts_engine": moteurs["tts"], "tts_language": "fr-FR",
             "tts_voice": voix if voix in connues else None, "wake_word_entity": None, "wake_word_id": None,
             "prefer_local_intents": local}
    liste = ha.cmd("assist_pipeline/pipeline/list")
    p = next((p for p in liste["pipelines"] if p["name"] == NOM), None)
    if p is None:
        p = ha.cmd("assist_pipeline/pipeline/create", **voulu)
        lignes = [f"✓ Assistant vocal « {NOM} » créé"]
    elif any(p.get(k) != v for k, v in voulu.items()):
        ha.cmd("assist_pipeline/pipeline/update", pipeline_id=p["id"], **voulu)
        lignes = [f"✓ Assistant vocal « {NOM} » remis à jour"]
    else:
        lignes = [f"= Assistant vocal « {NOM} » déjà en place"]
    if voix and voix not in connues:
        lignes.append(f"  (voix « {voix} » inconnue de Home Assistant : voix habituelle utilisée)")
    if liste["preferred_pipeline"] != p["id"]:
        avant = next((q["name"] for q in liste["pipelines"] if q["id"] == liste["preferred_pipeline"]), "aucun")
        ha.cmd("assist_pipeline/pipeline/set_preferred", pipeline_id=p["id"])
        lignes.append(f"✓ « {NOM} » choisi comme assistant par défaut (avant : « {avant} »)")
    return lignes


def sensibles(ha):
    """Ce que la voix ne doit jamais piloter : garage et portail, serrures, alarme. Renvoie {entity_id: nom}."""
    garage = os.environ.get("ALLOW_GARAGE_OPEN", "0") != "1"
    trouves = {}
    for s in ha.rest("GET", "/api/states"):
        domaine, attributs = s["entity_id"].split(".")[0], s["attributes"]
        nom = str(attributs.get("friendly_name") or s["entity_id"])
        texte = (s["entity_id"] + " " + nom).lower()
        if domaine in ("lock", "alarm_control_panel") or (domaine == "cover" and garage and (
                attributs.get("device_class") in ("garage", "gate") or "garage" in texte or "portail" in texte)):
            trouves[s["entity_id"]] = nom
    return trouves


def proteger(ha):
    """Retire les appareils sensibles de ce que l'assistant vocal de Home Assistant peut piloter."""
    trouves = sensibles(ha)
    if not trouves:
        return "= Aucun garage, portail, serrure ou alarme à mettre hors de portée de la voix"
    exposes = ha.cmd("homeassistant/expose_entity/list")["exposed_entities"]
    # Toujours envoyé, même pour ceux déjà retirés : Home Assistant expose les volets par défaut
    ha.cmd("homeassistant/expose_entity", assistants=["conversation"], entity_ids=list(trouves), should_expose=False)
    retires = any(exposes.get(e, {}).get("conversation") for e in trouves)
    return f"{'✓ Mis' if retires else '= Déjà'} hors de portée de la voix : " + ", ".join(trouves.values())


def agenda(ha):
    """L'outil « ajouter un rendez-vous » de l'assistant vocal : Home Assistant ne lui donne que la lecture de
    l'agenda, alors on lui ajoute un script exposé à la voix. Renvoie (agenda utilisé ou None, ligne à afficher)."""
    cal = _calendar_for_write()
    if not cal:
        return None, "= Agenda : aucun agenda modifiable dans Home Assistant, Jarvis dira qu'il ne peut pas y écrire"
    voulu = {
        "alias": "Jarvis : ajouter un rendez-vous",
        "description": "Ajoute un rendez-vous à l'agenda de la famille. À utiliser pour toute demande d'ajout "
                       "à l'agenda ou au calendrier",
        "fields": {
            "titre": {"name": "Titre", "description": "Titre du rendez-vous", "required": True,
                      "selector": {"text": {}}},
            "debut": {"name": "Début", "description": "Date et heure locales de début, au format AAAA-MM-JJ HH:MM:SS",
                      "required": True, "selector": {"text": {}}},
            "duree_minutes": {"name": "Durée", "description": "Durée en minutes (60 si elle n'est pas précisée)",
                              "selector": {"number": {"min": 5, "max": 1440}}},
        },
        "sequence": [
            # Garde-fou : un rendez-vous dans le passé est une erreur d'année du modèle. On le lui dit dans la
            # réponse du script (un arrêt « en erreur » lui reviendrait comme une réussite vide).
            {"if": [{"condition": "template", "value_template": "{{ as_local(as_datetime(debut)) < now() }}"}],
             "then": [{"variables": {"reponse": {"erreur": (
                 "Rien n'a été enregistré : cette date est déjà passée, nous sommes le "
                 "{{ now().strftime('%Y-%m-%d') }}. Rappelle l'outil avec la bonne année.")}}},
                 {"stop": "Date passée", "response_variable": "reponse"}]},
            {"action": "calendar.create_event", "target": {"entity_id": cal}, "data": {
                "summary": "{{ titre }}", "start_date_time": "{{ debut }}",
                "end_date_time": "{{ (as_datetime(debut) + timedelta(minutes=duree_minutes | default(60) | int))"
                                 ".strftime('%Y-%m-%d %H:%M:%S') }}"}},
            {"variables": {"reponse": {"enregistre": ENREGISTRE}}},
            {"stop": "Rendez-vous enregistré", "response_variable": "reponse"},
        ],
    }
    chemin = f"/api/config/script/config/{SCRIPT_AGENDA}"
    deja = ha.rest("GET", chemin, absent=True) == voulu
    if not deja:
        ha.rest("POST", chemin, voulu)
    for _ in range(15):   # le script n'existe pour Home Assistant qu'une fois ses scripts rechargés
        if ha.rest("GET", f"/api/states/script.{SCRIPT_AGENDA}", absent=True):
            break
        time.sleep(2)
    else:
        return None, ("✗ Agenda : Home Assistant n'a pas pris le script (il manque sans doute "
                      "« script: !include scripts.yaml » dans son configuration.yaml)")
    ha.cmd("homeassistant/expose_entity", assistants=["conversation"], entity_ids=[f"script.{SCRIPT_AGENDA}"],
           should_expose=True)
    nom = ha.rest("GET", f"/api/states/{cal}")["attributes"].get("friendly_name", cal)
    return cal, f"{'=' if deja else '✓'} Agenda : Jarvis peut ajouter des rendez-vous dans « {nom} »"


def etat(ha, version):
    print(f"Home Assistant {version}")
    entree, _ = integration(ha, creer=False)
    if entree is None:
        print("Intégration OpenAI : absente")
    else:
        print(f"Intégration OpenAI : présente (état : {entree['state']})")
        for s in ha.cmd("config_entries/subentries/list", entry_id=entree["entry_id"]):
            print(f"  - {s['subentry_type']} : « {s['title']} »")
    liste = ha.cmd("assist_pipeline/pipeline/list")
    print("Assistants vocaux :")
    for p in liste["pipelines"]:
        defaut = " (par défaut)" if p["id"] == liste["preferred_pipeline"] else ""
        print(f"  - « {p['name']} »{defaut} : écoute {p['stt_engine'] or '—'}, réponse {p['conversation_engine']}, "
              f"voix {p['tts_engine'] or '—'}" + (f" ({p['tts_voice']})" if p.get("tts_voice") else ""))
    exposes = ha.cmd("homeassistant/expose_entity/list")["exposed_entities"]
    print("Appareils sensibles :")
    for e, nom in sensibles(ha).items():
        print(f"  - {nom} : " + ("PILOTABLE PAR LA VOIX" if exposes.get(e, {}).get("conversation") else "hors de portée de la voix"))
    print("Outil d'ajout de rendez-vous à l'agenda :",
          "présent" if ha.rest("GET", f"/api/states/script.{SCRIPT_AGENDA}", absent=True) else "absent")
    print("Notifications vers les appareils :", ", ".join(
        f"notify.{s}" for d in ha.rest("GET", "/api/services") if d["domain"] == "notify"
        for s in d["services"] if s.startswith("mobile_app_")) or "aucune")


def noter(nom, valeur):
    """Écrit NOM=valeur dans config.env, à la place de la ligne existante s'il y en a une. Le fichier est d'abord
    écrit à côté puis mis en place d'un coup : une coupure ne peut pas l'abîmer. Il garde ses droits et son propriétaire."""
    fichier = Path(__file__).with_name("config.env").resolve()   # si c'est un lien, c'est le vrai fichier qu'on écrit
    provisoire = fichier.with_name(".config.env.nouveau")
    try:
        lignes = fichier.read_text().splitlines()
        places = [i for i, ligne in enumerate(lignes)
                  if "=" in ligne and not ligne.lstrip().startswith("#") and ligne.split("=", 1)[0].strip() == nom]
        if places:
            lignes[places[0]] = f"{nom}={valeur}"
        else:
            lignes.append(f"{nom}={valeur}")
        avant = fichier.stat()
        descripteur = os.open(provisoire, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # le fichier contient des clés
        with os.fdopen(descripteur, "w") as sortie:
            sortie.write("\n".join(lignes) + "\n")
            sortie.flush()
            os.fsync(sortie.fileno())
        os.chmod(provisoire, avant.st_mode & 0o777)
        if os.geteuid() == 0:   # lancé avec sudo : le fichier reste à son propriétaire
            os.chown(provisoire, avant.st_uid, avant.st_gid)
        elif avant.st_uid != os.geteuid():
            raise PermissionError(1, "le fichier appartient à un autre compte")
        elif avant.st_gid != os.getegid():
            try:
                os.chown(provisoire, -1, avant.st_gid)
            except OSError:
                pass   # groupe dont ce compte n'est pas membre : le fichier prend le groupe du compte
        os.replace(provisoire, fichier)
    except OSError as e:
        raise Arret(f"Impossible d'écrire dans {fichier} ({e.strerror or type(e).__name__}) : rien n'a été changé. "
                    "Vérifiez que ce fichier vous appartient :  ls -l config.env")
    finally:
        try:
            provisoire.unlink(missing_ok=True)   # n'existe plus si tout s'est bien passé
        except OSError:
            pass
    os.environ[nom] = valeur


def jarvis(ha):
    """L'assistant vocal « Jarvis » de Home Assistant."""
    p = next((p for p in ha.cmd("assist_pipeline/pipeline/list")["pipelines"] if p["name"] == NOM), None)
    if p is None or not p.get("tts_engine"):
        raise Arret("L'assistant vocal « Jarvis » n'est pas encore réglé : lancez d'abord  python3 assist_setup.py")
    return p


def changer_voix(ha, nom):
    """Sans nom : la liste des voix. Avec un nom : Jarvis parle aussitôt avec cette voix dans l'application
    Home Assistant (le Jarvis du Pi et celui de la page tablette gardent la leur, VOICE)."""
    p = jarvis(ha)
    try:
        connues = [v["voice_id"] for v in ha.cmd("tts/engine/voices", engine_id=p["tts_engine"],
                                                 language=p.get("tts_language") or "fr-FR")["voices"] or []]
    except Arret as e:
        if str(e) == ha.refus:
            raise
        raise Arret("La voix de Jarvis n'est pas disponible pour l'instant : l'intégration OpenAI de Home Assistant ne "
                    "répond pas. Réessayez dans une minute ; si cela dure :  python3 assist_setup.py")
    if not connues:
        raise Arret(f"Le moteur de voix de l'assistant « Jarvis » ({p['tts_engine']}) ne propose pas de choix de voix. "
                    "Pour remettre la voix OpenAI :  python3 assist_setup.py")
    actuelle = p.get("tts_voice") or connues[0]
    if nom is None:
        print("Voix de Jarvis dans l'application Home Assistant (indications approximatives : le mieux est d'écouter)")
        for voix in connues:
            print(f"  {voix:<8} {VOIX_DECRITES.get(voix, ''):<34}" + ("← en service" if voix == actuelle else ""))
        print("Pour en essayer une :  python3 assist_setup.py --voix marin   puis dire « Hey Jarvis, bonjour ».")
        return
    nom = nom.lower()
    if nom not in connues:
        raise Arret(f"Voix inconnue : « {nom} ». Voix possibles : {', '.join(connues)}.")
    noter("ASSIST_VOICE", nom)   # pour qu'un prochain  python3 assist_setup.py  la garde
    if p.get("tts_voice") == nom:
        print(f"= Jarvis parle déjà avec la voix « {nom} ».")
        return
    ha.cmd("assist_pipeline/pipeline/update", pipeline_id=p["id"], **{**{c: p.get(c) for c in PIPELINE}, "tts_voice": nom})
    print(f"✓ Jarvis parle maintenant avec la voix « {nom} » (avant : « {actuelle} »).")
    print(f"  Pour l'entendre : « Hey Jarvis, bonjour ». Pour revenir :  python3 assist_setup.py --voix {actuelle}")


def essai_voix(ha, p):
    """Temps mis à fabriquer une courte réponse parlée, avec la voix de Jarvis. Rien n'est joué nulle part."""
    maintenant = datetime.now()
    # Une phrase jamais dite, pour que Home Assistant la fabrique vraiment au lieu de la ressortir de sa réserve
    phrase = f"Essai de la voix. Il est {maintenant.hour} heures {maintenant.minute} et {maintenant.second} secondes."
    options = {"voice": p["tts_voice"]} if p.get("tts_voice") else {}
    debut = time.monotonic()
    try:
        lien = ha.rest("POST", "/api/tts_get_url", {"engine_id": p["tts_engine"], "message": phrase, "cache": False,
                                                    "language": p.get("tts_language") or "fr-FR", "options": options})
        son = requests.get(ha.url + lien["path"], headers={"Authorization": "Bearer " + ha.token}, timeout=120)
    except (Arret, requests.RequestException, KeyError):
        return None
    if son.status_code != 200 or len(son.content) < 1000:
        return None
    return time.monotonic() - debut


def chrono(ha):
    """Où part le temps : les dernières demandes vocales, étape par étape, puis un essai de la voix. Ne change aucun
    réglage. Home Assistant ne garde que les dernières demandes faites depuis son dernier démarrage."""
    p = jarvis(ha)
    passages = ha.cmd("assist_pipeline/pipeline_debug/list", pipeline_id=p["id"])["pipeline_runs"]
    if not passages:
        print("Aucune demande vocale en mémoire : dites deux ou trois fois « Hey Jarvis … », puis relancez cette commande.")
    else:
        print("Dernières demandes à Jarvis\n"
              "  écriture = mettre votre phrase en texte, une fois la fin de la phrase repérée\n"
              "  réponse  = comprendre et agir (« sur place » : sans passer par OpenAI)")
    for passage in passages[-8:]:
        evenements = ha.cmd("assist_pipeline/pipeline_debug/get", pipeline_id=p["id"],
                            pipeline_run_id=passage["pipeline_run_id"])["events"]
        quand = {e["type"]: datetime.fromisoformat(e["timestamp"]) for e in evenements}
        quoi = {e["type"]: e.get("data") or {} for e in evenements}

        def duree(debut, fin):
            return f"{(quand[fin] - quand[debut]).total_seconds():.1f} s"
        parlee = (quoi.get("run-start", {}).get("runner_data") or {}).get("stt_binary_handler_id") is not None
        etapes = []
        if not parlee:
            etapes.append("tapée au clavier")
        elif "stt-end" in quand and "stt-vad-end" in quand:
            etapes.append("écriture " + duree("stt-vad-end", "stt-end"))
        elif "stt-end" in quand and "stt-start" in quand:
            etapes.append("écriture " + duree("stt-start", "stt-end") + " (temps de parole compris)")
        reponse = (quoi.get("intent-end", {}).get("intent_output") or {}).get("response") or {}
        if "intent-end" in quand and "intent-start" in quand:
            ou = "sur place" if quoi["intent-end"].get("processed_locally") else "par OpenAI"
            etapes.append(f"réponse {duree('intent-start', 'intent-end')} ({ou})")
        if reponse.get("response_type") == "error":
            parole = ((reponse.get("speech") or {}).get("plain") or {}).get("speech") or "sans précision"
            etapes.append(f"✗ la réponse a échoué : {RAISONS.get(str(parole).strip(), str(parole)[:80])}")
        if "error" in quoi:
            code = quoi["error"].get("code")
            etapes.append("✗ " + ARRETS.get(code, f"{code} : {str(quoi['error'].get('message'))[:80]}"))
        texte = (quoi.get("stt-end", {}).get("stt_output") or {}).get("text") or quoi.get("intent-start", {}).get("intent_input")
        print(f"  {datetime.fromisoformat(passage['timestamp']).astimezone():%H:%M:%S}  "
              f"« {str(texte or '').strip()[:60] or '…'} »  " + " · ".join(etapes or ["interrompue"]))
    voix = essai_voix(ha, p)
    print(f"Voix « {p.get('tts_voice') or 'habituelle'} », essai sur une phrase courte : "
          + (f"{voix:.1f} s" if voix is not None else "essai impossible (Home Assistant n'a pas pu fabriquer la voix)"))
    print("Entre la fin de votre phrase et le début de la réponse parlée, il s'écoule à peu près : 1 s (le temps que\n"
          "Home Assistant soit sûr que vous avez fini de parler) + écriture + réponse + voix.")


def conversation(consignes, version):
    """Les réglages de la réponse. Jusqu'à 2026.11 : ceux que Home Assistant recommande. Depuis 2026.12, le modèle
    recommandé « réfléchit » avant chaque réponse, ce qui se sent à la voix : même modèle (ou celui choisi à la main
    dans Home Assistant), mais sans réflexion et en réponses courtes. ASSIST_REFLEXION=low (ou medium, high) la
    rétablit ; auto rend les réglages d'origine de Home Assistant."""
    reflexion = (os.environ.get("ASSIST_REFLEXION") or "").strip().lower()
    if version < (2026, 12) or reflexion == "auto":
        return "", {"prompt": consignes, "llm_hass_api": ["assist"], "recommended": True}
    # Sans ASSIST_REFLEXION : le moins de réflexion que le modèle propose (« none », sinon « minimal », sinon « low »)
    return " (réponses rapides)" if reflexion in ("", "none") else f" (réflexion : {reflexion})", {
        "prompt": consignes, "llm_hass_api": ["assist"], "recommended": False,
        "reasoning_effort": reflexion or ("none", "minimal", "low"), "verbosity": "low"}


def regler(ha, version):
    # Avant de toucher à quoi que ce soit : une faute de frappe dans config.env ne doit rien laisser à moitié fait
    vitesse = (os.environ.get("ASSIST_VITESSE") or "").strip().replace(",", ".")
    try:
        vitesse = min(2.0, max(0.5, float(vitesse))) if vitesse else None
    except ValueError:
        raise Arret(f"ASSIST_VITESSE={vitesse} dans config.env : il faut un nombre, par exemple 1.1")
    print(proteger(ha))   # en premier : quoi qu'il arrive ensuite, le garage et les serrures sont hors de portée de la voix
    entree, creee = integration(ha, creer=True)
    chargee(ha, entree["entry_id"])
    print("✓ Intégration OpenAI ajoutée (clé du config.env acceptée)" if creee else "= Intégration OpenAI déjà en place")
    pieces = ", ".join(a["name"] for a in ha.cmd("config/area_registry/list"))
    modele = os.environ.get("TRANSCRIBE_MODEL") or "gpt-4o-transcribe"
    # Enchaîner sans redire « Hey Jarvis » : il faut que chaque réponse vienne d'OpenAI et finisse par une question
    suite = os.environ.get("ASSIST_SUITE", "0") == "1"
    cal, ligne_agenda = agenda(ha)
    print(ligne_agenda)
    consignes = PROMPT + AUJOURDHUI + (AGENDA_OUI if cal else AGENDA_NON) + (FIN_SUITE if suite else FIN_SIMPLE)
    rapidite, reponse = conversation(consignes, version)
    # Sans ASSIST_VITESSE, le débit n'est pas touché (celui de Home Assistant, ou celui réglé à la main)
    voix = {"prompt": VOIX, **({"tts_speed": vitesse} if vitesse else {})}
    # Par partie : le titre, ce qu'il annonce en plus (et le réglage dont cela dépend), les valeurs
    voulu = {
        "conversation": ("Consignes de Jarvis" + (" (avec « Autre chose ? »)" if suite else ""), rapidite,
                         "reasoning_effort", reponse),
        "stt": (f"Écoute (modèle {modele})", "", None, {"prompt": ECOUTE + (f" Pièces : {pieces}." if pieces else ""),
                                                        "chat_model": modele}),
        "tts": ("Voix", f" (débit × {vitesse:g})" if vitesse else "", "tts_speed", voix),
    }
    for genre, (titre, en_plus, cle, valeurs) in voulu.items():
        change, bilan = regler_partie(ha, entree["entry_id"], genre, sous_entrees(ha, entree["entry_id"])[genre], valeurs)
        if not any(ligne.startswith(NOMS.get(cle, " ")) and "laissé" in ligne for ligne in bilan):
            titre += en_plus   # annoncé seulement si la valeur a bien été prise
        print(f"✓ {titre} : réglé" if change else f"= {titre} : déjà en place")
        for ligne in bilan:
            print(f"    {ligne}")
        if change:
            chargee(ha, entree["entry_id"])
    parties = sous_entrees(ha, entree["entry_id"])
    print("\n".join(assistant(ha, {genre: entite(ha, parties[genre]) for genre in voulu}, local=not suite)))
    print(TABLETTE)


def main():
    mode = sys.argv[1] if sys.argv[1:] else None
    if mode not in (None, "--etat", "--chrono", "--voix") or len(sys.argv) > (3 if mode == "--voix" else 2):
        sys.exit("Usage : python3 assist_setup.py [--etat | --chrono | --voix [nom]]")
    try:
        load_env()
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            if not ha.token:
                raise Arret("HA_TOKEN manque dans config.env.")
            version = ha.rest("GET", "/api/config")["version"]
            ha.refus = ("Le jeton HA_TOKEN du config.env n'appartient pas à un administrateur de Home Assistant : "
                        "créez-le depuis le profil d'un compte administrateur.")
            numero = tuple(int(x) for x in version.split(".")[:2])
            if numero < (2026, 3):
                raise Arret(f"Home Assistant {version} est trop ancien : il faut la version 2026.3 ou plus récente "
                            "(c'est elle qui apporte l'écoute et la voix OpenAI).")
            if mode == "--etat":
                etat(ha, version)
            elif mode == "--voix":
                changer_voix(ha, sys.argv[2] if len(sys.argv) > 2 else None)
            elif mode == "--chrono":
                chrono(ha)
            else:
                print(f"✓ Home Assistant {version} joint")
                regler(ha, numero)
    except (Arret, requests.RequestException, WebSocketException, OSError, TimeoutError) as e:
        message = str(e) if isinstance(e, Arret) else (
            f"Home Assistant ne répond pas à l'adresse {os.environ.get('HA_URL', 'http://127.0.0.1:8123')} "
            f"(est-il démarré ?). Détail : {type(e).__name__}")
        for secret in (os.environ.get("HA_TOKEN"), os.environ.get("OPENAI_API_KEY")):
            if secret:
                message = message.replace(secret, "***")
        print(f"✗ {message}\nRien d'autre n'a été modifié. Vous pouvez relancer la même commande ; "
              "si le message revient, copiez ces lignes et envoyez-les.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
