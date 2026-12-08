#!/usr/bin/env python3
"""Éclairage extérieur : allume une prise (ou une lumière) au coucher du soleil, l'éteint au lever.

    cd ~/jarvis/realtime && python3 eclairage_nuit.py                         # la prise Tuya, s'il n'y en a qu'une
    cd ~/jarvis/realtime && python3 eclairage_nuit.py guirlande exterieur     # l'appareil qui porte ce nom
    cd ~/jarvis/realtime && python3 eclairage_nuit.py switch.ma_prise         # ou son identifiant
    cd ~/jarvis/realtime && python3 eclairage_nuit.py guirlande exterieur --carte   # et son bouton au tableau de bord

Crée (ou remet à jour) une automatisation de Home Assistant, visible et modifiable ensuite dans
Paramètres > Automatisations et scènes. Elle se remet d'aplomb toute seule au démarrage de Home Assistant
et quand l'appareil revient en ligne. S'il fait déjà nuit, l'appareil est allumé tout de suite.
Sans risque à relancer : une automatisation déjà en place n'est pas touchée ; si elle a été modifiée entre-temps,
elle est remise à neuf et son ancienne version est gardée dans ~/sauvegardes-ha.

Le nom est celui que Home Assistant affiche, accents et majuscules indifférents. Seules les prises (switch.…)
et les lumières (light.…) sont acceptées : jamais un volet, une porte ou une serrure. Une prise dont le nom
fait penser à un garage, un portail, une serrure ou une alarme n'est réglée qu'après confirmation.

--carte : ajoute aussi le bouton de l'appareil sur le tableau de bord, juste après celui d'un appareil déjà
réglé de la même façon et avec la même présentation. Le tableau de bord est d'abord copié dans ~/sauvegardes-ha.
"""
import copy
import difflib
import json
import os
import re
import sys
import time
import unicodedata
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from websockets.exceptions import WebSocketException

from assist_setup import HA, Arret, load_env

DOMAINES = ("switch", "light")
IDENTIFIANT = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
PREFIXE = "eclairage_nuit_"
SAUVEGARDES = Path.home() / "sauvegardes-ha"
# Cartes à un seul appareil, que l'on peut recopier pour un autre sans rien casser
CARTES_SIMPLES = {"custom:mushroom-entity-card", "custom:mushroom-light-card", "tile", "button", "light", "entity"}
# Une « prise » peut être le relais d'une porte ou d'une alarme : ces noms demandent une confirmation
SENSIBLES = ("garage", "portail", "serrure", "gache", "alarme", "sirene")
EXEMPLE = "python3 eclairage_nuit.py"


def simplifier(texte):
    """« Guirlande Extérieure » -> « guirlande exterieure » : pour comparer des noms sans accents ni majuscules."""
    sans = "".join(c for c in unicodedata.normalize("NFD", str(texte or "").lower()) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sans).split())


def mention(entite, large=False):
    """L'identifiant écrit en entier, pas celui d'un voisin (switch.x dans switch.x_2). large : aussi dans states.switch.x."""
    return re.compile(("(?<![a-z0-9_])" if large else "(?<![a-z0-9_.])") + re.escape(entite) + "(?![a-z0-9_])")


def garder(nom, contenu, quoi):
    """Écrit une copie de sécurité dans ~/sauvegardes-ha, sans jamais en écraser une autre ; renvoie son chemin.
    quoi : ce qui allait être modifié, pour dire qu'il ne l'a pas été si la copie échoue."""
    base = f"{nom}-{time.strftime('%Y%m%d-%H%M%S')}"
    try:
        SAUVEGARDES.mkdir(exist_ok=True)
        for n in range(1, 100):
            copie = SAUVEGARDES / (base + (f"-{n}" if n > 1 else "") + ".json")
            try:
                with open(copie, "x", encoding="utf-8") as fichier:
                    json.dump(contenu, fichier, ensure_ascii=False, indent=1)
                return copie
            except FileExistsError:
                continue
        raise OSError("trop de copies dans la même seconde")
    except OSError as e:
        raise Arret(f"Impossible d'écrire la copie de sécurité dans {SAUVEGARDES} ({e.strerror or e}) : "
                    f"{quoi} n'a pas été modifié.")


def prise_tuya(ha):
    """La seule prise de l'intégration Tuya, pour ne pas avoir à taper son nom. Les réglages rangés à côté
    par Home Assistant (sécurité enfant, voyant...) ont une catégorie : on ne garde que la prise elle-même."""
    prises = [e["entity_id"] for e in ha.cmd("config/entity_registry/list")
              if e["platform"] == "tuya" and e["entity_id"].startswith("switch.")
              and not e["entity_category"] and not e["disabled_by"]]
    if len(prises) == 1:
        return prises[0]
    raise Arret(f"Indiquez l'appareil à allumer la nuit, par exemple : {EXEMPLE} guirlande exterieur\n"
                + ("Prises Tuya trouvées : " + ", ".join(prises) if prises else "Aucune prise Tuya trouvée."))


def appareils(ha):
    """Les prises et les lumières de Home Assistant : {identifiant: nom affiché}. Les réglages rangés à côté
    d'un appareil (sécurité enfant, voyant...) ont une catégorie : écartés, comme ce qui est désactivé ou masqué."""
    ecartes = {e["entity_id"] for e in ha.cmd("config/entity_registry/list")
               if e.get("entity_category") or e.get("disabled_by") or e.get("hidden_by")}
    return {s["entity_id"]: s["attributes"].get("friendly_name") or s["entity_id"]
            for s in ha.rest("GET", "/api/states")
            if s["entity_id"].split(".")[0] in DOMAINES and s["entity_id"] not in ecartes}


def contient(nom, mot):
    """Le mot est dans le nom, à une terminaison près (« extérieure » ou « extérieurs » pour « extérieur »)."""
    return mot in nom or any(len(m) >= 4 and mot.startswith(m) and len(mot) - len(m) <= 2 for m in nom.split())


def trouver(ha, texte):
    """L'identifiant de l'appareil désigné par son identifiant (switch.ma_prise) ou par son nom."""
    propre = texte.strip().lower()
    if IDENTIFIANT.fullmatch(propre) and propre.split(".")[0] in DOMAINES:
        return propre
    voulu = simplifier(texte)
    if not voulu:
        raise Arret(f"Indiquez le nom de l'appareil, par exemple : {EXEMPLE} guirlande exterieur")
    connus = appareils(ha)
    noms = {eid: simplifier(nom) for eid, nom in connus.items()}

    def lignes(choix):
        return "\n".join(f"  {e}  —  {connus[e]}" for e in sorted(choix))
    exacts = [e for e, n in noms.items() if n == voulu]
    if len(exacts) == 1:
        return exacts[0]
    # Sinon les appareils dont le nom contient tous les mots donnés. Un nom presque identique à ce qui est tapé
    # (une lettre d'écart) rend le choix incertain : dans ce cas on demande, on ne choisit pas à la place.
    trouves = exacts or [e for e, n in noms.items() if all(contient(n, mot) for mot in voulu.split())]
    voisins = [e for e, n in noms.items()
               if e not in trouves and difflib.SequenceMatcher(None, voulu, n).ratio() >= 0.85]
    if len(trouves) == 1 and not voisins:
        return trouves[0]
    if trouves:
        raise Arret(f"Plusieurs appareils correspondent à « {texte} » :\n{lignes(trouves + voisins)}\n"
                    f"Relancez avec l'identifiant voulu, par exemple : {EXEMPLE} {sorted(trouves)[0]}")
    if IDENTIFIANT.fullmatch(propre):
        raise Arret(f"« {propre} » n'est ni une prise (switch.…) ni une lumière (light.…) : "
                    "l'éclairage de nuit ne se règle que sur celles-ci.")
    proches = difflib.get_close_matches(voulu, sorted(set(noms.values())), n=4, cutoff=0.5)
    prises = sorted(e for e in connus if e.startswith("switch.")) or sorted(connus)
    raise Arret(f"Aucune prise ni lumière ne s'appelle « {texte} » dans Home Assistant.\n"
                "(Un nom donné dans l'application du fabricant — Meross, Tuya… — n'est pas toujours connu de "
                "Home Assistant.)\n"
                + ("Noms les plus proches :\n" + lignes(e for e, n in noms.items() if n in proches) + "\n" if proches else "")
                + "Prises et lumières connues :\n" + lignes(connus) + "\n"
                + (f"Repérez la bonne ligne et relancez avec son identifiant (le mot avant le tiret), par exemple : "
                   f"{EXEMPLE} {prises[0]}\n" if prises else "")
                + "Une ligne « multiprise » sans numéro de prise commande toute la multiprise.")


def confirmer(cible, nom):
    """Dernier garde-fou avant de régler une prise dont le nom fait penser à une porte, un portail ou une alarme."""
    if cible.startswith("switch.") and any(mot in simplifier(cible + " " + nom) for mot in SENSIBLES):
        print(f"⚠ « {nom} » ({cible}) : ce nom fait penser à une porte de garage, un portail, une serrure ou une alarme.\n"
              "  Ce réglage l'allumerait tous les soirs et l'éteindrait tous les matins.")
        try:
            reponse = input("  Est-ce bien une simple prise d'éclairage ? (o/n) : ").strip().lower()
        except EOFError:
            reponse = ""
        if reponse[:1] != "o":
            raise Arret("Rien n'a été modifié.")


def automatisation(cible, nom):
    return {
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
    }


def enregistrer(ha, cible, nom):
    """Crée l'automatisation de l'appareil, ou la remet à neuf si elle a changé ; renvoie son numéro."""
    numero = PREFIXE + cible.split(".")[1]
    ancienne = ha.rest("GET", "/api/config/automation/config/" + numero, absent=True)
    if ancienne and not mention(cible, large=True).search(json.dumps(ancienne)):
        # Ce numéro sert déjà à un autre appareil (switch.x et light.x) : chacun garde la sienne
        numero = PREFIXE + cible.replace(".", "_")
        ancienne = ha.rest("GET", "/api/config/automation/config/" + numero, absent=True)
    voulue = automatisation(cible, nom)
    if ancienne and {cle: valeur for cle, valeur in ancienne.items() if cle != "id"} == voulue:
        return numero
    if ancienne:
        print(f"  L'automatisation de « {nom} » avait été modifiée : elle est remise à neuf.\n"
              f"  Son ancienne version est gardée dans {garder('automatisation-' + numero, ancienne, 'son réglage')}")
    ha.rest("POST", "/api/config/automation/config/" + numero, voulue)
    return numero


def mettre_en_route(ha, numero):
    """Vérifie que Home Assistant a bien chargé l'automatisation, et la remet en marche si elle avait été arrêtée."""
    for _ in range(10):
        chargee = next((s for s in ha.rest("GET", "/api/states") if s["entity_id"].startswith("automation.")
                        and s["attributes"].get("id") == numero and s["state"] in ("on", "off")), None)
        if chargee:
            break
        time.sleep(1)
    else:
        raise Arret("L'automatisation est enregistrée, mais Home Assistant ne l'a pas mise en route.\n"
                    "Redémarrez Home Assistant, puis relancez la même commande.")
    if chargee["state"] == "off":
        ha.rest("POST", "/api/services/automation/turn_on", {"entity_id": chargee["entity_id"]})
        print("  (Cette automatisation était arrêtée dans Home Assistant : elle est remise en marche.)")


def heure(soleil, moment, fuseau):
    quand = datetime.fromisoformat(soleil["attributes"][moment])
    try:
        quand = quand.astimezone(ZoneInfo(fuseau))   # l'heure de la maison, telle que réglée dans Home Assistant
    except (KeyError, ValueError, TypeError, OSError):
        quand = quand.astimezone()                   # fuseau inconnu de cette machine : son heure à elle
    return f"{quand:le %d/%m à %H:%M}"


def allumer_maintenant(ha, cible, nom, etat, soleil, fuseau):
    """Il fait déjà nuit : sans cela, l'appareil resterait éteint jusqu'au coucher du soleil du lendemain."""
    nuit = soleil["state"] == "below_horizon"
    if etat == "unavailable":
        print(f"  ⚠ Home Assistant ne joint pas « {nom} » en ce moment : "
              + ("l'appareil s'allumera dès son retour." if nuit else "vérifiez qu'il est branché et sur le Wi-Fi."))
    if not nuit:
        print(f"  Prochain coucher du soleil : {heure(soleil, 'next_setting', fuseau)}")
        if etat == "on":
            print("  Il fait jour et l'appareil est allumé : éteignez-le si vous ne voulez pas qu'il le reste jusqu'à demain matin.")
        return
    extinction = f"Extinction au lever du soleil, {heure(soleil, 'next_rising', fuseau)}."
    if etat == "on":
        print(f"  Il fait nuit et l'appareil est déjà en marche. {extinction}")
    elif etat != "unavailable":
        try:
            ha.rest("POST", f"/api/services/{cible.split('.')[0]}/turn_on", {"entity_id": cible})
            for _ in range(10):
                time.sleep(1)
                if ha.rest("GET", f"/api/states/{cible}")["state"] == "on":
                    print(f"  Il fait nuit : « {nom} » vient de s'allumer. {extinction}")
                    return
        except Arret:
            pass   # Home Assistant n'a pas réussi à commander l'appareil : même avertissement
        print(f"  ⚠ Il fait nuit et l'allumage a été demandé, mais Home Assistant ne voit pas « {nom} » en marche : "
              "vérifiez l'appareil.")


def regles_la_nuit(ha, sauf):
    """Les autres prises et lumières qui ont déjà leur « Éclairage de nuit », dans l'ordre de leur création."""
    autres = []
    for etat in ha.rest("GET", "/api/states"):
        numero = str(etat["attributes"].get("id", ""))
        if etat["entity_id"].startswith("automation.") and numero.startswith(PREFIXE):
            reglage = ha.rest("GET", "/api/config/automation/config/" + numero, absent=True) or {}
            for citee in re.findall(r'"((?:switch|light)\.[a-z0-9_]+)"', json.dumps(reglage)):
                if citee != sauf and citee not in autres:
                    autres.append(citee)
    return autres


def a_son_bouton(config, entite):
    """Vrai si une carte ou une ligne de liste du tableau de bord est celle de l'appareil."""
    return f'"{entite}"' in json.dumps(config)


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
        return mention(ancienne, large=True).sub(nouvelle, noeud)
    return noeud


def ajouter_carte(ha, cible, nom):
    """Le bouton de l'appareil sur le tableau de bord : copie de celui d'un appareil déjà réglé de la même
    façon (même sorte : prise ou lumière), placée juste après lui. Rien n'est déplacé ni retiré."""
    references = [e for e in regles_la_nuit(ha, cible) if e.split(".")[0] == cible.split(".")[0]]
    etiquette = nom[:1].upper() + nom[1:]
    tableaux = ha.cmd("lovelace/dashboards/list")
    if not any(t.get("url_path") == "lovelace" for t in tableaux):   # le tableau de bord d'origine, s'il n'est pas listé
        tableaux.insert(0, {"url_path": None, "title": "Aperçu", "mode": "storage"})
    traites = 0
    for tableau in tableaux:
        if tableau.get("mode") != "storage":
            continue
        try:
            config = ha.cmd("lovelace/config", url_path=tableau["url_path"], force=True)
        except Arret:
            continue   # tableau de bord automatique : rien d'enregistré
        titre = tableau.get("title") or tableau["url_path"]
        if a_son_bouton(config, cible):
            traites += 1
            print(f"✓ « {etiquette} » est déjà sur le tableau de bord « {titre} » : rien à ajouter.")
            continue
        avant = copy.deepcopy(config)
        modeles = cartes_de(config, references, [])
        if not modeles:
            continue
        reference = modeles[0][1]["entity"]   # un seul appareil de référence par tableau de bord
        for liste, modele in [m for m in modeles if m[1]["entity"] == reference]:
            carte = recopier(modele, reference, cible)
            if isinstance(carte.get("name"), str):
                carte["name"] = etiquette
            if "icon" in carte and "guirlande" in simplifier(nom):
                carte["icon"] = "mdi:string-lights"
            liste.insert(next(i for i, c in enumerate(liste) if c is modele) + 1, carte)
        traites += 1
        copie = garder(f"tableau-{tableau['url_path'] or 'apercu'}", avant, "le tableau de bord")
        try:
            ha.cmd("lovelace/config/save", url_path=tableau["url_path"], config=config)
            if not a_son_bouton(ha.cmd("lovelace/config", url_path=tableau["url_path"], force=True), cible):
                raise Arret("il n'a pas gardé le bouton")
        except Arret as e:
            print(f"⚠ Tableau de bord « {titre} » : bouton non ajouté ({e}).")
            continue
        voisin = modeles[0][1]["name"] if isinstance(modeles[0][1].get("name"), str) else reference
        print(f"✓ Bouton « {etiquette} » ajouté sur le tableau de bord « {titre} », juste après « {voisin} ».")
        print(f"  Copie du tableau de bord d'avant : {copie}")
    if not traites:
        print("✗ Bouton non ajouté : je n'ai trouvé sur aucun tableau de bord le bouton d'une autre "
              + ("lumière" if cible.startswith("light.") else "prise") + " réglée de la même façon, pour le placer à côté.\n"
              f"  Identifiant à donner pour créer le bouton à la main : {cible}")


def main():
    try:
        load_env()
        # « --carte », mais aussi « -carte » ou « —carte » (tiret long d'un copier-coller)
        options = [a for a in sys.argv[1:] if a and a[0] in "-–—"]
        inconnues = [o for o in options if o.lstrip("-–—").lower() != "carte"]
        if inconnues:
            raise Arret(f"Option inconnue : {inconnues[0]} (la seule option est --carte).")
        texte = " ".join(a for a in sys.argv[1:] if a not in options)
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            soleil = ha.rest("GET", "/api/states/sun.sun", absent=True)
            if not soleil:
                raise Arret("Home Assistant ne suit pas le soleil (sun.sun absent) : impossible de régler l'éclairage de nuit.")
            cible = trouver(ha, texte) if texte.strip() else prise_tuya(ha)
            etat = ha.rest("GET", f"/api/states/{cible}", absent=True)
            if not etat:
                raise Arret(f"Home Assistant ne connaît pas « {cible} ».")
            nom = etat["attributes"].get("friendly_name") or cible
            confirmer(cible, nom)
            mettre_en_route(ha, enregistrer(ha, cible, nom))
            print(f"✓ « {nom} » ({cible}) s'allumera au coucher du soleil et s'éteindra au lever.")
            allumer_maintenant(ha, cible, nom, etat["state"], soleil, ha.rest("GET", "/api/config").get("time_zone"))
            print("  Pour la modifier ou l'arrêter : Home Assistant > Paramètres > Automatisations et scènes.")
            if options:
                ajouter_carte(ha, cible, nom)
    except KeyboardInterrupt:
        sys.exit("\n✗ Arrêté à votre demande (Ctrl-C). Vous pouvez relancer la même commande.")
    except Arret as e:
        sys.exit(f"✗ {e}")
    except BrokenPipeError:
        sys.exit(1)   # la sortie a été coupée (commande suivie de « | head » par exemple) : rien à ajouter
    except (requests.RequestException, WebSocketException, OSError) as e:
        sys.exit(f"✗ Home Assistant ne répond pas à l'adresse {os.environ.get('HA_URL', 'http://127.0.0.1:8123')} "
                 f"(est-il démarré ?). Détail : {type(e).__name__}")
    except ValueError as e:
        sys.exit(f"✗ Réponse inattendue de Home Assistant : {e}")


if __name__ == "__main__":
    main()
