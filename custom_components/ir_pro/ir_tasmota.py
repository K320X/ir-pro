"""Tasmota-IR over an existing HA MQTT client. Never accept topics from the panel."""

import asyncio
from dataclasses import dataclass
import json
import re

from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from . import ir_codecs
from .errors import IRProError

PREFIX = "tasmota_"


@dataclass(frozen=True)
class Endpoint:
    """A Tasmota device has a registry ID but may have no IR entity."""

    device_id: str
    name: str
    topic: str
    send_topic: str
    reply_topic: str
    receive_topic: str
    platform = "tasmota"
    entity_id = None

    @property
    def id(self):
        return PREFIX + self.device_id


def _topics(config):
    # Same FullTopic substitutions as HATasmota. Only exact, individual routes.
    pattern, topic, prefixes = config["ft"], config["t"], config["tp"]
    if ("%prefix%" not in pattern or not pattern.endswith("/")
            or not any(token in pattern for token in ("%topic%", "%id%", "%hostname%"))
            or ("%hostname%" in pattern and not config.get("hn"))
            or not topic or topic.casefold() == "tasmotas"
            or not isinstance(prefixes, (list, tuple)) or len(prefixes) != 3
            or not all(isinstance(prefix, str) and prefix for prefix in prefixes)):
        raise ValueError("Invalid MQTT template")
    roots = [pattern.replace("%hostname%", config.get("hn", "")).replace("%id%", config["mac"][-6:])
             .replace("%prefix%", prefix).replace("%topic%", topic) for prefix in prefixes]
    if (len(set(roots)) != 3 or any(
            not root.strip("/") or "//" in root or re.search(r"[%+#\x00-\x1f]", root)
            or len(root.encode()) > 240 for root in roots)):
        raise ValueError("Ambiguous MQTT topic")
    command, status, telemetry = roots
    separate = bool(config.get("so", {}).get("4", 0))
    return (command + "IRSend", status + ("IRSEND" if separate else "RESULT"),
            telemetry + ("IRRECEIVED" if separate else "RESULT"))


def endpoints(hass):
    """Offer candidates separately: discovery does not advertise an IR pin."""
    data = hass.data.get("tasmota_discovery_data")
    if not data or "tasmota_discovery_instance" not in hass.data or "mqtt" not in hass.data:
        return {}
    devices = dr.async_get(hass)
    discovered = {}
    for entry in hass.config_entries.async_entries("tasmota", include_disabled=False):
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            for kind, address in device.connections:
                if kind == "mac":
                    discovered[address.replace(":", "").upper()] = device
    found = {}
    seen, conflicts = set(), set()
    for mac, config in data.items():
        if (not isinstance(config, dict) or not isinstance(mac, str)
                or not re.fullmatch(r"[a-fA-F0-9]{12}", mac) or config.get("mac") != mac):
            continue
        try:
            topics = _topics(config)
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
        conflicts.update(seen.intersection(topics))
        seen.update(topics)
        device = discovered.get(mac.upper())
        if not device or device.disabled_by:
            continue
        candidate = Endpoint(device.id, device.name_by_user or device.name or config["t"],
                             config["t"], *topics)
        found[candidate.id] = candidate
    return {key: item for key, item in found.items()
            if conflicts.isdisjoint((item.send_topic, item.reply_topic, item.receive_topic))}


def available(hass, endpoint):
    if not hass.data.get("mqtt") or not hass.data["mqtt"].client.connected:
        return False
    # Some IR bridges expose only disabled diagnostic sensors. In that case
    # the explicit send still requires a reply from Tasmota.
    states = [state.state for row in er.async_entries_for_device(er.async_get(hass), endpoint.device_id)
              if row.platform == "tasmota" and not row.disabled_by
              and (state := hass.states.get(row.entity_id))]
    return not states or any(state != "unavailable" for state in states)


async def _exchange(hass, endpoint, payload=None):
    # MQTT is optional. Only enter here for a configured, connected adapter.
    from homeassistant.components import mqtt

    sending = payload is not None
    topic = endpoint.reply_topic if sending else endpoint.receive_topic
    result = asyncio.get_running_loop().create_future()
    armed = not sending

    @callback
    def received(message):
        if (not armed or result.done() or message.retain or message.topic != topic
                or not message.payload or len(message.payload) > 65536):
            return
        try:
            values = json.loads(message.payload)
        except (ValueError, RecursionError, TypeError):
            return
        if not isinstance(values, dict):
            return
        if sending:
            if "IRSend" in values:
                result.set_result(values["IRSend"] == "Done")
        elif isinstance(frame := values.get("IrReceived"), dict):
            if "RawData" not in frame:
                result.set_exception(IRProError(
                    "learn_failed", "Activa SetOption58 1 en la consola de Tasmota y repite el aprendizaje."))
                return
            try:
                result.set_result(ir_codecs.tasmota_capture(frame))
            except ValueError:
                result.set_exception(IRProError(
                    "learn_failed", "Tasmota ha recibido una señal incompleta. Repite el paso o elige otro receptor."))

    unsubscribe = await mqtt.async_subscribe(hass, topic, received, qos=0)
    try:
        if sending:
            # HA batches broker subscriptions. A fast reply can otherwise be lost.
            ready = asyncio.Event()
            stop = mqtt.async_on_subscribe_done(hass, topic, 0, ready.set)
            try:
                await ready.wait()
            finally:
                stop()
            if endpoints(hass).get(endpoint.id) != endpoint or not mqtt.is_connected(hass):
                raise ValueError("Tasmota route changed")
            armed = True
            await mqtt.async_publish(hass, endpoint.send_topic, payload, qos=0, retain=False)
        return await result
    finally:
        unsubscribe()


async def receive(hass, endpoint):
    return await _exchange(hass, endpoint)


async def send(hass, endpoint, command):
    """Acknowledge one command. Don't retry a toggle if the reply was lost."""
    async with asyncio.timeout(8):
        if not await _exchange(hass, endpoint, ir_codecs.tasmota_payload(command)):
            raise ValueError("IRSend rejected")
