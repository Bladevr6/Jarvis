#!/usr/bin/env python3
"""Jarvis sur la tablette : serveur web léger (page + jetons OpenAI + exécution des outils).

La page (web/) parle directement à OpenAI Realtime en WebRTC depuis le navigateur de la tablette.
Ce serveur ne fait que : servir la page, fabriquer une clé temporaire OpenAI avec les consignes
et les outils de Jarvis, et exécuter les outils Home Assistant demandés par le modèle.

Il écoute en local (127.0.0.1) ; on l'expose en HTTPS sur le réseau privé Tailscale :
    sudo tailscale serve --bg 8810
Installation et vérifications pas à pas : voir « Jarvis sur la tablette » dans le README.
"""
import json
import logging
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import requests

import ha_tools
from jarvis import FIN_CONVERSATION, INSTRUCTIONS, JOURS, env, load_env

log = logging.getLogger("web")
WEB_DIR = Path(__file__).with_name("web")
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/icon-maskable-512.png": ("icon-maskable-512.png", "image/png"),
    "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "media-src 'self' blob:; connect-src 'self' https://api.openai.com; base-uri 'none'; form-action 'none'")
WEB_EXTRA = """
Tu es sur la tablette de la maison : l'utilisateur vient d'appuyer sur le bouton pour te parler et se trouve devant toi.
Ne salue pas le premier, attends sa demande. Quand il a fini (« merci », « c'est tout », « bonne nuit »), réponds en quelques mots puis appelle fin_conversation."""
OPENAI_HINTS = {
    401: "Clé OpenAI refusée : vérifiez OPENAI_API_KEY dans config.env",
    403: "Accès OpenAI refusé pour ce compte ou ce modèle",
    404: "Modèle OpenAI introuvable : vérifiez REALTIME_MODEL dans config.env",
    429: "Crédit OpenAI épuisé ou limite atteinte : vérifiez le compte OpenAI (Billing)",
}


def noise_reduction():
    """near_field ou far_field ; toute autre valeur ferait refuser la configuration par OpenAI."""
    value = env("WEB_NOISE", "near_field").strip().lower().replace("-", "_")
    if value not in ("near_field", "far_field"):
        log.warning("WEB_NOISE=%r inconnu, near_field utilisé", value)
        value = "near_field"
    return value


def session_update(inventaire):
    now = datetime.now()
    date = f"{JOURS[now.weekday()]} {now:%d/%m/%Y}, il est {now:%H:%M}"
    return {
        "type": "session.update",
        "session": {
            "type": "realtime",
            "instructions": INSTRUCTIONS.format(date=date, inventaire=inventaire) + WEB_EXTRA,
            "output_modalities": ["audio"],
            "audio": {"input": {
                "noise_reduction": {"type": noise_reduction()},
                "transcription": {"model": env("TRANSCRIBE_MODEL") or "gpt-4o-transcribe", "language": "fr"},
                "turn_detection": {"type": "server_vad", "threshold": 0.5, "prefix_padding_ms": 300,
                                   "silence_duration_ms": int(env("VAD_SILENCE_MS", "600")),
                                   "create_response": True, "interrupt_response": True},
            }},
            "tools": ha_tools.all_tools() + [FIN_CONVERSATION],
            "tool_choice": "auto",
        },
    }


def mint_session():
    """Crée une clé temporaire OpenAI (valable 10 minutes) pour que le navigateur se connecte seul.
    La vraie clé OPENAI_API_KEY ne quitte jamais le Pi."""
    model = env("REALTIME_MODEL", "gpt-realtime")
    try:
        inventaire = ha_tools.inventaire()
    except Exception as e:
        log.warning("Inventaire HA indisponible : %s", e)
        inventaire = "(indisponible, utilise lister_appareils)"
    try:
        r = _post_client_secret(model)
    except requests.RequestException as e:
        raise RuntimeError(f"Le Pi n'arrive pas à joindre OpenAI (connexion Internet ?) : {e}") from e
    if r.status_code >= 300:
        raise RuntimeError(f"{OPENAI_HINTS.get(r.status_code, 'OpenAI a refusé la connexion')} "
                           f"(OpenAI {r.status_code} : {r.text[:300]})")
    data = r.json()
    key = data.get("value") or (data.get("client_secret") or {}).get("value")
    if not key:
        raise RuntimeError("Réponse OpenAI sans clé : " + json.dumps(data)[:300])
    return {"key": key, "model": model, "update": session_update(inventaire)}


def _post_client_secret(model):
    return requests.post(
        "https://api.openai.com/v1/realtime/client_secrets",
        headers={"Authorization": "Bearer " + env("OPENAI_API_KEY", ""), "Content-Type": "application/json",
                 "OpenAI-Safety-Identifier": "jarvis-maison"},
        json={"session": {"type": "realtime", "model": model,
                          "audio": {"output": {"voice": env("VOICE", "cedar")}}}},
        timeout=15)


class Handler(BaseHTTPRequestHandler):
    server_version = "JarvisWeb"

    def log_message(self, fmt, *args):
        log.debug(fmt, *args)

    def _send(self, code, body, ctype):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Permissions-Policy", "microphone=(self)")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:   # la tablette a annulé (nouvel appui, micro refusé) : rien à signaler
            log.debug("Client parti avant la réponse à %s", self.path)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8", "replace"), "application/json")

    def _allowed(self):
        users = [u.strip().lower() for u in env("WEB_ALLOWED_USERS", "").split(",") if u.strip()]
        return not users or self.headers.get("Tailscale-User-Login", "").lower() in users

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/health":
            return self._json(200, {"ok": True})
        if not self._allowed():
            return self._json(403, {"error": "Accès refusé"})
        if path in FILES:
            name, ctype = FILES[path]
            return self._send(200, (WEB_DIR / name).read_bytes(), ctype)
        self._json(404, {"error": "introuvable"})

    def do_POST(self):
        path = urlparse(self.path).path
        origin = self.headers.get("Origin")
        # Un en-tête personnalisé + même origine : une autre page web ne peut pas piloter la maison
        if (origin and urlparse(origin).netloc != self.headers.get("Host")) or not self.headers.get("X-Jarvis"):
            return self._json(403, {"error": "Requête refusée"})
        if not self._allowed():
            return self._json(403, {"error": "Accès refusé"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "requête invalide"})
        if length < 0 or length > 200_000:
            return self._json(413, {"error": "trop gros"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, RecursionError):   # JSON ou encodage invalide, ou imbrication absurde
            return self._json(400, {"error": "JSON invalide"})
        if not isinstance(body, dict):
            return self._json(400, {"error": "JSON invalide"})
        if path == "/api/session":
            try:
                return self._json(200, mint_session())
            except Exception as e:
                log.error("Session impossible : %s", e)
                return self._json(502, {"error": str(e)})
        if path == "/api/tool":
            name, args = body.get("name"), body.get("args") or {}
            if (not isinstance(name, str) or not isinstance(args, dict)
                    or name not in {t["name"] for t in ha_tools.all_tools()}):
                return self._json(400, {"error": "outil inconnu"})
            result = ha_tools.execute(name, args)
            log.info("Outil  : %s(%s) -> %s", name, json.dumps(args, ensure_ascii=False),
                     json.dumps(result, ensure_ascii=False)[:200])
            return self._json(200, result)
        self._json(404, {"error": "introuvable"})


def main():
    load_env()
    logging.basicConfig(level=env("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    if not env("OPENAI_API_KEY", "").startswith("sk-"):
        sys.exit("OPENAI_API_KEY manquante dans config.env")
    host, port = env("WEB_HOST", "127.0.0.1"), int(env("WEB_PORT", "8810"))
    server = ThreadingHTTPServer((host, port), Handler)
    log.info("Jarvis tablette prêt sur http://%s:%d (à exposer avec : sudo tailscale serve --bg %d)", host, port, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
