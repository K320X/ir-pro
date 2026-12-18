"""Derived automation buttons. No IR frames or editor rows are persisted here."""

import re
import unicodedata

from . import ac_profiles, guided, protocol_lg as lg
from .ac_extended import TOGGLE_POWER
from .studio import active_controlled_fields, record_configuration_key, scoped_configuration_key

_MODES = {
    "heat": ("Calor", "Heat", "sun"), "cool": ("Frío", "Cool", "snowflake"),
    "dry": ("Deshumidificar", "Dry", "droplet"), "fan": ("Ventilación", "Fan", "fan"),
    "auto": ("Automático", "Auto", "auto"),
}


def active(studio):
    profile = studio.get("guide")
    return bool(studio.get("type") == "stateful" and profile
                and ("calibration" in profile or profile["protocol"] == "lg2"
                     and profile["fields"] == guided.CLIMATE and profile["config"]["count"] in lg.FAN_CODES)
                and guided.active(studio, active_controlled_fields(studio, True)))


def _targets(studio):
    """Enumerate just the combinations that the validated encoder can emit."""
    if "calibration" in studio["guide"]:
        yield from ac_profiles.targets(studio)
        return
    config = studio["guide"]["config"]
    fans = (("auto",) if config["automatic"] else ()) + lg.FAN_VALUES[:config["count"]]
    yield {"power": False}
    for mode in config.get("modes", _MODES):
        rule = studio["limits"][mode]
        if mode in ("dry", "fan"):
            temperatures = (None,)
        elif rule["step"] == 1:
            temperatures = range(max(16, rule["low"]), min(30, rule["high"]) + 1)
        else:
            continue
        for temperature in temperatures:
            for fan in fans:
                settings = {"power": True, "mode": mode, "fan": fan}
                if temperature is not None:
                    settings["temperature"] = temperature
                yield settings


def _label(settings, spanish):
    if not settings["power"]:
        return ("Apagado" if spanish else "Off"), "power-off"
    es, en, icon = _MODES[settings["mode"]]
    parts = ["Encendido", es] if spanish else ["On", en]
    if "temperature" in settings:
        parts.append(f"{settings['temperature']} °C")
    if settings["fan"] == "auto":
        parts.append("Ventilador automático" if spanish else "Auto fan")
    else:
        speed = lg.FAN_VALUES.index(settings["fan"]) + 1
        parts.append(("Ventilador " if spanish else "Fan ") + str(speed))
    if swing := settings.get("swing"):
        names = {"auto": "Oscilación" if spanish else "Swing", "off": "Sin oscilación" if spanish else "Swing off"}
        parts.append(names.get(swing, ("Posición " if spanish else "Position ") + swing[-1]))
    return " · ".join(parts), icon


def entity_slug(name):
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub("[^a-z0-9]+", "_", name.lower()).strip("_")


def buttons(emitter, device, language, registered):
    """Keep the original button for each matching manual power recording.

    A colon cannot appear in a user function key or device ID. Registry keys
    therefore cannot collide with editor IDs, even if a name or language changes.
    """
    studio = device.get("studio", {})
    if not active(studio):
        return
    toggles = studio["guide"]["protocol"] in TOGGLE_POWER
    captured = {record_configuration_key(row) for row in studio["savedStates"]
                if row.get("intent", "on") == ("adjust" if toggles else "on") and row.get("signal")}
    prefix = entity_slug(emitter["name"] + " " + device["name"])[:160].rstrip("_") or "ir_pro"
    for settings in _targets(studio):
        # Dry and fan ignore the prepared temperature when comparing saved states.
        fields = studio["guide"]["fields"] if settings["power"] else ["power"]
        suffix = ":".join(str(settings.get(k, "-")) for k in ("mode", "temperature", "fan"))
        if "swing" in settings:
            suffix += ":" + settings["swing"]
        intent = ("adjust" if settings["power"] else "toggle") if toggles else ""
        key = f"preset:{device['id']}:{intent + ':' if intent else ''}{suffix}"
        # Never withdraw an automation already in use when a user explicitly
        # adds a separate learned command after the guide was activated.
        if captured and key not in registered and scoped_configuration_key(
                {**studio["state"], **settings}, fields, extended=True) in captured:
            continue
        name, icon = _label(settings, language == "es")
        if intent == "toggle":
            name, icon = ("Alternar encendido" if language == "es" else "Toggle power"), "power"
        elif intent == "adjust":
            name = ("Ajuste" if language == "es" else "Adjust") + name[name.index(" · "):]
        yield {
            **({"intent": intent} if intent else {}),
            "key": key, "type": "button",
            "device_id": device["id"], "name": name, "icon": icon,
            "entity": registered.get(key) or f"button.{prefix}_{entity_slug(name)}", "settings": settings,
        }
