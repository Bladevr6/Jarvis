#!/usr/bin/env python3
"""Sapin Govee H6840 : ce que le service en ligne de Govee sait lancer sur le sapin (scènes, effets DIY, instantanés).

    cd ~/jarvis/realtime && python3 sapin_govee.py                    # lit la liste des scènes (ne change rien)
    cd ~/jarvis/realtime && python3 sapin_govee.py --essai            # essai guidé : couleur, luminosité, scènes, DIY
    cd ~/jarvis/realtime && python3 sapin_govee.py --essai "Aurora"   # ou seulement la scène nommée (après la couleur)

Les effets composés dans l'appli Govee (DIY) et ses scènes ne passent pas par le réseau de la maison : seul le
service en ligne de Govee sait les lancer. Il demande une clé gratuite, à obtenir dans l'appli Govee Home
(Profil > roue dentée > « Demander une clé API » ; elle arrive par courriel).

Au premier lancement, le script demande cette clé (rien ne s'affiche pendant qu'on la colle) et la range dans
config.env, sur le Pi seulement. Il ne fait ensuite que LIRE : la liste des scènes, des effets DIY enregistrés et
des instantanés du sapin, gardée dans sapin_govee.json. Il n'allume ni ne change rien.
"""
import getpass
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

import requests

import sapin_ambiances
from assist_setup import Arret, load_env

ICI = Path(__file__).resolve().parent
MODELE = "H6840"
FORME_CLE = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
COMMENTAIRE = "# Clé du service en ligne Govee (scènes et effets DIY du sapin)"
LISTE = ICI / "sapin_govee.json"


def reconnaitre(texte):
    """La clé telle que Govee l'envoie (36 caractères avec quatre tirets), même collée deux fois ou avec du texte autour."""
    trouve = FORME_CLE.search(texte or "")
    return trouve.group(0) if trouve else None


def ranger(valeur):
    """Écrit la clé dans config.env (valeur None : l'en retire)."""
    fichier = ICI / "config.env"
    lignes = [l for l in fichier.read_text().splitlines() if not l.strip().startswith("GOVEE_API_KEY=") and l != COMMENTAIRE]
    texte = "\n".join(lignes).rstrip("\n") + "\n"
    fichier.write_text(texte + (f"\n{COMMENTAIRE}\nGOVEE_API_KEY={valeur}\n" if valeur else ""))


def cle():
    """La clé Govee du config.env ; demandée et rangée si elle n'y est pas (ou n'en est pas une)."""
    rangee = os.environ.get("GOVEE_API_KEY", "")
    valeur = reconnaitre(rangee)
    if valeur:
        if valeur != rangee:
            ranger(valeur)
        return valeur
    print("Clé API Govee : appli Govee Home > Profil > roue dentée > « Demander une clé API » (reçue par courriel).")
    for essai in range(3):
        saisie = getpass.getpass("Collez la clé ici (rien ne s'affiche), puis Entrée : ").strip()
        if not saisie:
            raise Arret("Aucune clé donnée.")
        valeur = reconnaitre(saisie) or (saisie if essai == 2 else None)   # au troisième essai, on tente tel quel
        if valeur:
            break
        print(f"  Ce texte ({len(saisie)} caractères) ne ressemble pas à une clé Govee : elle fait 36 caractères, avec quatre\n"
              "  tirets, par exemple 1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d. Copiez seulement la clé depuis le courriel de Govee.")
    ranger(valeur)
    print("  ✓ Clé rangée dans config.env")
    return valeur


class Govee:
    def __init__(self, valeur):
        self.base = os.environ.get("GOVEE_API_URL", "https://openapi.api.govee.com").rstrip("/")
        self.entetes = {"Govee-API-Key": valeur, "Content-Type": "application/json"}
        self.acceptee = False   # devient vrai dès que Govee a répondu normalement avec cette clé

    def appel(self, methode, chemin, charge=None):
        r = requests.request(methode, self.base + chemin, headers=self.entetes, json=charge, timeout=30)
        if r.status_code in (401, 403):
            try:
                dit = r.json().get("message") or r.json().get("msg") or ""
            except ValueError:
                dit = r.text[:120]
            if self.acceptee:   # la clé vient de servir : c'est cette demande-ci que Govee refuse, pas la clé
                raise Arret(f"Govee a refusé la demande {chemin} (réponse {r.status_code} {dit}).")
            ranger(None)
            raise Arret(f"Govee refuse cette clé (réponse {r.status_code} {dit}). Je l'ai retirée du config.env.\n"
                        "  Vérifiez-la dans le courriel de Govee (une clé toute neuve peut mettre quelques minutes à marcher),\n"
                        "  puis relancez la commande pour la redonner.")
        if r.status_code == 429:
            raise Arret("Govee demande d'attendre (trop de demandes) : réessayez dans quelques minutes.")
        if r.status_code >= 400:
            raise Arret(f"Govee a répondu {r.status_code} à {chemin} : {r.text[:200]}")
        self.acceptee = True
        return r.json()

    def options(self, chemin, appareil):
        """Les choix proposés par Govee pour cet appareil (scènes ou effets DIY) : [{name, value}, ...]."""
        d = self.appel("POST", chemin, {"requestId": str(uuid.uuid4()),
                                         "payload": {"sku": appareil["sku"], "device": appareil["device"]}})
        return [o for c in d.get("payload", {}).get("capabilities", [])
                for o in c.get("parameters", {}).get("options", []) if "name" in o]


def essai(govee, noms):
    """Essai guidé, directement par le service Govee et sans Home Assistant : Govee répond « réussi » même quand le
    sapin n'obéit pas, seuls les yeux peuvent trancher. Envoie une couleur, une luminosité, quelques scènes, les
    effets DIY et les instantanés enregistrés, demande à chaque fois si le sapin a changé, et résume."""
    if not LISTE.exists():
        raise Arret("Pas encore de liste : lancez d'abord  python3 sapin_govee.py")
    liste = json.loads(LISTE.read_text())
    scenes = sapin_ambiances.scenes_du_sapin(liste)
    sapin = {"sku": liste["sku"], "device": liste["device"]}
    resume = []

    def envoyer(capacite):
        r = requests.post(govee.base + "/router/api/v1/device/control", headers=govee.entetes, timeout=30,
                          json={"requestId": str(uuid.uuid4()), "payload": {**sapin, "capability": capacite}})
        try:
            dit = r.json().get("capability", {}).get("state", {}).get("status") or r.json().get("msg") or r.json().get("message")
        except ValueError:
            dit = r.text[:80]
        return f"{r.status_code} {dit}"

    def etape(titre, capacite):
        reponse = envoyer(capacite)
        time.sleep(3)
        while True:
            vu = input(f"{titre} (Govee répond : {reponse}). Le sapin a-t-il changé ? (o/n) : ").strip().lower()[:1]
            if vu in ("o", "y", "n"):
                break
        resume.append(f"{titre} -> Govee : {reponse} | sapin changé : {'oui' if vu != 'n' else 'NON'}")

    try:
        print("Essai par le service en ligne de Govee. Regardez le sapin et répondez o (oui) ou n (non) à chaque étape.\n")
        envoyer({"type": "devices.capabilities.on_off", "instance": "powerSwitch", "value": 1})   # allumé, sans question
        etape("1. Couleur rouge", {"type": "devices.capabilities.color_setting", "instance": "colorRgb", "value": 0xFF0000})
        etape("2. Luminosité à 20 %", {"type": "devices.capabilities.range", "instance": "brightness", "value": 20})
        envoyer({"type": "devices.capabilities.range", "instance": "brightness", "value": 100})
        a_essayer = noms or [n for n in ("Snowfall", "Rainbow", "Christmas", "Aurora") if n in scenes]
        a_essayer += [n for n in scenes if n.endswith(" (DIY)") and n not in a_essayer]
        for n, nom in enumerate(a_essayer, 3):
            if nom not in scenes:
                resume.append(f"Scène inconnue : {nom}")
                continue
            scene = scenes[nom]
            etape(f"{n}. Scène « {nom} »", {"type": "devices.capabilities.dynamic_scene", "instance": scene["instance"],
                                            "value": scene["valeur"]})
        for instantane in liste.get("instantanes", []):
            etape(f"Instantané « {instantane['name']} »", {"type": "devices.capabilities.dynamic_scene", "instance": "snapshot",
                                                          "value": instantane["value"]})
    except (KeyboardInterrupt, EOFError):
        resume.append("Essai interrompu")
    print("\n===== RÉSUMÉ À COPIER =====\n" + "\n".join(resume) + "\n===========================")


def montrer(titre, choix):
    print(f"\n{titre} : {len(choix)}")
    if choix:
        print("  " + " | ".join(sorted(str(o["name"]) for o in choix)))


def main():
    try:
        load_env()
        govee = Govee(cle())
        if "--essai" in sys.argv:
            essai(govee, [a for a in sys.argv[1:] if a != "--essai"])
            return
        appareils = govee.appel("GET", "/router/api/v1/user/devices").get("data", [])
        sapins = [a for a in appareils if a.get("sku") == MODELE]
        if len(sapins) != 1:
            raise Arret(f"{len(sapins)} appareil {MODELE} sur ce compte Govee. Appareils vus : "
                        + (", ".join(f"{a.get('deviceName')} ({a.get('sku')})" for a in appareils) or "aucun"))
        sapin = sapins[0]
        capacites = {c.get("instance"): c for c in sapin.get("capabilities", [])}
        resultat = {
            "sku": sapin["sku"], "device": sapin["device"], "nom": sapin.get("deviceName"),
            "capacites": sorted(k for k in capacites if k),
            "scenes": govee.options("/router/api/v1/device/scenes", sapin),
            "diy": govee.options("/router/api/v1/device/diy-scenes", sapin),
            "instantanes": [o for o in capacites.get("snapshot", {}).get("parameters", {}).get("options", []) if "name" in o],
        }
        if not resultat["scenes"]:   # réponse vide ou inattendue : ne pas écraser une liste qui marche
            raise Arret("Govee n'a renvoyé aucune scène pour le sapin : la liste déjà enregistrée, s'il y en a une, est gardée.")
        LISTE.write_text(json.dumps(resultat, ensure_ascii=False, indent=1))
        print(f"\nSapin « {resultat['nom']} » vu par Govee. Réglages proposés : {', '.join(resultat['capacites'])}")
        montrer("Scènes de l'appli", resultat["scenes"])
        montrer("Effets DIY enregistrés", resultat["diy"])
        montrer("Instantanés", resultat["instantanes"])
        print(f"\nListe complète gardée dans {LISTE.name}. Rien n'a été changé sur le sapin.")
    except (Arret, requests.RequestException, ValueError, OSError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
