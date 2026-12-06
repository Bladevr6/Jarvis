#!/usr/bin/env python3
"""Sapin Govee H6840 : ses vrais réglages dans Home Assistant, et la carte « Sapin de Noël » du tableau de bord.

    cd ~/jarvis/realtime && python3 sapin_setup.py             # installe ce qui manque (sans risque à relancer)
    cd ~/jarvis/realtime && python3 sapin_setup.py --etat      # dit seulement où on en est, ne change rien
    cd ~/jarvis/realtime && python3 sapin_setup.py --retirer   # retire le dossier ajouté à l'intégration Govee

Home Assistant 2026.9 ne sait qu'allumer et éteindre ce modèle. Le script ajoute un petit dossier
(sapin/custom_components/govee_light_local) qui apprend le H6840 à l'intégration officielle « Govee lights
local » ; elle reste en place, avec la même entité et les mêmes automatisations. Rien d'autre n'est modifié.
Avant d'y toucher, le dossier de Home Assistant est sauvegardé dans ~/sauvegardes-ha. Si le sapin ne répond
plus correctement après l'installation, le script retire le dossier de lui-même.

Il copie ensuite la carte animée (dashboard/sapin-noel-card.js) dans le dossier www de Home Assistant et la
déclare dans les ressources du tableau de bord. Il n'ajoute pas la carte au tableau de bord : cela se fait à
la main (« + », puis chercher « Sapin »), à l'endroit voulu. Pour l'enlever, supprimer la carte du tableau de bord.
"""
import hashlib
import os
import shutil
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path

import requests
from websockets.exceptions import WebSocketException

from assist_setup import HA, Arret, load_env

ENTITE = "light.h6840"
DOMAINE = "govee_light_local"
SOURCE = Path(__file__).resolve().parent.parent / "sapin" / "custom_components" / DOMAINE
CARTE = Path(__file__).resolve().parent.parent / "dashboard" / "sapin-noel-card.js"
SAUVEGARDES = Path.home() / "sauvegardes-ha"
GARDEES = 5   # sauvegardes conservées (les plus anciennes sont supprimées)
# Ce qui ne sert pas à revenir en arrière et pèse lourd : historique, anciennes sauvegardes, sons, journaux
HORS_SAUVEGARDE = ("home-assistant_v2.db*", "backups", "tts", "deps", "*.log*")


def racine(*commande):
    """Lance une commande avec les droits d'administrateur (le dossier de Home Assistant appartient à root)."""
    return subprocess.run(commande if os.geteuid() == 0 else ("sudo", *commande))


def dossier_ha():
    """Le dossier de Home Assistant sur le Pi (celui que le conteneur voit comme /config)."""
    if os.environ.get("HA_DOSSIER"):
        return Path(os.environ["HA_DOSSIER"])
    try:
        r = subprocess.run(["docker", "inspect", "-f", '{{range .Mounts}}{{if eq .Destination "/config"}}{{.Source}}'
                            "{{end}}{{end}}", "homeassistant"], capture_output=True, text=True, timeout=30)
        trouve = r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        trouve = ""
    dossier = Path(trouve or "/home/jarvis/ha")
    if not (dossier / "configuration.yaml").exists():
        raise Arret(f"Dossier de Home Assistant introuvable ({dossier}).")
    return dossier


def version(ha):
    return tuple(int(x) for x in ha.rest("GET", "/api/config")["version"].split(".")[:2])


def sapin(ha):
    """(état, réglages acceptés, effets) du sapin ; état None si Home Assistant ne le connaît pas."""
    e = ha.rest("GET", f"/api/states/{ENTITE}", absent=True)
    if not e:
        return None, [], []
    a = e["attributes"]
    return e["state"], a.get("supported_color_modes") or [], [x for x in a.get("effect_list") or [] if x != "none"]


def en_place(cible):
    """True si notre dossier est installé, False s'il n'y a rien ; refuse de toucher à un dossier qui n'est pas le nôtre."""
    if not cible.exists():
        return False
    try:
        if "Sapin Govee H6840" in (cible / "__init__.py").read_text():
            return True
    except OSError:
        pass
    raise Arret(f"Le dossier {cible} existe déjà et ne vient pas de ce script : je n'y touche pas.")


def a_jour(cible):
    def contenu(base):
        return {f.relative_to(base): f.read_bytes() for f in base.rglob("*") if f.is_file() and "__pycache__" not in f.parts}
    return contenu(SOURCE) == contenu(cible)


def sauvegarder(dossier):
    """Une sauvegarde par lancement, avant la première modification."""
    if getattr(sauvegarder, "faite", False):
        return
    libre = shutil.disk_usage(Path.home()).free // 2**20
    if libre < 600:
        raise Arret(f"Plus assez de place sur la carte ({libre} Mo libres) pour faire la sauvegarde : rien n'a été modifié.")
    SAUVEGARDES.mkdir(exist_ok=True)
    fichier = SAUVEGARDES / f"ha-{time.strftime('%Y%m%d-%H%M%S')}.tgz"
    print("Sauvegarde du dossier de Home Assistant…")
    r = racine("tar", "czf", str(fichier), *[f"--exclude={x}" for x in HORS_SAUVEGARDE], "-C", str(dossier.parent),
               dossier.name)
    if r.returncode > 1 or not fichier.exists():   # 1 = un fichier a changé pendant la copie, sans gravité
        raise Arret("La sauvegarde a échoué : rien n'a été modifié.")
    print(f"  ✓ {fichier} ({fichier.stat().st_size // 2**20} Mo)")
    sauvegarder.faite = True
    for ancienne in sorted(SAUVEGARDES.glob("ha-*.tgz"))[:-GARDEES]:
        racine("rm", "-f", str(ancienne))


def en_marche(ha):
    try:
        r = requests.get(ha.url + "/api/config", headers={"Authorization": "Bearer " + ha.token}, timeout=5)
        return r.status_code == 200 and r.json().get("state") == "RUNNING"
    except (requests.RequestException, ValueError):
        return False


def redemarrer(ha):
    print("Redémarrage de Home Assistant (plusieurs minutes sur ce Pi ; le tableau de bord est coupé pendant ce temps)…")
    try:
        ha.rest("POST", "/api/services/homeassistant/restart", {})
    except requests.RequestException:
        pass   # la liaison est coupée par le redémarrage lui-même
    fin = time.monotonic() + 90
    while en_marche(ha) and time.monotonic() < fin:   # on attend d'abord qu'il s'arrête
        time.sleep(2)
    fin = time.monotonic() + 1200
    while not en_marche(ha):
        if time.monotonic() > fin:
            raise Arret("Home Assistant n'a pas redémarré en 20 minutes. Sur le Pi : docker restart homeassistant")
        time.sleep(5)
    ha.ws = None   # l'ancienne liaison est morte avec le redémarrage : la prochaine commande en rouvre une
    print("  ✓ Home Assistant est reparti")


def attendre_sapin(ha, voulu):
    """Attend que le sapin réponde de nouveau avec les réglages voulus : (réussi, état, réglages, effets).
    Un sapin « indisponible » garde affichés ses anciens réglages : seul un sapin qui répond compte."""
    fin = time.monotonic() + 240
    while True:
        etat, modes, effets = sapin(ha)
        reussi = etat not in (None, "unavailable", "unknown") and voulu(modes)
        if reussi or time.monotonic() > fin:
            return reussi, etat, modes, effets
        time.sleep(5)


def retirer(ha, cible):
    if racine("rm", "-rf", str(cible)).returncode:
        raise Arret(f"Impossible de supprimer {cible}.")
    redemarrer(ha)
    return attendre_sapin(ha, lambda modes: "rgb" not in modes)


def installer(ha, dossier):
    v = version(ha)
    etat, modes, effets = sapin(ha)
    if etat is None:
        raise Arret(f"Home Assistant ne connaît pas {ENTITE}.")
    cible = dossier / "custom_components" / DOMAINE
    present = en_place(cible)
    if "rgb" in modes and (not present or a_jour(cible)):
        print(f"✓ Home Assistant règle la couleur, le blanc, la luminosité et {len(effets)} effets du sapin.")
        if present and v >= (2026, 11):
            print("  Cette version de Home Assistant connaît le sapin toute seule : le dossier ajouté ne sert plus,\n"
                  "  vous pouvez l'enlever avec :  python3 sapin_setup.py --retirer")
        return
    if v >= (2026, 11) and not present:
        raise Arret("Cette version de Home Assistant connaît déjà le H6840, et pourtant le sapin n'a pas la couleur :\n"
                    "  ce script n'y peut rien. Rien n'a été modifié.")
    if etat in ("unavailable", "unknown"):
        raise Arret("Le sapin ne répond pas à Home Assistant en ce moment (débranché ?). Rien n'a été modifié."
                    + ("\n  Pour enlever le dossier déjà ajouté :  python3 sapin_setup.py --retirer" if present else ""))
    sauvegarder(cible.parent.parent)
    print("Copie du dossier qui apprend le H6840 à Home Assistant…")
    if (present and racine("rm", "-rf", str(cible)).returncode) or racine("mkdir", "-p", str(cible.parent)).returncode \
            or racine("cp", "-r", str(SOURCE), str(cible)).returncode:
        raise Arret("La copie a échoué. Home Assistant n'a pas été redémarré.")
    redemarrer(ha)
    reussi, etat, modes, effets = attendre_sapin(ha, lambda m: "rgb" in m)
    if reussi:
        print(f"✓ Le sapin accepte maintenant dans Home Assistant : couleur, blanc réglable, luminosité et {len(effets)} effets.")
        print("  Essayez : ouvrez « Sapin jardin » dans Home Assistant, changez la couleur, la luminosité, puis un effet.")
        print("  Pour revenir en arrière :  python3 sapin_setup.py --retirer")
        return
    print(f"✗ Le sapin n'a pas reçu ses nouveaux réglages (sapin : {etat}) : je remets tout comme avant…")
    reussi, etat, _, _ = retirer(ha, cible)
    raise Arret("Installation annulée, le dossier ajouté a été retiré. "
                + (f"Le sapin répond de nouveau comme avant ({etat})." if reussi else
                   f"Le sapin ne répond pas encore ({etat}) : vérifiez qu'il est branché, puis  python3 sapin_setup.py --etat"))


def carte(ha, dossier):
    """Copie la carte animée dans Home Assistant et la déclare dans les ressources du tableau de bord."""
    cible = dossier / "www" / CARTE.name
    adresse = f"/local/{CARTE.name}"
    voulue = f"{adresse}?v={hashlib.sha1(CARTE.read_bytes()).hexdigest()[:8]}"   # nouvelle adresse = la tablette recharge
    declaree = next((r for r in ha.cmd("lovelace/resources") if r["url"].split("?")[0] == adresse), None)
    try:
        copiee = cible.read_bytes() == CARTE.read_bytes()
    except OSError:
        copiee = False
    if copiee and declaree and declaree["url"] == voulue:
        print("✓ La carte « Sapin de Noël » est installée et à jour.")
        return
    sauvegarder(dossier)
    nouveau_www = not cible.parent.is_dir()
    if racine("mkdir", "-p", str(cible.parent)).returncode or racine("cp", str(CARTE), str(cible)).returncode:
        raise Arret("La copie de la carte a échoué.")
    if nouveau_www:   # Home Assistant ne sert le dossier www que s'il existait à son démarrage
        redemarrer(ha)
    if declaree:
        ha.cmd("lovelace/resources/update", resource_id=declaree["id"], res_type="module", url=voulue)
    else:
        ha.cmd("lovelace/resources/create", res_type="module", url=voulue)
    print("✓ Carte « Sapin de Noël » " + ("mise à jour : fermez puis rouvrez l'application sur la tablette."
                                           if declaree else "installée."))
    if not declaree:
        print("  Pour l'afficher : tableau de bord > crayon > « + » de la colonne voulue > Par carte > chercher « Sapin ».")


def main():
    try:
        load_env()
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            if "--etat" in sys.argv:
                etat, modes, effets = sapin(ha)
                dossier = dossier_ha()
                declaree = any(r["url"].startswith(f"/local/{CARTE.name}") for r in ha.cmd("lovelace/resources"))
                print(f"Home Assistant {'.'.join(map(str, version(ha)))} | sapin : {etat} | réglages : "
                      f"{', '.join(modes) or 'aucun'} | {len(effets)} effets | dossier ajouté : "
                      f"{'oui' if en_place(dossier / 'custom_components' / DOMAINE) else 'non'} | carte : "
                      f"{'installée' if declaree and (dossier / 'www' / CARTE.name).exists() else 'non installée'}")
            elif "--retirer" in sys.argv:
                cible = dossier_ha() / "custom_components" / DOMAINE
                if not en_place(cible):
                    print("✓ Rien à retirer : le dossier n'est pas installé.")
                    return
                reussi, etat, modes, _ = retirer(ha, cible)
                print(f"{'✓' if reussi else '!'} Dossier retiré. Sapin : {etat}, réglages : {', '.join(modes) or 'aucun'}.")
            else:
                dossier = dossier_ha()
                installer(ha, dossier)
                carte(ha, dossier)
    except (Arret, requests.RequestException, WebSocketException, OSError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
