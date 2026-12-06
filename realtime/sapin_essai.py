#!/usr/bin/env python3
"""Sapin Govee H6840 : que sait faire le VRAI sapin quand on lui parle en direct, par le réseau de la maison ?

    cd ~/jarvis/realtime && sudo python3 sapin_essai.py           # trouve le sapin tout seul (30 s environ)
    cd ~/jarvis/realtime && python3 sapin_essai.py 192.168.1.57   # ou avec son adresse, sans sudo

À faire à la nuit tombée, en voyant le sapin. Le script lui envoie une couleur, une luminosité, un blanc chaud
puis ses 12 effets, et demande à chaque fois ce que vous voyez. À la fin il affiche un résumé à copier.

Rien n'est installé ni modifié : ni Home Assistant, ni ses fichiers, ni ses automatisations. Seul change ce
qu'affiche le sapin, comme si on le réglait depuis l'appli Govee. Une scène choisie dans l'appli Govee sera
donc remplacée : il faudra la remettre depuis l'appli après l'essai.
"""
import base64
import json
import os
import socket
import sys
import time
from contextlib import ExitStack

PORT_COMMANDES, PORT_REPONSES = 4003, 4002
# Les 12 effets que le micrologiciel du H6840 annonce (bibliothèque govee-local-api 3.3.1), les plus
# prometteurs pour un sapin d'abord. Le nombre est le code envoyé au sapin.
EFFETS = [("rainbow", 36), ("meteor", 38), ("star", 39), ("bubble", 29), ("valentines_day", 34), ("stack", 32),
          ("lottery_machine", 24), ("countdown", 33), ("ring_toss", 25), ("dodging", 28), ("poker", 37),
          ("aircraft_battle", 35)]


class Arret(Exception):
    pass


def paquet_udp(trame):
    """(adresse source, adresse destination, port source, port destination, contenu) d'un paquet IPv4/UDP."""
    if len(trame) < 28 or trame[0] >> 4 != 4 or trame[9] != 17:
        return None
    entete = (trame[0] & 15) * 4
    return (socket.inet_ntoa(trame[12:16]), socket.inet_ntoa(trame[16:20]),
            int.from_bytes(trame[entete:entete + 2], "big"), int.from_bytes(trame[entete + 2:entete + 4], "big"),
            trame[entete + 8:])


def ecoute():
    """Oreille posée sur le réseau du Pi (demande sudo) : sert à trouver le sapin et à lire ce qu'il répond.
    Home Assistant garde pour lui le port des réponses, on ne peut donc que regarder passer les paquets."""
    if not hasattr(socket, "AF_PACKET") or os.geteuid() != 0:
        return None
    s = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(3))
    s.settimeout(0.5)
    return s


def paquets(oreille, secondes):
    fin = time.monotonic() + secondes
    while time.monotonic() < fin:
        try:
            trame, origine = oreille.recvfrom(65535)
        except socket.timeout:
            continue
        p = paquet_udp(trame) if origine[1] == 0x0800 else None
        if p:
            yield p


def chercher(oreille):
    """Home Assistant demande son état au sapin toutes les 30 secondes : l'adresse visée est celle du sapin."""
    if not oreille:
        raise Arret("Pour trouver le sapin tout seul, relancez avec sudo :  sudo python3 sapin_essai.py\n"
                    "  (ou donnez son adresse :  python3 sapin_essai.py 192.168.1.xx)")
    print("Recherche du sapin sur le réseau (une minute au plus)…")
    trouves, fin = set(), None
    for _source, destination, _ps, pd, _contenu in paquets(oreille, 70):
        if pd == PORT_COMMANDES and not destination.startswith(("239.", "127.", "255.")):
            trouves.add(destination)
            fin = fin or time.monotonic() + 1.5
        if fin and time.monotonic() > fin:
            break
    if len(trouves) == 1:
        return trouves.pop()
    if trouves:
        raise Arret("Plusieurs appareils Govee trouvés : " + ", ".join(sorted(trouves))
                    + "\n  Relancez avec l'adresse du sapin :  python3 sapin_essai.py <adresse>")
    raise Arret("Sapin introuvable : Home Assistant ne lui a rien envoyé pendant une minute.\n"
                "  Est-il branché, et visible dans Home Assistant ? Sinon donnez son adresse (lisible dans l'appli\n"
                "  Govee ou sur la box) :  python3 sapin_essai.py 192.168.1.xx")


class Sapin:
    def __init__(self, adresse, oreille, prise):
        self.adresse, self.oreille, self.prise = adresse, oreille, prise

    def envoyer(self, commande, donnees):
        message = json.dumps({"msg": {"cmd": commande, "data": donnees}}, separators=(",", ":"))
        self.prise.sendto(message.encode(), (self.adresse, PORT_COMMANDES))
        time.sleep(0.4)   # le sapin perd les commandes envoyées coup sur coup

    def allumer(self):
        self.envoyer("turn", {"value": 1})

    def couleur(self, r, g, b):
        self.envoyer("colorwc", {"color": {"r": r, "g": g, "b": b}, "colorTemInKelvin": 0})

    def blanc(self, kelvin):
        self.envoyer("colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": kelvin})

    def luminosite(self, pourcent):
        self.envoyer("brightness", {"value": pourcent})

    def effet(self, code):
        octets = bytes([0x33, 0x05, 0x04, code]) + bytes(15)
        controle = 0
        for o in octets:
            controle ^= o
        self.envoyer("ptReal", {"command": [base64.b64encode(octets + bytes([controle])).decode()]})

    def annonce(self):
        """Ce que le sapin dit de lui-même (marche, luminosité, couleur) ; vide si on ne peut pas l'écouter."""
        if not self.oreille:
            return ""
        self.oreille.setblocking(False)   # on jette d'abord les réponses anciennes restées en attente
        try:
            while True:
                self.oreille.recv(65535)
        except BlockingIOError:
            pass
        self.oreille.settimeout(0.5)
        self.envoyer("devStatus", {})
        for source, _destination, _ps, pd, contenu in paquets(self.oreille, 2):
            if source == self.adresse and pd == PORT_REPONSES and b"devStatus" in contenu:
                try:
                    d = json.loads(contenu)["msg"]["data"]
                except (ValueError, KeyError, TypeError):
                    continue
                c = d.get("color", {})
                return (f"{'allumé' if d.get('onOff') else 'éteint'}, luminosité {d.get('brightness')}, couleur "
                        f"{c.get('r')},{c.get('g')},{c.get('b')}, blanc {d.get('colorTemInKelvin')} K")
        return "pas de réponse"


def oui_non(question):
    while True:
        r = input(f"  {question} (o/n) : ").strip().lower()
        if r[:1] in ("o", "y", "n"):
            return "oui" if r[0] != "n" else "non"


def main():
    resume = []

    def noter(ligne):
        resume.append(ligne)

    pile = ExitStack()
    try:
        oreille = ecoute()
        if oreille:
            pile.enter_context(oreille)
        adresse = sys.argv[1] if len(sys.argv) > 1 else chercher(oreille)
        sapin = Sapin(adresse, oreille, pile.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM)))
        print(f"Sapin : {adresse}\n")
        print("Cet essai change ce qu'affiche le sapin pendant quelques minutes, puis le laisse en blanc chaud\n"
              "(ou sur l'effet de votre choix). Une scène choisie dans l'appli Govee sera à remettre depuis l'appli.\n"
              "Rien n'est modifié dans Home Assistant.")
        input("Mettez-vous face au sapin, puis Entrée pour commencer (Ctrl+C pour annuler) : ")
        noter(f"Avant l'essai, le sapin annonce : {sapin.annonce() or 'non lu (lancé sans sudo)'}")

        def etape(titre, action, question):
            print(f"\n{titre}")
            action()
            noter(f"{titre} -> {oui_non(question)}" + (f"  [annonce : {a}]" if (a := sapin.annonce()) else ""))

        sapin.allumer()
        etape("1. Couleur rouge", lambda: sapin.couleur(255, 0, 0), "Le sapin est-il devenu tout rouge ?")
        etape("2. Couleur or", lambda: sapin.couleur(255, 170, 0), "Est-il devenu doré / orangé ?")
        etape("3. Luminosité à 15 %", lambda: sapin.luminosite(15), "A-t-il nettement baissé ?")
        sapin.luminosite(100)
        etape("4. Blanc chaud", lambda: sapin.blanc(2700), "Est-il devenu blanc chaud ?")

        print("\n5. Les 12 effets du sapin. Pour chacun, dites en quelques mots ce que vous voyez\n"
              "   (exemples : « arc-en-ciel qui tourne », « points blancs qui tombent »). Entrée seule = rien n'a changé.")
        for n, (nom, code) in enumerate(EFFETS, 1):
            sapin.effet(code)
            vu = input(f"  Effet {n}/12 « {nom} » : ").strip() or "rien n'a changé"
            noter(f"Effet {n} {nom} -> {vu}")
            if n == 1:   # deux questions qui comptent pour la suite, posées une seule fois
                sapin.luminosite(25)
                noter("  pendant l'effet, luminosité à 25 % -> " + oui_non("L'effet continue-t-il, mais moins lumineux ?"))
                sapin.luminosite(100)
                sapin.allumer()   # c'est ce que renvoie l'automatisme de nuit
                noter("  pendant l'effet, ordre « allumer » -> " + oui_non("L'effet continue-t-il comme avant ?"))

        choix = input("\nPour finir : numéro de l'effet à laisser sur le sapin (1 à 12), ou Entrée pour blanc chaud : ").strip()
        if choix.isdigit() and 1 <= int(choix) <= len(EFFETS):
            sapin.effet(EFFETS[int(choix) - 1][1])
            noter(f"Laissé sur l'effet {EFFETS[int(choix) - 1][0]}")
        else:
            sapin.blanc(2700)
            noter("Laissé en blanc chaud")
    except (KeyboardInterrupt, EOFError):
        noter("Essai interrompu")
    except (Arret, OSError) as e:
        sys.exit(f"✗ {e}")
    finally:
        pile.close()
        if resume:
            print("\n===== RÉSUMÉ À COPIER =====\n" + "\n".join(resume) + "\n===========================")


if __name__ == "__main__":
    main()
