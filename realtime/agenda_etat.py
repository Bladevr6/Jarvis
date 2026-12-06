#!/usr/bin/env python3
"""Agenda du tableau de bord : pourquoi la carte « Aujourd'hui » n'affiche rien ? (lecture seule)

    cd ~/jarvis/realtime && python3 agenda_etat.py

Montre les agendas que Home Assistant connaît, ceux que les cartes « calendar » des tableaux de bord demandent,
et pour chacun si Home Assistant arrive à lire ses rendez-vous des sept prochains jours. Ne change rien.
"""
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone

import requests
from websockets.exceptions import WebSocketException

from assist_setup import HA, Arret, load_env


def cartes_agenda(config, trouvees):
    """Les agendas demandés par les cartes « calendar » d'un tableau de bord, où qu'elles soient rangées."""
    if isinstance(config, dict):
        if config.get("type") == "calendar":
            trouvees.extend(e if isinstance(e, str) else e.get("entity") for e in config.get("entities", []))
        for valeur in config.values():
            cartes_agenda(valeur, trouvees)
    elif isinstance(config, list):
        for valeur in config:
            cartes_agenda(valeur, trouvees)
    return trouvees


def main():
    try:
        load_env()
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            connus = {s["entity_id"]: s for s in ha.rest("GET", "/api/states") if s["entity_id"].startswith("calendar.")}
            demandes = {}
            for tableau in [{"url_path": None, "title": "(par défaut)"}] + ha.cmd("lovelace/dashboards/list"):
                try:
                    config = ha.cmd("lovelace/config", url_path=tableau["url_path"], force=False)
                except Arret:
                    continue
                for agenda in cartes_agenda(config, []):
                    demandes.setdefault(agenda, tableau["title"])
            debut = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            periode = f"?start={debut:%Y-%m-%dT%H:%M:%SZ}&end={debut + timedelta(days=7):%Y-%m-%dT%H:%M:%SZ}"
            print(f"Agendas connus de Home Assistant : {len(connus)} | demandés par les cartes : {len(demandes)}\n")
            for agenda in sorted(set(connus) | set(demandes)):
                etat = connus.get(agenda)
                ligne = f"{agenda} | " + (f"état : {etat['state']}" if etat else "INCONNU de Home Assistant")
                if agenda in demandes:
                    ligne += f" | sur la carte du tableau « {demandes[agenda]} »"
                if etat:
                    r = requests.get(ha.url + "/api/calendars/" + agenda + periode, timeout=60,
                                     headers={"Authorization": "Bearer " + ha.token})
                    ligne += (f" | {len(r.json())} rendez-vous sur 7 jours" if r.status_code == 200
                              else f" | LECTURE REFUSÉE ({r.status_code}) : {r.text[:160]}")
                print(ligne)
            # Le nom de l'intégration plutôt que son titre : celui d'un agenda Google est une adresse de courriel
            en_defaut = [f"{e['domain']} ({e['state']}{' : ' + e['reason'] if e.get('reason') else ''})"
                         for e in ha.rest("GET", "/api/config/config_entries/entry")
                         if e["state"] not in ("loaded", "not_loaded") and not e.get("disabled_by")]
            print("\nIntégrations en défaut : " + (", ".join(en_defaut) or "aucune"))
    except (Arret, requests.RequestException, WebSocketException, OSError, ValueError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
