"""Sapin Govee H6840 : apprend ce modèle à l'intégration officielle « Govee lights local ».

Home Assistant 2026.9 est livré avec une bibliothèque Govee qui ne connaît pas le H6840 : elle ne lui laisse
que marche/arrêt. Ce dossier n'ajoute aucun code de pilotage. Il inscrit le modèle dans la table de la
bibliothèque (couleur, blanc réglable, luminosité, ses 12 effets : les mêmes valeurs que Home Assistant
2026.11), puis rend la main à l'intégration officielle, telle qu'elle est livrée avec Home Assistant.

Retour en arrière : supprimer ce dossier et redémarrer Home Assistant.
Dès que Home Assistant connaît lui-même le H6840 (2026.11 et suivants), ce dossier ne fait plus rien et
doit être supprimé.
"""
import logging

from govee_local_api.light_capabilities import GOVEE_LIGHT_CAPABILITIES

# L'intégration officielle, inchangée : c'est elle qui fait tout le travail.
from homeassistant.components.govee_light_local import *  # noqa: F403
from homeassistant.components.govee_light_local import async_setup_entry, async_unload_entry  # noqa: F401

_LOGGER = logging.getLogger(__name__)

MODELE = "H6840"
# Effets du micrologiciel du H6840 et leur code (bibliothèque govee-local-api 3.3.1, data/model_scenes.json)
EFFETS = {
    "rainbow": 36, "meteor": 38, "star": 39, "bubble": 29, "valentines_day": 34, "stack": 32,
    "lottery_machine": 24, "countdown": 33, "ring_toss": 25, "dodging": 28, "poker": 37, "aircraft_battle": 35,
}

if MODELE in GOVEE_LIGHT_CAPABILITIES:
    _LOGGER.warning("Home Assistant connaît déjà le %s : le dossier custom_components/govee_light_local "
                    "ne sert plus à rien, vous pouvez le supprimer", MODELE)
else:
    from govee_local_api.light_capabilities import GoveeLightCapabilities, GoveeLightFeatures

    GOVEE_LIGHT_CAPABILITIES[MODELE] = GoveeLightCapabilities(
        GoveeLightFeatures.COLOR_RGB | GoveeLightFeatures.COLOR_KELVIN_TEMPERATURE
        | GoveeLightFeatures.BRIGHTNESS | GoveeLightFeatures.SCENES,
        [], {nom: bytes([code]) for nom, code in EFFETS.items()})
