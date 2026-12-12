#!/usr/bin/env python3
"""Sapin Govee H6840 : ses vrais réglages dans Home Assistant, et la carte « Sapin de Noël » du tableau de bord.

    cd ~/jarvis/realtime && python3 sapin_setup.py             # installe ce qui manque (sans risque à relancer)
    cd ~/jarvis/realtime && python3 sapin_setup.py --etat      # dit seulement où on en est, ne change rien
    cd ~/jarvis/realtime && python3 sapin_setup.py --essai     # essai guidé des ambiances sur le vrai sapin
    cd ~/jarvis/realtime && python3 sapin_setup.py --retirer   # retire les ambiances et le dossier ajouté à l'intégration Govee

Avant sa version 2026.11, Home Assistant ne sait qu'allumer et éteindre ce modèle. Le script ajoute alors un
petit dossier (sapin/custom_components/govee_light_local) qui apprend le H6840 à l'intégration officielle
« Govee lights local » ; elle reste en place, avec la même entité et les mêmes automatisations. À partir de
2026.11, Home Assistant connaît le sapin de lui-même : le script n'ajoute plus ce dossier.
Avant d'y toucher, le dossier de Home Assistant est sauvegardé dans ~/sauvegardes-ha. Si le sapin ne répond
plus correctement après l'installation, le script retire le dossier de lui-même.

Il copie ensuite la carte animée (dashboard/sapin-noel-card.js) dans le dossier www de Home Assistant et la
déclare dans les ressources du tableau de bord. Il n'ajoute pas la carte au tableau de bord : cela se fait à
la main (« + », puis chercher « Sapin »), à l'endroit voulu. Pour l'enlever, supprimer la carte du tableau de bord.

Enfin, si sapin_govee.py a déjà lu les scènes du sapin (clé gratuite du service en ligne de Govee), il écrit le
fichier packages/sapin.yaml de Home Assistant (voir sapin_ambiances.py) : les ambiances de la carte lancent alors
de vraies scènes Govee, et Jarvis sait les demander à la voix.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

import requests
from websockets.exceptions import WebSocketException

import sapin_ambiances
from assist_setup import HA, Arret, load_env

ENTITE = "light.h6840"
DOMAINE = "govee_light_local"
SOURCE = Path(__file__).resolve().parent.parent / "sapin" / "custom_components" / DOMAINE
CARTE = Path(__file__).resolve().parent.parent / "dashboard" / "sapin-noel-card.js"
SAUVEGARDES = Path.home() / "sauvegardes-ha"
GARDEES = 5   # sauvegardes conservées (les plus anciennes sont supprimées)
LISTE = Path(__file__).resolve().parent / "sapin_govee.json"   # scènes du sapin lues par sapin_govee.py
PAQUET = "sapin.yaml"
SECRET = "govee_api_key"
SCRIPTS = ("script.sapin_ambiance", "script.sapin_scene")
NOTES = ("input_select.sapin_ambiance", "input_text.sapin_scene", "input_text.sapin_reel", "input_datetime.sapin_demande",
         "input_datetime.sapin_marque")
SURNOM = "Sapin"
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
            # Surtout pas « --retirer » ici : il enlèverait aussi les ambiances
            print("  Cette version de Home Assistant connaît le sapin toute seule : le dossier ajouté ne sert plus à rien\n"
                  "  (il ne gêne pas non plus ; ha_maj.py le retire pendant une mise à jour).")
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


def lire(chemin):
    """Le texte d'un fichier de Home Assistant, même réservé à root ; None s'il n'existe pas."""
    if not chemin.exists():
        return None
    try:
        return chemin.read_text()
    except PermissionError:
        r = subprocess.run(("sudo", "cat", str(chemin)), capture_output=True, text=True)
        if r.returncode:
            raise Arret(f"Impossible de lire {chemin}.")
        return r.stdout


def ecrire(chemin, texte):
    """Écrit un fichier de Home Assistant (texte None : le supprime)."""
    if texte is None:
        ok = racine("rm", "-f", str(chemin)).returncode == 0
    else:
        with tempfile.NamedTemporaryFile("w", suffix=".tmp", delete=False) as f:
            f.write(texte)
        ok = racine("mkdir", "-p", str(chemin.parent)).returncode == 0 and racine("cp", f.name, str(chemin)).returncode == 0
        os.unlink(f.name)
    if not ok:
        raise Arret(f"Impossible d'écrire {chemin}.")


def scripts_presents(ha):
    services = {d["domain"]: d["services"] for d in ha.rest("GET", "/api/services")}
    return all(s.split(".")[1] in services.get("script", {}) for s in SCRIPTS) and "sapin_govee" in services.get("rest_command", {})


def ambiances(ha, dossier):
    """Ambiances et scènes Govee : le package, la clé dans secrets.yaml, puis ce qu'il faut pour la voix."""
    cle = os.environ.get("GOVEE_API_KEY", "")
    if not LISTE.exists() or not cle:
        print("· Scènes Govee : pas encore installées. Lancez d'abord  python3 sapin_govee.py  puis de nouveau ce script.")
        return
    if not re.search(r"^\s*packages:\s*!include_dir_named\s+packages\s*$", lire(dossier / "configuration.yaml") or "", re.M):
        raise Arret("configuration.yaml n'inclut pas le dossier « packages » : les scènes Govee ne sont pas installées.")
    paquet, secrets = dossier / "packages" / PAQUET, dossier / "secrets.yaml"
    liste = json.loads(LISTE.read_text())
    if not sapin_ambiances.scenes_du_sapin(liste):
        raise Arret("La liste des scènes du sapin est vide : relancez  python3 sapin_govee.py  avant ce script.")
    voulu = sapin_ambiances.construire(liste, os.environ.get("GOVEE_API_URL", "https://openapi.api.govee.com"))
    avant_paquet, avant_secrets = lire(paquet), lire(secrets)   # None : le fichier n'existait pas
    lignes = [l for l in (avant_secrets or "").splitlines() if not l.startswith(SECRET + ":")]
    secrets_voulus = ("\n".join(lignes).rstrip("\n") + "\n").lstrip("\n") + f'{SECRET}: "{cle}"\n'
    if avant_paquet != voulu or avant_secrets != secrets_voulus or not scripts_presents(ha):
        sauvegarder(dossier)
        print("Installation des ambiances et des scènes Govee dans Home Assistant…")
        domaines = {d["domain"] for d in ha.rest("GET", "/api/services")}

        def remettre():
            """Le package d'avant (ou aucun) ; la clé reste dans secrets.yaml, où elle ne gêne rien."""
            ecrire(paquet, avant_paquet if avant_paquet != voulu else None)
            return "le package du sapin a été " + ("remis comme avant." if avant_paquet not in (None, voulu) else "retiré.")

        ecrire(secrets, secrets_voulus)   # la clé d'abord : un package sans sa clé ferait démarrer Home Assistant en mode de secours
        ecrire(paquet, voulu)
        try:
            # Home Assistant classe en simples « avertissements » les réglages qu'il refusera de charger : on les lit aussi
            controle = ha.rest("POST", "/api/config/core/check_config")
            reproches = " ".join(str(controle.get(k) or "") for k in ("errors", "warnings"))
            if controle.get("result") != "valid" or PAQUET in reproches or "sapin_" in reproches:
                raise Arret(f"Home Assistant refuse le nouveau réglage : {reproches.strip()[:300]}\n  Rien n'a été rechargé ; {remettre()}")
            if {"rest_command", "input_datetime", "input_select", "input_text", "script", "automation"} <= domaines:
                for domaine in ("rest_command", "input_select", "input_text", "input_datetime", "script", "automation"):
                    ha.rest("POST", f"/api/services/{domaine}/reload", {})
                time.sleep(3)
            else:   # un type de réglage que Home Assistant n'a encore jamais chargé : il faut le redémarrer
                redemarrer(ha)
            if not scripts_presents(ha):
                suite = remettre()
                redemarrer(ha)
                raise Arret(f"Home Assistant n'a pas chargé les scripts du sapin : {suite}")
        except Arret:
            raise
        except BaseException:   # liaison coupée, Ctrl+C... : ne pas laisser en place un réglage qui n'a pas été contrôlé
            print(f"\n✗ Installation interrompue : {remettre()} Relancez ce script quand Home Assistant répond.")
            raise
    # Voix : Jarvis utilise le script des ambiances ; le reste ne lui sert à rien et alourdirait ses consignes
    ha.cmd("homeassistant/expose_entity", assistants=["conversation"], entity_ids=[SCRIPTS[0]], should_expose=True)
    ha.cmd("homeassistant/expose_entity", assistants=["conversation"], entity_ids=[SCRIPTS[1], *NOTES], should_expose=False)
    connus = ha.cmd("config/entity_registry/get", entity_id=ENTITE).get("aliases") or []
    if SURNOM not in connus:   # « null » garde le nom d'origine (« Sapin jardin ») à côté du surnom
        ha.cmd("config/entity_registry/update", entity_id=ENTITE, aliases=[*(connus or [None]), SURNOM])
    print(f"✓ Ambiances et scènes Govee installées : {len(sapin_ambiances.scenes_du_sapin(liste))} scènes, "
          f"{len(sapin_ambiances.AMBIANCES)} ambiances.")
    print("  À la voix, avec « Hey Jarvis » de l'application Home Assistant : « allume le sapin », « active l'arc-en-ciel »,\n"
          "  « mets la balle rebondissante », « mets le sapin en blanc chaud », « baisse la luminosité du sapin à 30 % ».")


def essai(ha):
    """Essai guidé des ambiances PAR Home Assistant, comme le fait la carte : le service Govee répond « accepté »
    même quand le sapin n'applique pas la scène, seuls les yeux peuvent trancher. L'ordre est voulu : une scène
    par Internet juste après un blanc, un effet ou une couleur envoyés par le réseau de la maison."""
    if not scripts_presents(ha):
        raise Arret("Les ambiances ne sont pas installées : lancez d'abord  python3 sapin_setup.py")
    resume = []
    try:
        print("Essai des ambiances par Home Assistant. Regardez le sapin et répondez o (oui) ou n (non) à chaque étape.\n")
        for n, ambiance in enumerate(("Blanc chaud", "Neige", "Balle rebondissante", "Arc-en-ciel", "Aurore boréale",
                                      "Respiration", "Noël traditionnel"), 1):
            retour = ha.rest("POST", "/api/services/script/sapin_ambiance?return_response", {"ambiance": ambiance})
            dit = (retour.get("service_response") or {})
            dit = dit.get("fait") or dit.get("erreur") or str(dit)
            time.sleep(3)
            while True:
                vu = input(f"{n}. « {ambiance} » -> {dit}\n   Le sapin a-t-il changé ? (o/n) : ").strip().lower()[:1]
                if vu in ("o", "y", "n"):
                    break
            resume.append(f"{n}. {ambiance} -> {dit} | sapin changé : {'oui' if vu != 'n' else 'NON'}")
    except (KeyboardInterrupt, EOFError):
        resume.append("Essai interrompu")
    print("\n===== RÉSUMÉ À COPIER =====\n" + "\n".join(resume) + "\n===========================")


def main():
    try:
        load_env()
        with ExitStack() as fermeture:
            ha = HA(fermeture)
            if "--etat" in sys.argv:
                etat, modes, effets = sapin(ha)
                dossier = dossier_ha()
                declaree = any(r["url"].startswith(f"/local/{CARTE.name}") for r in ha.cmd("lovelace/resources"))
                print(f"Home Assistant {ha.rest('GET', '/api/config')['version']} | sapin : {etat} | réglages : "
                      f"{', '.join(modes) or 'aucun'} | {len(effets)} effets | dossier ajouté : "
                      f"{'oui' if en_place(dossier / 'custom_components' / DOMAINE) else 'non'} | carte : "
                      f"{'installée' if declaree and (dossier / 'www' / CARTE.name).exists() else 'non installée'} | "
                      f"ambiances et scènes Govee : {'installées' if scripts_presents(ha) else 'NON installées'}")
                for note in NOTES[:3]:
                    e = ha.rest("GET", f"/api/states/{note}", absent=True)
                    print(f"  {note} = {e['state'] if e else 'absent'}")
            elif "--essai" in sys.argv:
                essai(ha)
            elif "--retirer" in sys.argv:
                dossier = dossier_ha()
                cible, paquet = dossier / "custom_components" / DOMAINE, dossier / "packages" / PAQUET
                if not en_place(cible) and not paquet.exists():
                    print("✓ Rien à retirer : rien n'est installé.")
                    return
                if paquet.exists():   # sans le dossier ajouté, les scripts des ambiances n'auraient plus de sens
                    sauvegarder(dossier)
                    ecrire(paquet, None)
                    print("Ambiances et scènes Govee retirées.")
                if not en_place(cible):
                    redemarrer(ha)
                    return
                reussi, etat, modes, _ = retirer(ha, cible)
                print(f"{'✓' if reussi else '!'} Dossier retiré. Sapin : {etat}, réglages : {', '.join(modes) or 'aucun'}.")
            else:
                dossier = dossier_ha()
                installer(ha, dossier)
                carte(ha, dossier)
                ambiances(ha, dossier)
    except (Arret, requests.RequestException, WebSocketException, OSError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
