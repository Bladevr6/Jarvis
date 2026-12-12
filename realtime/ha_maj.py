#!/usr/bin/env python3
"""Mise à jour de Home Assistant (installation « Container », avec Docker), avec copie de sécurité et retour arrière.

    cd ~/jarvis/realtime && python3 ha_maj.py            # état des lieux : lecture seule, ne change rien
    cd ~/jarvis/realtime && python3 ha_maj.py --maj      # met à jour vers la version visée
    cd ~/jarvis/realtime && python3 ha_maj.py --suivi    # réaffiche le déroulement (si le terminal s'est fermé)
    cd ~/jarvis/realtime && python3 ha_maj.py --retour   # revient à la version d'avant, telle qu'elle était

La carte du Pi est trop petite pour garder deux versions de Home Assistant côte à côte. --maj procède donc par
échange : l'ancienne version est d'abord rangée sous forme compacte dans ~/sauvegardes-ha, avec une copie complète
du dossier de Home Assistant et les réglages du conteneur ; puis elle laisse la place à la nouvelle. Si le
téléchargement échoue ou si la nouvelle version ne démarre pas, l'ancienne est remise en place toute seule.
Home Assistant est arrêté pendant l'opération (compter 30 à 45 minutes sur un Raspberry Pi 3).

Le travail se fait dans un programme détaché du terminal : si la connexion se coupe, la mise à jour continue,
et --suivi permet de la retrouver. Aucun mot de passe n'est demandé pour --maj, --suivi et --retour.
L'état des lieux masque les valeurs des variables du conteneur (seuls leurs noms s'affichent), sauf le fuseau horaire.
"""
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

CIBLE = os.environ.get("HA_MAJ_CIBLE", "2026.12.2")   # première version qui corrige la faille « orjson » (alerte du 11/12/2026)
MARGE_MO = 500             # place à garder libre une fois la nouvelle image en place
MEROSS_MINI = (6, 0, 3)    # Meross LAN plus ancien ne fonctionne pas avec Home Assistant 2026.12
NOTRE_DOSSIER = "govee_light_local"   # notre ajout pour le sapin Govee : inutile à partir de Home Assistant 2026.11
MARQUE_DOSSIER = "Sapin Govee H6840"   # première ligne de son __init__.py : on ne retire que ce dossier-là
# Premier démarrage après mise à jour (migrations, réinstallation des composants) : au-delà, retour à l'ancienne version
ATTENTE_DEMARRAGE = int(os.environ.get("HA_MAJ_ATTENTE", 45 * 60))
SAUVEGARDES = Path.home() / "sauvegardes-ha"
JOURNAL = SAUVEGARDES / "maj-journal.json"   # ce qu'il faut pour revenir en arrière
SUIVI = SAUVEGARDES / "maj-suivi.txt"        # le déroulement, ligne à ligne
FIN = "=== FIN :"
ARCHITECTURES = {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}


class Arret(Exception):
    """Problème attendu : un message en français, pas de trace Python."""


# ------------------------------------------------------------------------------------------------ outils
def lancer(*commande, racine=False, duree=120):
    """Sortie d'une commande (None si elle échoue). racine : avec les droits d'administrateur."""
    if racine and os.geteuid() != 0:
        commande = ("sudo", *commande)
    try:
        r = subprocess.run(commande, capture_output=True, text=True, timeout=duree, stdin=subprocess.DEVNULL if not racine else None)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def docker(*arguments, duree=3600):
    """Lance docker ; renvoie (réussi, sortie et erreurs mêlées)."""
    try:
        r = subprocess.run(("docker", *arguments), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                           timeout=duree, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, r.stdout.strip()


def mo(octets):
    return f"{octets / 2**20:.0f} Mo" if octets < 2**30 else f"{octets / 2**30:.1f} Go"


def version(texte):
    """« 6.0.4 » -> (6, 0, 4) ; ce qui n'est pas un nombre est ignoré."""
    return tuple(int(x) for x in str(texte).replace("-", ".").split(".") if x.isdigit())


def dire(texte=""):
    """Une ligne du déroulement : dans le fichier de suivi, et à l'écran tant qu'il y en a un."""
    try:
        with open(SUIVI, "a", encoding="utf-8") as fichier:
            fichier.write(texte + "\n")
    except OSError:
        pass
    try:
        print(texte, flush=True)
    except (OSError, ValueError):
        pass   # le terminal a disparu : le fichier de suivi fait foi


# ------------------------------------------------------------------------------------------------ le conteneur
def conteneur(muet=False):
    """Le conteneur de Home Assistant : (nom, sa fiche complète telle que Docker la donne)."""
    liste = lancer("docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}")
    if liste is None:
        raise Arret("La commande « docker » ne répond pas pour cet utilisateur : Home Assistant n'est pas installé en "
                    "conteneur sur cette machine, ou Docker est arrêté.")
    trouves = [l.split("\t") for l in liste.splitlines() if "home-assistant" in l.lower()]
    if not muet:
        print("Conteneurs Home Assistant :")
        for nom, image, statut in trouves:
            print(f"  {nom} | {image} | {statut}")
    voulu = os.environ.get("HA_MAJ_CONTENEUR")
    choix = ([t for t in trouves if t[0] == voulu] if voulu else
             [t for t in trouves if t[0] == "homeassistant"] or [t for t in trouves if t[2].lower().startswith("up")] or trouves)
    if not choix:
        raise Arret("Aucun conteneur Home Assistant trouvé. Conteneurs présents :\n" + (liste or "  (aucun)"))
    return choix[0][0], fiche_de(choix[0][0])


def fiche_de(nom):
    reussi, sortie = docker("inspect", nom)
    if not reussi:
        raise Arret(f"Docker ne donne pas la fiche de « {nom} ».")
    return json.loads(sortie)[0]


def image_de(reference):
    """Ce que l'image apporte d'elle-même (pour ne redonner au nouveau conteneur que ce qui a été ajouté)."""
    reussi, sortie = docker("image", "inspect", reference)
    if not reussi:
        raise Arret(f"Docker ne donne pas la fiche de l'image « {reference} ».")
    fiche = json.loads(sortie)[0]
    config = fiche.get("Config") or {}
    return {"id": fiche.get("Id"), "taille": fiche.get("Size") or 0, "noms": fiche.get("RepoTags") or [],
            "variables": config.get("Env") or [], "etiquettes": config.get("Labels") or {},
            "commande": config.get("Cmd"), "entree": config.get("Entrypoint"), "utilisateur": config.get("User") or "",
            "dossier": config.get("WorkingDir") or ""}


def reglages_de(fiche, image):
    """Les réglages donnés à la création du conteneur, sous une forme qui se compare et se rejoue."""
    config, hote = fiche.get("Config") or {}, fiche.get("HostConfig") or {}
    redemarrage = hote.get("RestartPolicy") or {}
    return {
        "redemarrage": (redemarrage.get("Name") or "no") + (f":{redemarrage['MaximumRetryCount']}"
                                                              if redemarrage.get("Name") == "on-failure"
                                                              and redemarrage.get("MaximumRetryCount") else ""),
        "reseau": hote.get("NetworkMode") or "default",
        "privilegie": bool(hote.get("Privileged")),
        "liaisons": sorted(hote.get("Binds") or []),
        "variables": sorted(v for v in config.get("Env") or [] if v not in image["variables"]),
        "peripheriques": sorted(f"{d.get('PathOnHost')}:{d.get('PathInContainer')}:{d.get('CgroupPermissions') or 'rwm'}"
                                for d in hote.get("Devices") or []),
        "droits_ajoutes": sorted(hote.get("CapAdd") or []),
        "droits_retires": sorted(hote.get("CapDrop") or []),
        "ports": sorted(f"{h.get('HostIp') or ''}:{h.get('HostPort')}:{port}".lstrip(":")
                        for port, hotes in (hote.get("PortBindings") or {}).items() for h in hotes or []),
        "arret": config.get("StopTimeout"),
        "hotes": sorted(hote.get("ExtraHosts") or []),
        "dns": hote.get("Dns") or [],
        "groupes": sorted(hote.get("GroupAdd") or []),
        "securite": sorted(hote.get("SecurityOpt") or []),
        "etiquettes": sorted(f"{c}={v}" for c, v in (config.get("Labels") or {}).items()
                             if image["etiquettes"].get(c) != v),
    }


def non_repris(fiche, image):
    """Réglages inhabituels que ce script ne sait pas redonner à un nouveau conteneur (mieux vaut refuser)."""
    config, hote = fiche.get("Config") or {}, fiche.get("HostConfig") or {}
    etiquettes = config.get("Labels") or {}
    trouves = []
    if etiquettes.get("com.docker.compose.project"):
        trouves.append("créé par un fichier compose")
    for cle in ("VolumesFrom", "Links", "Sysctls", "Tmpfs", "Ulimits", "DeviceCgroupRules", "DeviceRequests", "Mounts",
                "CpusetCpus", "CpusetMems", "CpuShares", "NanoCpus", "CpuQuota", "Memory", "MemorySwap",
                "MemoryReservation", "PidsLimit", "OomScoreAdj", "StorageOpt", "UsernsMode", "Cgroup", "CgroupParent",
                "ReadonlyRootfs", "PublishAllPorts", "Init", "DnsSearch", "DnsOptions"):
        if hote.get(cle):
            trouves.append(f"{cle}={hote[cle]}")
    if hote.get("PidMode") or hote.get("UTSMode") or (hote.get("IpcMode") or "private") not in ("private", "shareable"):
        trouves.append("espaces de noms partagés (pid, uts ou ipc)")
    if (hote.get("Runtime") or "runc") != "runc":
        trouves.append(f"Runtime={hote.get('Runtime')}")
    if (hote.get("LogConfig") or {}).get("Config"):
        trouves.append("réglages de journal")
    if hote.get("ShmSize") not in (None, 0, 67108864):
        trouves.append(f"ShmSize={hote.get('ShmSize')}")
    if config.get("Cmd") != image["commande"] or config.get("Entrypoint") != image["entree"]:
        trouves.append("commande de démarrage modifiée")
    if (config.get("User") or "") != image["utilisateur"] or (config.get("WorkingDir") or "") != image["dossier"]:
        trouves.append("utilisateur ou dossier de travail modifié")
    if any(m.get("Type") != "bind" for m in fiche.get("Mounts") or []):
        trouves.append("volume Docker (autre qu'un dossier de la machine)")
    return trouves


def commande_run(nom, reglages, image):
    """La commande « docker run » qui recrée le conteneur avec ces réglages et cette image."""
    c = ["run", "-d", "--name", nom, f"--restart={reglages['redemarrage']}", f"--network={reglages['reseau']}"]
    if reglages["privilegie"]:
        c.append("--privileged")
    if reglages["arret"]:
        c += ["--stop-timeout", str(reglages["arret"])]
    for option, cle in (("-v", "liaisons"), ("-e", "variables"), ("--device", "peripheriques"), ("--cap-add", "droits_ajoutes"),
                        ("--cap-drop", "droits_retires"), ("-p", "ports"), ("--add-host", "hotes"), ("--dns", "dns"),
                        ("--group-add", "groupes"), ("--security-opt", "securite"), ("--label", "etiquettes")):
        for valeur in reglages[cle]:
            c += [option, valeur]
    return c + [image]


def dossier_de(fiche):
    return next((Path(m["Source"]) for m in fiche.get("Mounts") or [] if m.get("Destination") == "/config"), None)


# ------------------------------------------------------------------------------------------------ état des lieux
def afficher_reglages(nom, fiche):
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


def place(fiche, dossier):
    """Place libre, taille de l'image et du dossier ; dit si la mise à jour par échange tient."""
    print("\nPlace et mémoire")
    libre = shutil.disk_usage("/").free
    print(f"  carte (/)      : {mo(libre)} libres sur {mo(shutil.disk_usage('/').total)}")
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
    du = lancer("du", "-sm", str(SAUVEGARDES), racine=True)
    if du:
        print(f"  copies de sécurité {SAUVEGARDES} : {du.split()[0]} Mo")
    memoire = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in Path("/proc/meminfo").read_text().splitlines()
               if l.split(":")[0] in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}
    print(f"  mémoire        : {memoire.get('MemAvailable')} Mo disponibles sur {memoire.get('MemTotal')} Mo ; "
          f"échange {memoire.get('SwapFree')} Mo libres sur {memoire.get('SwapTotal')} Mo")
    if taille_image is None or taille_dossier is None:
        print("  → place nécessaire : non calculée (taille de l'image ou du dossier non lue)")
        return
    manque = manque_de_place(libre, taille_image, taille_dossier)
    print("  → mise à jour par échange (l'ancienne version rangée sous forme compacte, puis remplacée) : "
          + (f"IMPOSSIBLE, {manque}" if manque else "la place suffit"))


def manque_de_place(libre, taille_image, taille_dossier):
    """None si la mise à jour par échange tient sur la carte, sinon ce qui manque (texte)."""
    # Avec le stockage d'images « containerd » (Docker 29), l'image rangée garde ses couches compressées : un quart
    # de sa taille affichée au plus. Avec l'ancien stockage, elle est rangée en entier.
    compacte = "containerd" in (lancer("docker", "info", "-f", "{{.DriverStatus}}") or "")
    rangee = taille_image // 4 if compacte else taille_image
    rangement = rangee + taille_dossier + 300 * 2**20     # ancienne image rangée + copie du dossier
    if libre < rangement:
        return f"il faut {mo(rangement)} libres pour ranger l'ancienne version, il y en a {mo(libre)}"
    apres = libre - rangee - taille_dossier + taille_image   # une fois l'ancienne image retirée
    nouvelle = int(taille_image * 1.15) + MARGE_MO * 2**20
    if apres < nouvelle:
        return f"la nouvelle version demande environ {mo(nouvelle)}, il n'y en aurait que {mo(apres)}"
    return None


def composants(dossier, par_docker=None):
    """Les composants ajoutés à la main (custom_components) : {nom: version}."""
    trouves = {}
    if par_docker:
        reussi, liste = docker("exec", par_docker, "sh", "-c",
                               "cd /config/custom_components 2>/dev/null && for d in */; do "
                               "printf '%s\\t' \"${d%/}\"; tr -d '\\n' < \"$d/manifest.json\" 2>/dev/null; echo; done")
        lignes = liste.splitlines() if reussi else []
    else:
        noms = (lancer("ls", "-1", str(dossier / "custom_components"), racine=True) or "").split()
        lignes = [f"{n}\t" + (lancer("cat", str(dossier / "custom_components" / n / "manifest.json"), racine=True) or "")
                  for n in noms]
    for ligne in lignes:
        nom, _, texte = ligne.partition("\t")
        try:
            trouves[nom] = str(json.loads(texte).get("version", "?"))
        except ValueError:
            continue
    return trouves


def etat_des_lieux():
    print(f"État des lieux avant mise à jour de Home Assistant vers {CIBLE} (lecture seule, rien n'est modifié)\n")
    nom, fiche = conteneur()
    afficher_reglages(nom, fiche)
    dossier = dossier_de(fiche)
    if dossier:
        en_service = (lancer("cat", str(dossier / ".HA_VERSION"), racine=True) or "").strip()
        print(f"\nVersion en service : {en_service or 'non lue'}   →   version visée : {CIBLE}")
        if en_service and version(en_service) >= version(CIBLE):
            print("  ✓ Cette version contient déjà le correctif de sécurité.")
    else:
        print("\n⚠ Le conteneur n'a pas de dossier monté sur /config : installation inhabituelle.")
    place(fiche, dossier)
    if dossier:
        print("\nComposants ajoutés à Home Assistant")
        for composant, numero in composants(dossier).items():
            note = ""
            if composant == "meross_lan" and version(numero) < MEROSS_MINI:
                note = "  ← à mettre à jour AVANT Home Assistant (version trop ancienne pour 2026.12)"
            elif composant == NOTRE_DOSSIER:
                note = "  (notre ajout pour le sapin : devient inutile après la mise à jour)"
            elif composant == "hacs":
                note = "  (sera remplacé par le « Marketplace » intégré à Home Assistant)"
            print(f"  {composant} {numero}{note}")
    print(f"\nSystème : {platform.machine()} | "
          + next((l.split("=", 1)[1].strip('"') for l in Path("/etc/os-release").read_text().splitlines()
                  if l.startswith("PRETTY_NAME=")), "?")
          + f" | Docker {(lancer('docker', 'version', '--format', '{{.Server.Version}}') or '?').strip()}"
          + f" | Python {platform.python_version()}")
    print("\n===== Copiez tout ce qui précède et envoyez-le. =====")


# ------------------------------------------------------------------------------------------------ Home Assistant vu de dehors
def acces():
    """Adresse et jeton de Home Assistant (config.env), pour vérifier qu'il répond."""
    from assist_setup import load_env   # lit config.env ; même règle que les autres scripts
    load_env()
    return os.environ.get("HA_URL", "http://127.0.0.1:8123").rstrip("/"), os.environ.get("HA_TOKEN", "")


def demander(chemin):
    """Réponse de Home Assistant à une lecture (None s'il ne répond pas ou refuse)."""
    import requests
    url, jeton = acces()
    try:
        r = requests.get(url + chemin, headers={"Authorization": "Bearer " + jeton}, timeout=30)
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def portrait():
    """Ce qu'on comparera après la mise à jour : version, intégrations chargées, appareils qui répondent."""
    config = demander("/api/config")
    if not config:
        return None
    entrees = demander("/api/config/config_entries/entry") or []
    etats = demander("/api/states") or []
    return {"version": config.get("version"), "etat": config.get("state"),
            "secours": bool(config.get("recovery_mode") or config.get("safe_mode")),
            "integrations": {e["entry_id"]: [e.get("domain"), e.get("title"), e.get("state")] for e in entrees
                             if not e.get("disabled_by")},
            "entites": {e["entity_id"]: e["state"] for e in etats}}


def attendre(voulue, duree, nom):
    """Attend que Home Assistant réponde avec la version voulue. Renvoie (réussi, raison de l'échec)."""
    debut, dernier = time.time(), 0
    while time.time() - debut < duree:
        reussi, sortie = docker("inspect", "-f", "{{.State.Status}} {{.RestartCount}}", nom)
        etat, _, relances = sortie.partition(" ")
        if not reussi or etat in ("exited", "dead") or (relances.isdigit() and int(relances) >= 3):
            return False, f"le conteneur ne tient pas en marche ({sortie})"
        config = demander("/api/config")
        if config and config.get("state") == "RUNNING":
            if config.get("recovery_mode") or config.get("safe_mode"):
                return False, "Home Assistant a démarré en mode de secours (sa configuration est refusée)"
            if version(config.get("version")) == version(voulue):
                return True, ""
            return False, f"Home Assistant répond en version {config.get('version')} au lieu de {voulue}"
        if time.time() - dernier >= 120:
            dernier = time.time()
            dire(f"  … Home Assistant démarre ({int((time.time() - debut) // 60)} min)")
        time.sleep(10)
    return False, f"Home Assistant n'a pas répondu en {duree // 60} minutes"


# ------------------------------------------------------------------------------------------------ fichiers, sans mot de passe
def dans_image(image, montages, *commande):
    """Lance une commande dans un conteneur jetable de cette image : c'est ce qui permet de lire et d'écrire le
    dossier de Home Assistant (qui appartient à l'administrateur) sans demander de mot de passe."""
    arguments = ["run", "--rm", "--network=none", "--entrypoint", commande[0]]
    for source, cible in montages:
        arguments += ["-v", f"{source}:{cible}"]
    return docker(*arguments, image, *commande[1:])


def lire_journal():
    try:
        return json.loads(JOURNAL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ecrire_journal(journal):
    provisoire = JOURNAL.with_suffix(".tmp")
    provisoire.write_text(json.dumps(journal, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(provisoire, JOURNAL)


def en_cours(journal):
    """Vrai si une mise à jour ou un retour est en train de tourner."""
    pid = (journal or {}).get("pid")
    try:
        return bool(pid) and "ha_maj.py" in Path(f"/proc/{pid}/cmdline").read_text()
    except OSError:
        return False


# ------------------------------------------------------------------------------------------------ mise à jour
def preparer():
    """Toutes les vérifications avant de toucher à quoi que ce soit ; renvoie le journal de l'opération."""
    if en_cours(lire_journal()):
        raise Arret("Une opération est déjà en cours. Pour la suivre :  python3 ha_maj.py --suivi")
    nom, fiche = conteneur(muet=True)
    if not (fiche.get("State") or {}).get("Running"):
        raise Arret(f"Le conteneur « {nom} » est arrêté : je ne mets pas à jour une installation qui ne tourne pas.\n"
                    "S'il s'agit d'une mise à jour interrompue :  python3 ha_maj.py --retour")
    reference = (fiche.get("Config") or {}).get("Image") or ""
    image = image_de(fiche.get("Image") or reference)
    genants = non_repris(fiche, image)
    if genants:
        raise Arret("Ce conteneur a des réglages que je ne sais pas redonner à l'identique : " + " ; ".join(genants)
                    + ".\nRien n'a été modifié. Copiez ce message et envoyez-le.")
    dossier = dossier_de(fiche)
    if not dossier:
        raise Arret("Le conteneur n'a pas de dossier monté sur /config : installation inhabituelle, je n'y touche pas.")
    reussi, ancienne = docker("exec", nom, "cat", "/config/.HA_VERSION")
    if not reussi or not version(ancienne):
        raise Arret("Impossible de lire la version en service.")
    if version(ancienne) >= version(CIBLE):
        raise Arret(f"Home Assistant est déjà en version {ancienne} : rien à faire.")
    avant = portrait()
    if not avant or avant["etat"] != "RUNNING" or avant["secours"]:
        raise Arret("Home Assistant ne répond pas normalement en ce moment (ou le jeton HA_TOKEN du config.env est refusé) : "
                    "je ne lance pas une mise à jour que je ne pourrais pas vérifier. Rien n'a été modifié.")
    ajoutes = composants(dossier, par_docker=nom)
    if "meross_lan" in ajoutes and version(ajoutes["meross_lan"]) < MEROSS_MINI:
        raise Arret(f"Meross LAN {ajoutes['meross_lan']} ne fonctionne pas avec Home Assistant {CIBLE} : mettez-le d'abord à "
                    "jour (HACS > Meross LAN > Mettre à jour, puis redémarrer Home Assistant). Rien n'a été modifié.")
    reussi, du = docker("exec", nom, "du", "-sm", "/config")
    taille_dossier = int(du.split()[0]) * 2**20 if reussi and du.split()[0].isdigit() else 0
    SAUVEGARDES.mkdir(exist_ok=True)
    manque = manque_de_place(shutil.disk_usage(SAUVEGARDES).free, image["taille"], taille_dossier)
    if manque:
        raise Arret(f"Pas assez de place sur la carte : {manque}. Rien n'a été modifié.")
    depot = os.environ.get("HA_MAJ_DEPOT") or reference.rsplit(":", 1)[0]
    nouvelle = f"{depot}:{CIBLE}"
    for _ in range(3):   # un raté passager du serveur d'images ne doit pas faire renoncer
        reussi, sortie = docker("manifest", "inspect", nouvelle, duree=120)
        if reussi:
            break
        time.sleep(5)
    architecture = ARCHITECTURES.get(platform.machine(), platform.machine())
    if not reussi or f'"{architecture}"' not in sortie:
        raise Arret(f"La version {CIBLE} n'est pas joignable sur Internet pour cette machine ({nouvelle}, {architecture}).\n"
                    "Vérifiez la connexion du Pi et réessayez. Rien n'a été modifié."
                    + ("" if reussi else f"\nRéponse de Docker : {sortie[-200:]}"))
    reglages = reglages_de(fiche, image)
    return {"conteneur": nom, "ancienne": ancienne.strip(), "cible": CIBLE, "image_ancienne": reference,
            "image_nouvelle": nouvelle, "image": image, "reglages": reglages, "dossier": str(dossier),
            "a_notre_dossier": NOTRE_DOSSIER in ajoutes and docker(
                "exec", nom, "grep", "-q", MARQUE_DOSSIER, f"/config/custom_components/{NOTRE_DOSSIER}/__init__.py")[0],
            "composants": ajoutes, "avant": avant, "etapes": [],
            "fichier_image": str(SAUVEGARDES / f"maj-image-{ancienne.strip()}.tar"),
            "fichier_dossier": str(SAUVEGARDES / f"maj-dossier-{ancienne.strip()}.tar"), "debut": time.time()}


def etape(journal, nom):
    journal["etapes"].append(nom)
    ecrire_journal(journal)


def retirer_image(reference):
    """Retire une image sous tous ses noms ; vrai si elle n'existe plus."""
    reussi, sortie = docker("image", "inspect", "-f", "{{.Id}}|{{json .RepoTags}}", reference)
    if not reussi:
        return True
    identifiant, _, noms = sortie.partition("|")
    for nom in json.loads(noms or "[]") or [reference]:
        docker("rmi", nom)
    docker("image", "prune", "-f")
    return not docker("image", "inspect", identifiant)[0]


def remettre(journal, dossier_aussi):
    """Remet l'ancienne version en service à partir de ce qui a été rangé. dossier_aussi : remet aussi le dossier
    de Home Assistant tel qu'il était (la version actuelle du dossier est gardée à côté, rien n'est effacé)."""
    nom, ancienne, dossier = journal["conteneur"], journal["ancienne"], Path(journal["dossier"])
    dire(f"Remise en place de Home Assistant {ancienne}…")
    docker("stop", "-t", "120", nom)
    docker("rm", "-f", nom)
    if not docker("image", "inspect", journal["image"]["id"])[0]:
        retirer_image(journal["image_nouvelle"])     # fait la place pour l'ancienne
        for _ in range(12):                          # les restes d'un téléchargement interrompu se libèrent en quelques secondes
            if shutil.disk_usage(SAUVEGARDES).free > journal["image"]["taille"] + 200 * 2**20:
                break
            docker("image", "prune", "-f")
            time.sleep(10)
        dire("  rechargement de l'ancienne version (quelques minutes)…")
        reussi, sortie = docker("load", "-i", journal["fichier_image"])
        if not reussi:
            raise Arret(f"L'ancienne version n'a pas pu être rechargée : {sortie[-300:]}")
    image = journal["image_ancienne"]
    montages = [(str(dossier.parent), "/parent"), (str(SAUVEGARDES), "/sauv:ro")]
    if dossier_aussi:
        cote = f"{dossier.name}-apres-maj-{time.strftime('%Y%m%d-%H%M%S')}"
        reussi, sortie = dans_image(image, montages, "sh", "-c",
                                    f"set -e; mv '/parent/{dossier.name}' '/parent/{cote}'; mkdir '/parent/{dossier.name}'; "
                                    f"tar -C '/parent/{dossier.name}' -xpf '/sauv/{Path(journal['fichier_dossier']).name}'")
        if not reussi:
            raise Arret(f"Le dossier de Home Assistant n'a pas pu être remis : {sortie[-300:]}")
        dire(f"  dossier d'avant remis ; celui de la nouvelle version est gardé dans {dossier.parent / cote}")
    elif journal["a_notre_dossier"] and "dossier_retire" in journal["etapes"]:
        dans_image(image, montages, "tar", "-C", f"/parent/{dossier.name}", "-xpf",
                   f"/sauv/{Path(journal['fichier_dossier']).name}", f"./custom_components/{NOTRE_DOSSIER}")
    reussi, sortie = docker(*commande_run(nom, journal["reglages"], image))
    if not reussi:
        raise Arret(f"L'ancien conteneur n'a pas pu être recréé : {sortie[-300:]}")
    reussi, raison = attendre(ancienne, 30 * 60, nom)
    if not reussi:
        raise Arret(f"L'ancienne version a été remise mais ne répond pas encore : {raison}.")
    dire(f"✓ Home Assistant {ancienne} est de nouveau en service, comme avant.")


def etat_reel(journal):
    """Ce qui existe vraiment : (le conteneur existe, il tourne, c'est celui de l'ancienne version)."""
    reussi, sortie = docker("inspect", "-f", "{{.State.Running}}|{{.Image}}", journal["conteneur"])
    if not reussi or "|" not in sortie:
        return False, False, False
    tourne, _, identifiant = sortie.partition("|")
    return True, tourne.strip() == "true", identifiant.strip() == journal["image"]["id"]


def arret_incertain(journal):
    """Vrai si l'arrêt de l'ancienne version avait été demandé sans qu'on sache s'il a abouti."""
    return "arret_demande" in journal["etapes"] and "arrete" not in journal["etapes"]


def revenir_selon_etapes(journal):
    """Revient à l'ancienne version en ne défaisant que ce qui a été fait. Ce qui existe vraiment fait foi (une
    coupure a pu tomber entre une action et sa note) ; les étapes notées disent si le dossier a servi à la nouvelle."""
    nom, ancienne, dossier, faites = journal["conteneur"], journal["ancienne"], Path(journal["dossier"]), journal["etapes"]
    existe, tourne, ancien = etat_reel(journal)
    if existe and ancien:
        # L'ancien conteneur est encore là, son dossier n'a pas servi à la nouvelle version : il suffit qu'il tourne
        if tourne and arret_incertain(journal):
            for _ in range(28):   # un arrêt demandé juste avant la coupure peut encore être en train de se faire
                if not etat_reel(journal)[1]:
                    break
                time.sleep(5)
            tourne = etat_reel(journal)[1]
        if not tourne:
            if journal["a_notre_dossier"] and "dossier_retire" in faites:
                dans_image(journal["image_ancienne"], [(str(dossier), "/config"), (str(SAUVEGARDES), "/sauv:ro")], "tar",
                           "-C", "/config", "-xpf", f"/sauv/{Path(journal['fichier_dossier']).name}",
                           f"./custom_components/{NOTRE_DOSSIER}")
            docker("start", nom)
        reussi, raison = attendre(ancienne, 30 * 60, nom)
        if not reussi:
            raise Arret(f"l'ancienne version ne répond pas : {raison}")
        dire(f"✓ Home Assistant {ancienne} est en service" + (", il n'avait pas été arrêté." if tourne else ", relancé tel quel."))
    else:
        # Le dossier n'est remis d'après la copie que si la nouvelle version a pu l'ouvrir
        remettre(journal, dossier_aussi="nouvelle_lancee" in faites)


def comparer(avant, apres):
    """Ce qui allait avant et ne va plus après : intégrations non chargées, appareils qui ne répondent plus."""
    lignes = []
    for cle, (domaine, titre, etat) in apres["integrations"].items():
        if etat != "loaded" and (avant["integrations"].get(cle) or [None, None, "absent"])[2] == "loaded":
            lignes.append(f"  intégration à regarder : {domaine} ({etat})")
    disparus = [e for e in avant["integrations"] if e not in apres["integrations"]
                and avant["integrations"][e][0] != "hacs"]
    lignes += [f"  intégration disparue : {avant['integrations'][e][0]}" for e in disparus]
    muets = sorted(e for e, etat in avant["entites"].items() if etat not in ("unavailable", "unknown")
                   and apres["entites"].get(e, "absent") in ("unavailable", "absent")
                   and e != "update.hacs_update")   # HACS est remplacé par le « Marketplace » intégré
    if muets:
        lignes.append(f"  {len(muets)} appareil(s) ou valeur(s) ne répondent plus : " + ", ".join(muets[:25])
                      + (" …" if len(muets) > 25 else ""))
    return lignes


def mettre_a_jour(journal):
    """Le travail lui-même, détaché du terminal. Toute panne ramène à l'ancienne version."""
    nom, ancienne, dossier = journal["conteneur"], journal["ancienne"], Path(journal["dossier"])
    vieille, nouvelle = journal["image_ancienne"], journal["image_nouvelle"]
    sauv = [(str(SAUVEGARDES), "/sauv")]
    dire(f"Mise à jour de Home Assistant {ancienne} → {journal['cible']} (début {time.strftime('%H:%M')})")
    try:
        dire("1/6  Rangement de l'ancienne version sous forme compacte…")
        reussi, sortie = docker("save", vieille, "-o", journal["fichier_image"])
        if not reussi or os.path.getsize(journal["fichier_image"]) < 50 * 2**20:
            raise Arret(f"l'ancienne version n'a pas pu être rangée ({sortie[-200:]})")
        etape(journal, "image_rangee")
        dire(f"     ✓ {journal['fichier_image']} ({mo(os.path.getsize(journal['fichier_image']))})")

        dire("2/6  Arrêt de Home Assistant et copie complète de son dossier…")
        etape(journal, "arret_demande")
        docker("stop", "-t", "120", nom)
        etape(journal, "arrete")
        copie = Path(journal["fichier_dossier"]).name
        reussi, sortie = dans_image(vieille, [(str(dossier), "/config:ro")] + sauv, "sh", "-c",
                                    f"set -e; tar -C /config -cf '/sauv/{copie}' .; tar -tf '/sauv/{copie}' | wc -l")
        if not reussi or not sortie.split()[-1].isdigit() or int(sortie.split()[-1]) < 20:
            raise Arret(f"la copie du dossier a échoué ({sortie[-200:]})")
        etape(journal, "dossier_copie")
        dire(f"     ✓ {journal['fichier_dossier']} ({mo(os.path.getsize(journal['fichier_dossier']))}, "
             f"{sortie.split()[-1]} fichiers)")
        if journal["a_notre_dossier"]:
            # Notre ajout pour le sapin remplace l'intégration Govee de Home Assistant : la nouvelle version connaît le sapin
            etape(journal, "dossier_retire")
            dans_image(vieille, [(str(dossier), "/config")], "rm", "-rf", f"/config/custom_components/{NOTRE_DOSSIER}")

        dire("3/6  L'ancienne version laisse la place…")
        docker("rm", nom)
        etape(journal, "conteneur_retire")
        if not retirer_image(vieille):
            raise Arret("l'ancienne image n'a pas pu être retirée")
        etape(journal, "ancienne_retiree")

        dire(f"4/6  Téléchargement de Home Assistant {journal['cible']} (le plus long : 10 à 25 minutes)…")
        for essai in range(1, 6):
            reussi, sortie = docker("pull", "-q", nouvelle, duree=3 * 3600)
            if reussi:
                break
            dire(f"     téléchargement interrompu (essai {essai}/5) : {sortie[-160:]}")
            if essai < 5:
                time.sleep(int(os.environ.get("HA_MAJ_PAUSE", 30)) * essai)
        else:
            raise Arret("le téléchargement a échoué cinq fois")
        etape(journal, "nouvelle_telechargee")

        dire("5/6  Démarrage de la nouvelle version (migrations, réinstallation des composants : 5 à 20 minutes)…")
        etape(journal, "nouvelle_lancee")   # à partir d'ici, le dossier a pu être ouvert par la nouvelle version
        reussi, sortie = docker(*commande_run(nom, journal["reglages"], nouvelle))
        if not reussi:
            raise Arret(f"le nouveau conteneur n'a pas pu être créé ({sortie[-200:]})")
        if reglages_de(fiche_de(nom), image_de(nouvelle)) != journal["reglages"]:
            raise Arret("le nouveau conteneur n'a pas repris tous les réglages de l'ancien")
        reussi, raison = attendre(journal["cible"], ATTENTE_DEMARRAGE, nom)
        if not reussi:
            raise Arret(raison)
    except Exception as panne:   # quelle que soit la panne : on revient à l'ancienne version
        dire(f"✗ Mise à jour abandonnée : {panne}")
        try:
            revenir_selon_etapes(journal)
            etape(journal, "revenu")
            dire(f"{FIN} la mise à jour n'a pas été faite, Home Assistant {ancienne} tourne comme avant. "
                 "Copiez ces lignes et envoyez-les. ===")
        except Exception as seconde:
            dire(f"✗ Le retour automatique a échoué lui aussi : {seconde}")
            dire(f"{FIN} ÉCHEC. Home Assistant est arrêté. Relancez :  python3 ha_maj.py --retour   "
                 "puis copiez ces lignes et envoyez-les. ===")
        return

    etape(journal, "reussie")
    dire(f"6/6  Vérifications…")
    time.sleep(60)   # laisse aux intégrations le temps de joindre leurs appareils
    dire(f"✓ Home Assistant est passé de {ancienne} à {journal['cible']} en {int((time.time() - journal['debut']) // 60)} minutes.")
    try:
        apres = portrait()
        ecarts = comparer(journal["avant"], apres)
        dire(f"  {len(apres['entites'])} appareils et valeurs (avant : {len(journal['avant']['entites'])}).")
        for ligne in ecarts or ["  Toutes les intégrations qui marchaient avant sont chargées, tous les appareils répondent."]:
            dire(ligne)
    except Exception as panne:
        dire(f"  (comparaison avant/après non faite : {panne})")
    dire(f"  L'ancienne version reste rangée dans {SAUVEGARDES} : en cas de souci,  python3 ha_maj.py --retour")
    dire(f"{FIN} mise à jour réussie. Copiez ces lignes et envoyez-les. ===")


def revenir(journal):
    """Retour manuel à la version d'avant, détaché du terminal."""
    dire(f"Retour à Home Assistant {journal['ancienne']} (début {time.strftime('%H:%M')})")
    try:
        revenir_selon_etapes(journal)
        etape(journal, "revenu")
        dire(f"{FIN} retour terminé, Home Assistant {journal['ancienne']} tourne comme avant la mise à jour. ===")
    except Exception as panne:
        dire(f"✗ {panne}")
        dire(f"{FIN} ÉCHEC du retour. Copiez ces lignes et envoyez-les. ===")


def detacher(travail, journal):
    """Lance le travail dans un programme séparé du terminal, puis affiche son déroulement."""
    SUIVI.write_text("", encoding="utf-8")
    sys.stdout.flush()
    pid = os.fork()
    if pid == 0:
        os.setsid()
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        nul = os.open(os.devnull, os.O_RDWR)
        for canal in (0, 1, 2):
            os.dup2(nul, canal)
        journal["pid"] = os.getpid()
        ecrire_journal(journal)
        try:
            travail(journal)
        finally:
            os._exit(0)
    suivre(pid, enfant=True)


def fini(pid, enfant):
    if not pid:
        return True
    if enfant:
        try:
            return os.waitpid(pid, os.WNOHANG)[0] != 0
        except ChildProcessError:
            return True
    return not en_cours({"pid": pid})


def suivre(pid=None, enfant=False):
    """Affiche le déroulement au fur et à mesure, jusqu'à la fin de l'opération."""
    pid = pid or (lire_journal() or {}).get("pid")
    if not SUIVI.exists():
        raise Arret("Aucune mise à jour n'a été lancée.")
    vu = 0
    try:
        while True:
            texte = SUIVI.read_text(encoding="utf-8")
            if len(texte) > vu:
                print(texte[vu:], end="", flush=True)
                vu = len(texte)
            if FIN in texte:
                return
            if fini(pid, enfant):
                reste = SUIVI.read_text(encoding="utf-8")[vu:]
                print(reste, end="", flush=True)
                if FIN not in texte + reste:
                    print("⚠ L'opération s'est arrêtée sans conclure. Pour revenir à la version d'avant :  python3 ha_maj.py --retour")
                return
            time.sleep(2)
    except KeyboardInterrupt:
        print("\n(L'opération continue sans cet écran. Pour la retrouver :  python3 ha_maj.py --suivi)")


def confirmer(question):
    try:
        if input(question + " (o/n) : ").strip().lower()[:1] != "o":
            raise Arret("Rien n'a été modifié.")
    except EOFError:
        raise Arret("Rien n'a été modifié.")


def main():
    try:
        options = sys.argv[1:]
        if not options:
            etat_des_lieux()
        elif options == ["--maj"]:
            journal = preparer()
            print(f"Home Assistant {journal['ancienne']} → {journal['cible']}\n"
                  f"  • l'ancienne version et tout le dossier {journal['dossier']} sont d'abord rangés dans {SAUVEGARDES} ;\n"
                  "  • Home Assistant sera ARRÊTÉ pendant l'opération : 30 à 45 minutes (lumières, volets et chauffage ne\n"
                  "    seront plus pilotés par lui pendant ce temps) ;\n"
                  "  • si quelque chose échoue, l'ancienne version est remise toute seule ;\n"
                  "  • le Pi doit rester allumé et relié à Internet ; ce terminal peut se fermer sans dommage.")
            confirmer("Lancer la mise à jour maintenant ?")
            detacher(mettre_a_jour, journal)
        elif options == ["--suivi"]:
            suivre()
        elif options == ["--retour"]:
            journal = lire_journal()
            if en_cours(journal):
                raise Arret("Une opération est déjà en cours. Pour la suivre :  python3 ha_maj.py --suivi")
            if not journal:
                raise Arret(f"Rien à remettre : aucune mise à jour rangée dans {SAUVEGARDES}.")
            existe, tourne, ancien = etat_reel(journal)
            if existe and ancien and tourne and not arret_incertain(journal) and (demander("/api/config") or {}).get("state") == "RUNNING":
                raise Arret(f"Home Assistant {journal['ancienne']} est déjà en service : rien à remettre.")
            if not (existe and ancien) and not (os.path.exists(journal["fichier_image"])
                                                and ("nouvelle_lancee" not in journal["etapes"]
                                                     or os.path.exists(journal["fichier_dossier"]))):
                raise Arret(f"Les copies de sécurité ne sont plus dans {SAUVEGARDES} : retour impossible par cette commande.")
            print(f"Retour à Home Assistant {journal['ancienne']}, tel qu'il était juste avant la mise à jour.\n"
                  "  Ce qui a été enregistré depuis (historique, réglages changés) sera mis de côté, pas effacé.\n"
                  "  Home Assistant sera arrêté 10 à 20 minutes.")
            confirmer("Revenir à l'ancienne version maintenant ?")
            detacher(revenir, journal)
        else:
            raise Arret("Options : aucune (état des lieux), --maj, --suivi ou --retour.")
    except KeyboardInterrupt:
        sys.exit("\n✗ Arrêté à votre demande (Ctrl-C).")
    except (Arret, OSError, ValueError) as e:
        sys.exit(f"✗ {e}")


if __name__ == "__main__":
    main()
