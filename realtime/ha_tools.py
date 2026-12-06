"""Outils Home Assistant appelables par le modèle (function calling).

Pour ajouter un outil : 1) une fonction python, 2) sa description dans TOOLS,
3) une entrée dans HANDLERS.
"""
import json
import os

import requests

# Domaines et services que Jarvis a le droit d'utiliser
ALLOWED_SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"},
    "cover": {"open_cover", "close_cover", "stop_cover", "set_cover_position"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "scene": {"turn_on"},
    "script": {"turn_on"},
    "media_player": {"media_play", "media_pause", "media_stop", "volume_set", "turn_on", "turn_off"},
    "climate": {"set_temperature", "turn_on", "turn_off"},
    "fan": {"turn_on", "turn_off"},
}
LIST_DOMAINS = set(ALLOWED_SERVICES) | {"weather", "sensor", "binary_sensor", "calendar", "input_text",
                                         "camera", "person", "device_tracker", "todo", "input_boolean",
                                         "automation", "zone", "sun"}
MAX_LINES = 60
GARAGE_SAFE_SERVICES = {"close_cover", "stop_cover"}
TARGET_KEYS = {"entity_id", "device_id", "area_id", "floor_id", "label_id"}


def _ha(method, path, payload=None):
    url = os.environ.get("HA_URL", "http://127.0.0.1:8123").rstrip("/") + path
    headers = {"Authorization": "Bearer " + os.environ["HA_TOKEN"]}
    r = requests.request(method, url, headers=headers, json=payload, timeout=10)
    r.raise_for_status()
    return r


def lister_appareils(domaine, filtre=""):
    if domaine not in LIST_DOMAINS:
        return {"erreur": f"domaine non autorisé, choisir parmi {sorted(LIST_DOMAINS)}"}
    template = (
        "{%- for s in states." + domaine + " -%}"
        "{{ s.entity_id }} | {{ s.name }} | {{ s.state }} | {{ area_name(s.entity_id) or '' }}\n"
        "{% endfor -%}"
    )
    lines = _ha("POST", "/api/template", {"template": template}).text.splitlines()
    if filtre:
        f = filtre.lower()
        lines = [l for l in lines if f in l.lower()]
    return {"format": "entity_id | nom | état | pièce", "appareils": lines[:MAX_LINES]}


INVENTORY_DOMAINS = ["light", "cover", "switch", "scene", "script", "media_player", "climate", "fan"]


def inventaire():
    """Texte compact de tous les appareils pilotables, injecté dans les consignes du modèle."""
    template = "".join(
        "{%- for s in states." + d + " -%}"
        "{{ s.entity_id }} | {{ s.name }} | {{ area_name(s.entity_id) or '?' }} | {{ s.state }}\n"
        "{% endfor -%}" for d in INVENTORY_DOMAINS)
    # Les scripts du sapin attendent un paramètre que « commander » ne sait pas donner : ils sont réservés à
    # l'assistant de l'application Home Assistant et à la carte du tableau de bord.
    lines = [l for l in _ha("POST", "/api/template", {"template": template}).text.splitlines()
             if l.strip() and not l.startswith("script.sapin_")]
    return "\n".join(lines[:150])


def etat(entity_id):
    s = _ha("GET", f"/api/states/{entity_id}").json()
    attrs = {k: v for k, v in s.get("attributes", {}).items()
             if k not in ("entity_picture", "supported_features", "icon", "supported_color_modes")}
    return {"entity_id": entity_id, "etat": s.get("state"), "attributs": attrs}


def commander(domaine, service, entity_id, donnees=None, confirme=False):
    if service not in ALLOWED_SERVICES.get(domaine, set()):
        return {"erreur": f"service {domaine}.{service} non autorisé"}
    ids = [entity_id] if isinstance(entity_id, str) else list(entity_id)
    ids = [str(i).strip().lower() for i in ids]   # Home Assistant met lui-même les entity_id en minuscules
    if not ids or not all(i.startswith(domaine + ".") for i in ids):
        return {"erreur": "entity_id ne correspond pas au domaine"}
    # Garage : seuls fermer et arrêter passent (ouvrir, régler une position... sont refusés)
    if (domaine == "cover" and service not in GARAGE_SAFE_SERVICES and any("garage" in i for i in ids)
            and os.environ.get("ALLOW_GARAGE_OPEN", "0") != "1"):
        return {"erreur": "L'ouverture du garage par la voix est désactivée par sécurité. "
                          "Utilise la télécommande ou l'application."}
    # Les cibles viennent uniquement de entity_id : pas de pièce, d'étage ou d'étiquette glissés dans donnees
    if isinstance(donnees, str) and donnees.strip():   # le modèle envoie parfois l'objet sous forme de texte JSON
        try:
            donnees = json.loads(donnees)
        except ValueError:
            pass
    if donnees and not isinstance(donnees, dict):
        return {"erreur": "donnees doit être un objet JSON, par exemple {\"brightness_pct\": 50}"}
    payload = {k: v for k, v in (donnees or {}).items() if k not in TARGET_KEYS}
    payload["entity_id"] = ids
    _ha("POST", f"/api/services/{domaine}/{service}", payload)
    return {"ok": True, "appareils": len(ids)}


TOOLS = [
    {
        "type": "function",
        "name": "lister_appareils",
        "description": "Liste les appareils Home Assistant d'un domaine (entity_id, nom, état, pièce). "
                       "À utiliser pour trouver le bon entity_id avant de commander.",
        "parameters": {
            "type": "object",
            "properties": {
                "domaine": {"type": "string", "enum": sorted(LIST_DOMAINS)},
                "filtre": {"type": "string", "description": "Texte à chercher (pièce, nom), optionnel"},
            },
            "required": ["domaine"],
        },
    },
    {
        "type": "function",
        "name": "etat",
        "description": "Donne l'état détaillé d'une entité Home Assistant (ex. weather.forecast_home).",
        "parameters": {
            "type": "object",
            "properties": {"entity_id": {"type": "string"}},
            "required": ["entity_id"],
        },
    },
    {
        "type": "function",
        "name": "commander",
        "description": "Appelle un service Home Assistant : allumer/éteindre une lumière, ouvrir/fermer un store, etc. "
                       "Exemples : light.turn_on avec donnees {\"brightness_pct\": 50}, "
                       "cover.set_cover_position avec donnees {\"position\": 30}.",
        "parameters": {
            "type": "object",
            "properties": {
                "domaine": {"type": "string", "enum": sorted(ALLOWED_SERVICES)},
                "service": {"type": "string"},
                "entity_id": {"type": "array", "items": {"type": "string"},
                              "description": "Un ou plusieurs entity_id (toutes les lampes d'une pièce en un seul appel)"},
                "donnees": {"type": "object", "description": "Paramètres optionnels du service"},
                "confirme": {"type": "boolean", "description": "true seulement si l'utilisateur a confirmé"},
            },
            "required": ["domaine", "service", "entity_id"],
        },
    },
]

HANDLERS = {
    "lister_appareils": lister_appareils,
    "etat": etat,
    "commander": commander,
}


CONFIRME_PARAM = {"type": "boolean", "description": "true seulement après un « oui » clair de l'utilisateur "
                                                    "(requis quand l'outil demande une confirmation)"}
SIDE_EFFECT_TOOLS = {"annoncer", "minuteur", "ajouter_evenement"}


def all_tools():
    import copy
    import extra_tools
    tools = copy.deepcopy(TOOLS + extra_tools.TOOLS)
    for t in tools:
        if t["name"] in SIDE_EFFECT_TOOLS:
            t["parameters"]["properties"]["confirme"] = CONFIRME_PARAM
    return tools


def execute(name, args):
    import extra_tools
    fn = HANDLERS.get(name) or extra_tools.HANDLERS.get(name)
    if fn is None:
        return {"erreur": f"outil inconnu : {name}"}
    if name in SIDE_EFFECT_TOOLS:
        args = {k: v for k, v in args.items() if k != "confirme"}
    try:
        return fn(**args)
    except requests.HTTPError as e:
        return {"erreur": f"Home Assistant a répondu {e.response.status_code}"}
    except Exception as e:  # le modèle doit toujours recevoir une réponse
        return {"erreur": str(e)}


if __name__ == "__main__":
    # Test rapide sans OpenAI : python3 ha_tools.py light
    import sys
    from jarvis import load_env
    load_env()
    print(json.dumps(lister_appareils(sys.argv[1] if len(sys.argv) > 1 else "light"),
                     ensure_ascii=False, indent=1))
