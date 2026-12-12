#!/usr/bin/env python3
"""Mise à jour de Home Assistant (installation « Container », avec Docker) : l'état des lieux avant d'y toucher.

    cd ~/jarvis/realtime && python3 ha_maj.py        # lecture seule : ne change rien

Affiche ce qu'il faut savoir avant une mise à jour : la version en service, la façon dont le conteneur a été créé
(ses réglages devront être redonnés tels quels au nouveau), la place libre sur la carte, la taille du dossier de
Home Assistant, les composants ajoutés à la main et leur version. Les valeurs des variables du conteneur ne sont
pas affichées (seulement leurs noms), sauf le fuseau horaire.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

CIBLE = "2026.12.2"   # première version qui corrige la faille « orjson » (alerte Home Assistant du 11/12/2026)
MARGE_MO = 500        # place à garder libre en plus de l'image et de la copie du dossier
MEROSS_MINI = (6, 0, 3)   # Meross LAN plus ancien ne fonctionne pas avec Home Assistant 2026.12


class Arret(Exception):
    """Problème attendu : un message en français, pas de trace Python."""


def lancer(*commande, racine=False, duree=120):
    """Sortie d'une commande (None si elle échoue). racine : avec les droits d'administrateur."""
    if racine and os.geteuid() != 0:
        commande = ("sudo", *commande)
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=duree)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def mo(octets):
    return f"{octets / 2**20:.0f} Mo" if octets < 2**30 else f"{octets / 2**30:.1f} Go"


def version(texte):
    """« 6.0.4 » -> (6, 0, 4) ; ce qui n'est pas un nombre est ignoré."""
    return tuple(int(x) for x in str(texte).replace("-", ".").split(".") if x.isdigit())


def conteneur():
    """Le conteneur de Home Assistant : (nom, sa fiche complète telle que Docker la donne)."""
    liste = lancer("docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}")
    if liste is None:
        raise Arret("La commande « docker » ne répond pas pour cet utilisateur : Home Assistant n'est pas installé en "
                    "conteneur sur cette machine, ou Docker est arrêté.")
    trouves = [l.split("\t") for l in liste.splitlines() if "home-assistant" in l.lower()]
    print("Conteneurs Home Assistant :")
    for nom, image, statut in trouves:
        print(f"  {nom} | {image} | {statut}")
    en_service = [t for t in trouves if t[2].lower().startswith("up")] or trouves
    if not en_service:
        raise Arret("Aucun conteneur Home Assistant trouvé. Conteneurs présents :\n" + (liste or "  (aucun)"))
    nom = en_service[0][0]
    fiche = lancer("docker", "inspect", nom)
    if fiche is None:
        raise Arret(f"Docker ne donne pas la fiche du conteneur « {nom} ».")
    return nom, json.loads(fiche)[0]


def reglages(nom, fiche):
    """Tout ce qu'il faudra redonner au nouveau conteneur."""
    config, hote = fiche.get("Config", {}), fiche.get("HostConfig", {})
    etiquettes = config.get("Labels") or {}
    compose = etiquettes.get("com.docker.compose.project.config_files")
    print(f"\nConteneur « {nom} »")
    print(f"  image          : {config.get('Image')}")
    print("  créé par       : " + (f"un fichier compose ({compose}, dossier "
                                    f"{etiquettes.get('com.docker.compose.project.working_dir')})" if compose
                                    else "une commande « docker run »"))
    print(f"  créé le        : {str(fiche.get('Created', ''))[:19]}")
    print(f"  redémarrage    : {(hote.get('RestartPolicy') or {}).get('Name') or 'aucun'}")
    print(f"  réseau         : {hote.get('NetworkMode')}")
    print(f"  privilégié     : {'oui' if hote.get('Privileged') else 'non'}")
    print(f"  arrêt (s)      : {config.get('StopTimeout') or 'par défaut'}")
    dossiers = [f"{m.get('Source')}:{m.get('Destination')}" + ("" if m.get("RW") else ":ro") for m in fiche.get("Mounts") or []]
    print("  dossiers       : " + (" , ".join(sorted(dossiers)) or "aucun"))
    appareils = [f"{d.get('PathOnHost')}:{d.get('PathInContainer')}" for d in hote.get("Devices") or []]
    print("  périphériques  : " + (" , ".join(appareils) or "aucun"))
    ports = [f"{hotes[0].get('HostPort')}->{port}" for port, hotes in (hote.get("PortBindings") or {}).items() if hotes]
    print("  ports          : " + (" , ".join(ports) or "aucun (réseau de la machine)"))
    for cle, titre in (("CapAdd", "droits ajoutés"), ("ExtraHosts", "hôtes ajoutés"), ("Dns", "DNS"), ("GroupAdd", "groupes")):
        if hote.get(cle):
            print(f"  {titre:<15}: {' , '.join(hote[cle])}")
    if hote.get("Memory") or hote.get("NanoCpus"):
        print(f"  limites        : mémoire {hote.get('Memory')} , processeur {hote.get('NanoCpus')}")
    # Seulement les variables ajoutées à la création (pas celles de l'image) ; leurs valeurs peuvent être des secrets
    image = lancer("docker", "image", "inspect", "-f", "{{json .Config.Env}}", fiche.get("Image", ""))
    try:
        de_l_image = {ligne.partition("=")[0] for ligne in json.loads(image or "[]") or []}
    except ValueError:
        de_l_image = set()
    variables = []
    for ligne in config.get("Env") or []:
        cle, _, valeur = ligne.partition("=")
        if cle == "TZ" or cle not in de_l_image:
            variables.append(f"{cle}={valeur}" if cle == "TZ" else cle)
    print("  variables      : " + (" , ".join(variables) or "aucune"))
    autres = sorted(c for c in etiquettes if not c.startswith(("org.opencontainers.", "io.hass.", "com.docker.compose.")))
    if autres:
        print("  étiquettes     : " + " , ".join(autres))
    return next((Path(m["Source"]) for m in fiche.get("Mounts") or [] if m.get("Destination") == "/config"), None)


def place(fiche, dossier):
    """Place libre, taille de l'image et du dossier ; dit si une mise à jour avec copie de sécurité tient."""
    print("\nPlace et mémoire")
    libre = shutil.disk_usage("/").free
    print(f"  carte (/)      : {mo(libre)} libres sur {mo(shutil.disk_usage('/').total)}")
    docker = (lancer("docker", "info", "-f", "{{.DockerRootDir}}") or "").strip()
    if docker and os.path.exists(docker) and os.stat(docker).st_dev != os.stat("/").st_dev:
        libre_docker = shutil.disk_usage(docker).free
        print(f"  disque de Docker ({docker}) : {mo(libre_docker)} libres")
    else:
        libre_docker = None
    images = lancer("docker", "images", "--format", "{{.Repository}}:{{.Tag}}\t{{.Size}}\t{{.ID}}") or ""
    for ligne in images.splitlines():
        print("  image          : " + " | ".join(ligne.split("\t")))
    print("  docker         : " + " ; ".join(" ".join(l.split()) for l in (lancer("docker", "system", "df") or "").splitlines()[1:]))
    image = lancer("docker", "image", "inspect", "-f", "{{.Size}}", fiche.get("Image", ""))
    taille_image = int(image) if image and image.strip().isdigit() else None
    taille_dossier = None
    if dossier:
        du = lancer("du", "-sm", str(dossier), racine=True, duree=600)
        taille_dossier = int(du.split()[0]) * 2**20 if du else None
        print(f"  dossier {dossier} : {mo(taille_dossier) if taille_dossier is not None else 'taille non lue'}")
        for nom in ("home-assistant_v2.db", "backups", "tts", "www", "custom_components", ".storage"):
            du = lancer("du", "-sm", str(dossier / nom), racine=True, duree=600)
            if du:
                print(f"    dont {nom:<22}: {du.split()[0]} Mo")
    for copies in (Path.home() / "sauvegardes-ha", (dossier.parent if dossier else Path.home()) / "ha-sauvegardes"):
        du = lancer("du", "-sm", str(copies), racine=True)
        if du:
            print(f"  copies de sécurité {copies} : {du.split()[0]} Mo")
    memoire = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in Path("/proc/meminfo").read_text().splitlines()
               if l.split(":")[0] in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}
    print(f"  mémoire        : {memoire.get('MemAvailable')} Mo disponibles sur {memoire.get('MemTotal')} Mo ; "
          f"échange {memoire.get('SwapFree')} Mo libres sur {memoire.get('SwapTotal')} Mo")
    if taille_image is None or taille_dossier is None:
        print("  → place nécessaire : non calculée (taille de l'image ou du dossier non lue)")
        return
    besoin_image, besoin_copie = taille_image + MARGE_MO * 2**20, taille_dossier
    if libre_docker is None:
        suffisant, detail = libre >= besoin_image + besoin_copie, f"{mo(besoin_image + besoin_copie)} sur la carte"
    else:
        suffisant = libre_docker >= besoin_image and libre >= besoin_copie
        detail = f"{mo(besoin_image)} sur le disque de Docker et {mo(besoin_copie)} sur la carte"
    print(f"  → place nécessaire (nouvelle image + copie du dossier + marge) : environ {detail} : "
          + ("SUFFISANT" if suffisant else "INSUFFISANT, il faudra d'abord faire de la place"))


def composants(dossier):
    """Les composants ajoutés à la main (custom_components) et leur version."""
    print("\nComposants ajoutés à Home Assistant")
    liste = lancer("ls", "-1", str(dossier / "custom_components"), racine=True)
    if not liste or not liste.strip():
        print("  aucun")
        return
    for nom in liste.split():
        texte = lancer("cat", str(dossier / "custom_components" / nom / "manifest.json"), racine=True)
        try:
            fiche = json.loads(texte or "")
        except ValueError:
            continue
        numero, note = fiche.get("version", "?"), ""
        if nom == "meross_lan" and version(numero) < MEROSS_MINI:
            note = "  ← à mettre à jour AVANT Home Assistant (version trop ancienne pour 2026.12)"
        elif nom == "govee_light_local":
            note = "  (notre ajout pour le sapin : devient inutile après la mise à jour)"
        elif nom == "hacs":
            note = "  (sera remplacé par le « Marketplace » intégré à Home Assistant)"
        print(f"  {nom} {numero}{note}")


def main():
    try:
        if sys.argv[1:]:
            raise Arret("Cette commande ne prend aucune option : elle ne fait que lire.  python3 ha_maj.py")
        print(f"État des lieux avant mise à jour de Home Assistant vers {CIBLE} (lecture seule, rien n'est modifié)\n")
        nom, fiche = conteneur()
        dossier = reglages(nom, fiche)
        if dossier:
            en_service = (lancer("cat", str(dossier / ".HA_VERSION"), racine=True) or "").strip()
            print(f"\nVersion en service : {en_service or 'non lue'}   →   version visée : {CIBLE}")
            if en_service and version(en_service) >= version(CIBLE):
                print("  ✓ Cette version contient déjà le correctif de sécurité.")
        else:
            print("\n⚠ Le conteneur n'a pas de dossier monté sur /config : installation inhabituelle.")
        place(fiche, dossier)
        if dossier:
            composants(dossier)
        print(f"\nSystème : {platform.machine()} | "
              + next((l.split("=", 1)[1].strip('"') for l in Path("/etc/os-release").read_text().splitlines()
                      if l.startswith("PRETTY_NAME=")), "?")
              + f" | Docker {(lancer('docker', 'version', '--format', '{{.Server.Version}}') or '?').strip()}"
              + f" | Python {platform.python_version()}")
        print("\n===== Copiez tout ce qui précède et envoyez-le. =====")
    except KeyboardInterrupt:
        sys.exit("\n✗ Arrêté à votre demande (Ctrl-C). Rien n'a été modifié.")
    except (Arret, OSError, ValueError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
