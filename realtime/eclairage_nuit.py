#!/usr/bin/env python3
"""Éclairage extérieur : allume une prise (ou une lumière) au coucher du soleil, l'éteint au lever.

    cd ~/jarvis/realtime && python3 eclairage_nuit.py                         # la prise Tuya, s'il n'y en a qu'une
    cd ~/jarvis/realtime && python3 eclairage_nuit.py guirlande exterieur     # l'appareil qui porte ce nom
    cd ~/jarvis/realtime && python3 eclairage_nuit.py switch.ma_prise         # ou son identifiant
    cd ~/jarvis/realtime && python3 eclairage_nuit.py guirlande exterieur --carte   # et son bouton au tableau de bord

Crée (ou remet à jour) une automatisation de Home Assistant, visible et modifiable ensuite dans
Paramètres > Automatisations et scènes. Elle se remet d'aplomb toute seule au démarrage de Home Assistant
et quand l'appareil revient en ligne. S'il fait déjà nuit, l'appareil est allumé tout de suite.
Sans risque à relancer.

Le nom est celui que Home Assistant affiche, accents et majuscules indifférents. Seules les prises (switch.…)
et les lumières (light.…) sont acceptées : jamais un volet, une porte ou une serrure.

--carte : ajoute aussi le bouton de l'appareil sur le tableau de bord, juste après celui d'un appareil déjà
réglé de la même façon et avec la même présentation. Le tableau de bord est d'abord copié dans ~/sauvegardes-ha.
"""
import copy
import difflib
import json
import re
import sys
import time
import unicodedata
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path

import requests
from websockets.exceptions import WebSocketException

from assist_setup import HA, Arret, load_env

DOMAINES = ("switch", "light")
IDENTIFIANT = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
PREFIXE = "eclairage_nuit_"
SAUVEGARDES = Path.home() / "sauvegardes-ha"
# Cartes à un seul appareil, que l'on peut recopier pour un autre sans rien casser
CARTES_SIMPLES = {"custom:mushroom-entity-card", "custom:mushroom-light-card", "tile", "button", "light", "entity"}


def simplifier(texte):
    """« Guirlande Extérieure » -> « guirlande exterieure » : pour comparer des noms sans accents ni majuscules."""
    sans = "".join(c for c in unicodedata.normalize("NFD", str(texte or "").lower()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sans).split())


def prise_tuya(ha):
    """La seule prise de l'intégration Tuya, pour ne pas avoir à taper son nom. Les réglages rangés à côté
    par Home Assistant (sécurité enfant, voyant...) ont une catégorie : on ne garde que la prise elle-même."""
    prises = [e["entity_id"] for e in ha.cmd("config/entity_registry/list")
              if e["platform"] == "tuya" and e["entity_id"].startswith("switch.")
              and not e["entity_category"] and not e["disabled_by"]]
    if len(prises) == 1:
        return prises[0]
    raise Arret("Indiquez l'appareil à allumer la nuit, par exemple : python3 eclairage_nuit.py guirlande exterieur\n"
                + ("Prises Tuya trouvées : " + ", ".join(prises) if prises else "Aucune prise Tuya trouvée."))


def appareils(ha):
    """Les prises et les lumières de Home Assistant : {identifiant: nom affiché}. Les réglages rangés à côté
    d'un appareil (sécurité enfant, voyant...) ont une catégorie : écartés, comme ce qui est désactivé ou masqué."""
    ecartes = {e["entity_id"] for e in ha.cmd("config/entity_registry/list")
               if e.get("entity_category") or e.get("disabled_by") or e.get("hidden_by")}
    return {s["entity_id"]: s["attributes"].get("friendly_name") or s["entity_id"]
            for s in ha.rest("GET", "/api/states")
            if s["entity_id"].split(".")[0] in DOMAINES and s["entity_id"] not in ecartes}


def trouver(ha, texte):
    """L'identifiant de l'appareil désigné par son identifiant (switch.ma_prise) ou par son nom."""
    if IDENTIFIANT.fullmatch(texte.strip().lower()):
        cible = texte.strip().lower()
        if cible.split(".")[0] not in DOMAINES:
            raise Arret(f"« {cible} » n'est ni une prise (switch.…) ni une lumière (light.…) : "
                        "l'éclairage de nuit ne se règle que sur celles-ci.")
        return cible
    voulu = simplifier(texte)
    if not voulu:
        raise Arret("Indiquez le nom de l'appareil, par exemple : python3 eclairage_nuit.py guirlande exterieur")
    connus = appareils(ha)
    noms = {eid: simplifier(nom) for eid, nom in connus.items()}
    # Le nom exact d'abord ; sinon les appareils dont le nom contient tous les mots donnés
    trouves = ([e for e, n in noms.items() if n == voulu]
               or [e for e, n in noms.items() if all(mot in n for mot in voulu.split())])
    if len(trouves) == 1:
        return trouves[0]

    def lignes(choix):
        return "\n".join(f"  {e}  —  {connus[e]}" for e in sorted(choix))
    if trouves:
        raise Arret(f"Plusieurs appareils correspondent à « {texte} » :\n{lignes(trouves)}\n"
                    f"Relancez avec l'identifiant voulu, par exemple : python3 eclairage_nuit.py {sorted(trouves)[0]}")
    proches = difflib.get_close_matches(voulu, sorted(set(noms.values())), n=4, cutoff=0.5)
    raise Arret(f"Aucune prise ni lumière ne s'appelle « {texte} » dans Home Assistant.\n"
                "(Un nom donné dans l'application du fabricant — Meross, Tuya… — n'est pas toujours connu de "
                "Home Assistant.)\n"
                + ("Noms les plus proches :\n" + lignes(e for e, n in noms.items() if n in proches) + "\n" if proches else "")
                + "Prises et lumières connues :\n" + lignes(connus))


def heure(soleil, moment):
    return f"{datetime.fromisoformat(soleil['attributes'][moment]).astimezone():le %d/%m à %H:%M}"


def allumer_maintenant(ha, cible, nom, etat, soleil):
    """Il fait déjà nuit : sans cela, l'appareil resterait éteint jusqu'au coucher du soleil du lendemain."""
    if soleil["state"] != "below_horizon":
        print(f"  Prochain coucher du soleil : {heure(soleil, 'next_setting')}"
              + (". D'ici là, l'appareil reste allumé si vous ne l'éteignez pas." if etat == "on" else ""))
        return
    if etat == "on":
        print(f"  Il fait nuit et l'appareil est déjà en marche. Extinction au lever du soleil, {heure(soleil, 'next_rising')}.")
    elif etat == "unavailable":
        print(f"  ⚠ Home Assistant ne joint pas « {nom} » en ce moment : l'appareil s'allumera dès son retour.")
    else:
        ha.rest("POST", f"/api/services/{cible.split('.')[0]}/turn_on", {"entity_id": cible})
        for _ in range(10):
            time.sleep(1)
            if ha.rest("GET", f"/api/states/{cible}")["state"] == "on":
                print(f"  Il fait nuit : « {nom} » vient de s'allumer. Extinction au lever du soleil, "
                      f"{heure(soleil, 'next_rising')}.")
                return
        print(f"  ⚠ Il fait nuit et l'allumage a été demandé, mais Home Assistant ne voit pas « {nom} » en marche : "
              "vérifiez l'appareil.")


def regles_la_nuit(ha, sauf):
    """Les autres prises et lumières qui ont déjà leur « Éclairage de nuit », dans l'ordre de leur création."""
    autres = []
    for etat in ha.rest("GET", "/api/states"):
        numero = str(etat["attributes"].get("id", ""))
        if etat["entity_id"].startswith("automation.") and numero.startswith(PREFIXE):
            reglage = ha.rest("GET", "/api/config/automation/config/" + numero, absent=True) or {}
            for cite in re.findall(r'"((?:switch|light)\.[a-z0-9_]+)"', json.dumps(reglage)):
                if cite != sauf and cite not in autres:
                    autres.append(cite)
    return autres


def cite(noeud, entite):
    """Vrai si cette partie du tableau de bord parle de l'appareil (carte, liste, action, modèle...)."""
    return re.search(r"(?<![a-z0-9_.])" + re.escape(entite) + r"(?![a-z0-9_])", json.dumps(noeud)) is not None


def cartes_de(noeud, references, trouvees):
    """Les cartes simples d'un appareil de référence, où qu'elles soient rangées : [(liste qui la contient, carte)]."""
    if isinstance(noeud, dict):
        for cle, valeur in noeud.items():
            if cle == "cards" and isinstance(valeur, list):
                trouvees.extend((valeur, c) for c in valeur if isinstance(c, dict) and c.get("type") in CARTES_SIMPLES
                                and c.get("entity") in references)
            cartes_de(valeur, references, trouvees)
    elif isinstance(noeud, list):
        for valeur in noeud:
            cartes_de(valeur, references, trouvees)
    return trouvees


def recopier(noeud, ancienne, nouvelle):
    """La carte de référence, où l'appareil de référence est remplacé partout par le nouveau."""
    if isinstance(noeud, dict):
        return {cle: recopier(valeur, ancienne, nouvelle) for cle, valeur in noeud.items()}
    if isinstance(noeud, list):
        return [recopier(valeur, ancienne, nouvelle) for valeur in noeud]
    if isinstance(noeud, str):
        return re.sub(r"(?<![a-z0-9_.])" + re.escape(ancienne) + r"(?![a-z0-9_])", nouvelle, noeud)
    return noeud


def ajouter_carte(ha, cible, nom):
    """Le bouton de l'appareil sur le tableau de bord : copie de celui d'un appareil déjà réglé de la même
    façon (même sorte : prise ou lumière), placée juste après lui. Rien n'est déplacé ni retiré."""
    references = [e for e in regles_la_nuit(ha, cible) if e.split(".")[0] == cible.split(".")[0]]
    etiquette = nom[:1].upper() + nom[1:]
    ajoutees = deja = 0
    for tableau in [{"url_path": None, "title": "Aperçu", "mode": "storage"}] + ha.cmd("lovelace/dashboards/list"):
        if tableau.get("mode") != "storage":
            continue
        try:
            config = ha.cmd("lovelace/config", url_path=tableau["url_path"], force=True)
        except Arret:
            continue   # tableau de bord automatique : rien d'enregistré
        if cite(config, cible):
            deja += 1
            print(f"✓ « {etiquette} » est déjà sur le tableau de bord « {tableau['title']} » : rien à ajouter.")
            continue
        avant = copy.deepcopy(config)
        modeles = cartes_de(config, references, [])
        if not modeles:
            continue
        reference = modeles[0][1]["entity"]   # un seul appareil de référence par tableau de bord
        for liste, modele in [m for m in modeles if m[1]["entity"] == reference]:
            carte = recopier(modele, reference, cible)
            if "name" in carte:
                carte["name"] = etiquette
            if "icon" in carte and "guirlande" in simplifier(nom):
                carte["icon"] = "mdi:string-lights"
            liste.insert(next(i for i, c in enumerate(liste) if c is modele) + 1, carte)
        SAUVEGARDES.mkdir(exist_ok=True)
        copie = SAUVEGARDES / f"tableau-{tableau['url_path'] or 'apercu'}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        copie.write_text(json.dumps(avant, ensure_ascii=False, indent=1))
        ha.cmd("lovelace/config/save", url_path=tableau["url_path"], config=config)
        if not cite(ha.cmd("lovelace/config", url_path=tableau["url_path"], force=True), cible):
            raise Arret(f"Le tableau de bord « {tableau['title']} » n'a pas gardé le bouton. Sa copie d'avant : {copie}")
        ajoutees += 1
        voisin = modeles[0][1].get("name") or reference
        print(f"✓ Bouton « {etiquette} » ajouté sur le tableau de bord « {tableau['title']} », juste après « {voisin} ».")
        print(f"  Copie du tableau de bord d'avant : {copie}")
    if not ajoutees and not deja:
        print("✗ Bouton non ajouté : je n'ai trouvé sur aucun tableau de bord le bouton d'une autre "
              + ("lumière" if cible.startswith("light.") else "prise") + " réglée de la même façon, pour le placer à côté.\n"
              f"  Identifiant à donner pour créer le bouton à la main : {cible}")


def main():
    try:
        load_env()
        options = [a for a in sys.argv[1:] if a.startswith("--")]
        if [o for o in options if o != "--carte"]:
            raise Arret(f"Option inconnue : {[o for o in options if o != '--carte'][0]} (la seule option est --carte).")
        texte = " ".join(a for a in sys.argv[1:] if not a.startswith("--"))
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            soleil = ha.rest("GET", "/api/states/sun.sun", absent=True)
            if not soleil:
                raise Arret("Home Assistant ne suit pas le soleil (sun.sun absent) : impossible de régler l'éclairage de nuit.")
            cible = trouver(ha, texte) if texte else prise_tuya(ha)
            etat = ha.rest("GET", f"/api/states/{cible}", absent=True)
            if not etat:
                raise Arret(f"Home Assistant ne connaît pas « {cible} ».")
            nom = etat["attributes"].get("friendly_name", cible)
            ha.rest("POST", "/api/config/automation/config/" + PREFIXE + cible.split(".")[1], {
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
            print(f"✓ « {nom} » ({cible}) s'allumera au coucher du soleil et s'éteindra au lever.")
            allumer_maintenant(ha, cible, nom, etat["state"], soleil)
            print("  Pour la modifier ou l'arrêter : Home Assistant > Paramètres > Automatisations et scènes.")
            if "--carte" in options:
                ajouter_carte(ha, cible, nom)
    except (Arret, requests.RequestException, WebSocketException, OSError, ValueError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
