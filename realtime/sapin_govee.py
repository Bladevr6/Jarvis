#!/usr/bin/env python3
"""Sapin Govee H6840 : ce que le service en ligne de Govee sait lancer sur le sapin (scènes, effets DIY, instantanés).

    cd ~/jarvis/realtime && python3 sapin_govee.py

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
import sys
import uuid
from pathlib import Path

import requests

from assist_setup import Arret, load_env

ICI = Path(__file__).resolve().parent
MODELE = "H6840"
LISTE = ICI / "sapin_govee.json"


def cle():
    """La clé Govee du config.env ; demandée et rangée si elle n'y est pas encore."""
    if os.environ.get("GOVEE_API_KEY"):
        return os.environ["GOVEE_API_KEY"]
    print("Clé API Govee : appli Govee Home > Profil > roue dentée > « Demander une clé API » (reçue par courriel).")
    valeur = getpass.getpass("Collez la clé ici (rien ne s'affiche), puis Entrée : ").strip()
    if not valeur:
        raise Arret("Aucune clé donnée.")
    fichier = ICI / "config.env"
    lignes = [l for l in fichier.read_text().splitlines() if not l.strip().startswith("GOVEE_API_KEY=")]
    fichier.write_text("\n".join(lignes).rstrip("\n") + f"\n\n# Clé du service en ligne Govee (scènes et effets DIY du sapin)\nGOVEE_API_KEY={valeur}\n")
    print("  ✓ Clé rangée dans config.env")
    return valeur


class Govee:
    def __init__(self, valeur):
        self.base = os.environ.get("GOVEE_API_URL", "https://openapi.api.govee.com").rstrip("/")
        self.entetes = {"Govee-API-Key": valeur, "Content-Type": "application/json"}

    def appel(self, methode, chemin, charge=None):
        r = requests.request(methode, self.base + chemin, headers=self.entetes, json=charge, timeout=30)
        if r.status_code in (401, 403):
            raise Arret("Govee refuse la clé. Pour en donner une autre : supprimez la ligne GOVEE_API_KEY du config.env.")
        if r.status_code == 429:
            raise Arret("Govee demande d'attendre (trop de demandes) : réessayez dans quelques minutes.")
        if r.status_code >= 400:
            raise Arret(f"Govee a répondu {r.status_code} à {chemin} : {r.text[:200]}")
        return r.json()

    def options(self, chemin, appareil):
        """Les choix proposés par Govee pour cet appareil (scènes ou effets DIY) : [{name, value}, ...]."""
        d = self.appel("POST", chemin, {"requestId": str(uuid.uuid4()),
                                         "payload": {"sku": appareil["sku"], "device": appareil["device"]}})
        return [o for c in d.get("payload", {}).get("capabilities", [])
                for o in c.get("parameters", {}).get("options", []) if "name" in o]


def montrer(titre, choix):
    print(f"\n{titre} : {len(choix)}")
    if choix:
        print("  " + " | ".join(sorted(str(o["name"]) for o in choix)))


def main():
    try:
        load_env()
        govee = Govee(cle())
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
