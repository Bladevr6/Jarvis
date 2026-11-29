#!/usr/bin/env python3
"""Éclairage extérieur : allume une prise (ou une lumière) au coucher du soleil, l'éteint au lever.

    cd ~/jarvis/realtime && python3 eclairage_nuit.py                   # la prise Tuya, s'il n'y en a qu'une
    cd ~/jarvis/realtime && python3 eclairage_nuit.py switch.ma_prise   # ou l'appareil indiqué
Crée (ou remet à jour) une automatisation de Home Assistant, visible et modifiable ensuite dans
Paramètres > Automatisations et scènes. Elle se remet d'aplomb toute seule au démarrage de Home Assistant
et quand l'appareil revient en ligne. Sans risque à relancer.
"""
import sys
from contextlib import ExitStack
from datetime import datetime

import requests
from websockets.exceptions import WebSocketException

from assist_setup import HA, Arret, load_env


def prise_tuya(ha):
    """La seule prise de l'intégration Tuya, pour ne pas avoir à taper son nom. Les réglages rangés à côté
    par Home Assistant (sécurité enfant, voyant...) ont une catégorie : on ne garde que la prise elle-même."""
    prises = [e["entity_id"] for e in ha.cmd("config/entity_registry/list")
              if e["platform"] == "tuya" and e["entity_id"].startswith("switch.")
              and not e["entity_category"] and not e["disabled_by"]]
    if len(prises) == 1:
        return prises[0]
    raise Arret("Indiquez l'appareil à allumer la nuit, par exemple : python3 eclairage_nuit.py switch.ma_prise\n"
                + ("Prises Tuya trouvées : " + ", ".join(prises) if prises else "Aucune prise Tuya trouvée."))


def main():
    try:
        load_env()
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            cible = sys.argv[1] if len(sys.argv) > 1 else prise_tuya(ha)
            etat = ha.rest("GET", f"/api/states/{cible}", absent=True)
            if not etat:
                raise Arret(f"Home Assistant ne connaît pas « {cible} ».")
            nom = etat["attributes"].get("friendly_name", cible)
            ha.rest("POST", "/api/config/automation/config/eclairage_nuit_" + cible.split(".")[1], {
                "alias": f"Éclairage de nuit : {nom}",
                "description": "Allumé du coucher au lever du soleil (créé par eclairage_nuit.py).",
                "mode": "restart",
                # Les deux derniers déclencheurs rattrapent un coucher ou un lever de soleil manqué
                "triggers": [
                    {"trigger": "state", "entity_id": "sun.sun", "to": "below_horizon"},
                    {"trigger": "state", "entity_id": "sun.sun", "to": "above_horizon"},
                    {"trigger": "homeassistant", "event": "start"},
                    {"trigger": "state", "entity_id": cible, "from": "unavailable"},
                ],
                "actions": [{"if": [{"condition": "state", "entity_id": "sun.sun", "state": "below_horizon"}],
                             "then": [{"action": "homeassistant.turn_on", "target": {"entity_id": cible}}],
                             "else": [{"action": "homeassistant.turn_off", "target": {"entity_id": cible}}]}],
            })
            coucher = datetime.fromisoformat(ha.rest("GET", "/api/states/sun.sun")["attributes"]["next_setting"])
            print(f"✓ « {nom} » s'allumera au coucher du soleil et s'éteindra au lever.")
            print(f"  Prochain coucher du soleil : le {coucher.astimezone():%d/%m à %H:%M}")
            print("  Pour la modifier ou l'arrêter : Home Assistant > Paramètres > Automatisations et scènes.")
    except (Arret, requests.RequestException, WebSocketException, OSError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
