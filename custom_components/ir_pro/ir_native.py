"""Resolve registry-backed IR entities and locally configured bridges."""

import asyncio

from homeassistant.components import infrared
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from . import ir_codecs, ir_remotes, ir_signals, ir_tasmota


class RawCommand(infrared.InfraredCommand):
    """One transmission, including any repeats already present in the waveform."""

    def __init__(self, command: str) -> None:
        self._timings, frequency = ir_signals.decode(command)
        super().__init__(modulation=frequency, repeat_count=0)

    def get_raw_timings(self) -> list[int]:
        return self._timings.copy()


def legacy(entry):
    return entry.platform == "broadlink" and entry.entity_id.startswith("remote.")


def resolve(hass, identifier):
    if identifier.startswith(ir_tasmota.PREFIX):
        return ir_tasmota.endpoints(hass).get(identifier)
    return er.async_get(hass).async_get(identifier)


def check_command(entry, command):
    """Preflight transport limits before committing a recording or a copy."""
    if isinstance(entry, ir_tasmota.Endpoint):
        ir_codecs.tasmota_payload(command)
    elif entry.platform in ir_remotes.TUYA:
        ir_codecs.tuya_payload(command)
    elif entry.platform == ir_remotes.XIAOMI:
        ir_codecs.xiaomi_payload(command)


def available(hass, entry):
    if isinstance(entry, ir_tasmota.Endpoint):
        return ir_tasmota.available(hass, entry)
    state = hass.states.get(entry.entity_id)
    return bool(state and not entry.disabled_by and (
        state.state == STATE_ON if entry.entity_id.startswith("remote.") else state.state != STATE_UNAVAILABLE
    ))


def can_learn(hass, entry):
    state = hass.states.get(entry.entity_id)
    return bool(state and int(state.attributes.get("supported_features") or 0) & 1)


def is_emitter(hass, entry):
    return isinstance(entry, ir_tasmota.Endpoint) or legacy(entry) or ir_remotes.supported(hass, entry) or (
        entry.entity_id.startswith("infrared.")
        and entry.entity_id in infrared.async_get_emitters(hass)
    )


def is_receiver(hass, entry):
    if isinstance(entry, ir_tasmota.Endpoint):
        return True
    if legacy(entry):
        return can_learn(hass, entry)
    if ir_remotes.supported(hass, entry, learn=True):
        return entry.platform == ir_remotes.XIAOMI or can_learn(hass, entry)
    return (entry.entity_id.startswith("infrared.")
            and entry.entity_id in infrared.async_get_receivers(hass))


def endpoints(hass, saved_ids):
    """Keep saved IDs and pair physical emitters with the right receivers."""
    registry = er.async_get(hass)
    remote_rows = [e for e in registry.entities.values() if e.entity_id.startswith("remote.")]
    remotes = [e for e in remote_rows if legacy(e)]

    def registered(keys):
        for key in keys:
            entry = registry.async_get(key)
            if entry and key.startswith("infrared.") and not entry.disabled_by:
                yield entry

    native = list(registered(infrared.async_get_emitters(hass)))
    # A sole enabled infrared entity still works when remote is disabled.
    # Never silently replace a UUID already used for learned commands.
    native_devices = {e.device_id for e in native if e.platform == "broadlink" and e.device_id}
    saved_native = {e.device_id for e in native if e.id in saved_ids and e.device_id}
    emitters = [e for e in remotes if e.id in saved_ids or e.device_id not in native_devices
                or (not e.disabled_by and e.device_id not in saved_native)]
    preferred = {e.device_id for e in emitters if e.device_id}
    emitters.extend(e for e in native if e.platform != "broadlink" or e.id in saved_ids
                    or e.device_id not in preferred)
    receivers = [e for e in remotes if not e.disabled_by and can_learn(hass, e)]
    receivers.extend(registered(infrared.async_get_receivers(hass)))
    # Tuya Local offers a native LED and a remote for learning. Keep one
    # choice per transmitter without changing an existing installation's ID.
    for row in remote_rows:
        if legacy(row) or row.disabled_by:
            continue
        if is_receiver(hass, row):
            receivers.append(row)
        if not ir_remotes.supported(hass, row):
            continue
        siblings = [led for led in native if row.device_id and led.device_id == row.device_id
                    and led.platform == row.platform]
        if row.id in saved_ids or not siblings:
            emitters.append(row)
            if row.id in saved_ids:
                emitters = [e for e in emitters if e not in siblings or e.id in saved_ids]
    bridges = list(ir_tasmota.endpoints(hass).values())
    emitters.extend(bridges)
    receivers.extend(bridges)
    return emitters, receivers


def _learn_button(hass, receiver):
    """Zigbee2MQTT can expose a one-shot learn button next to its IR receiver."""
    if receiver.platform != "mqtt" or not receiver.device_id:
        return None
    # The discovery identifiers carry both the Zigbee device and MQTT base
    # topic. Never arm a generic MQTT button based on its displayed name.
    prefix, separator, topic = receiver.unique_id.partition("_learned_ir_timings_")
    if not separator or not prefix or not topic:
        return None
    entries = er.async_entries_for_device(er.async_get(hass), receiver.device_id)
    matches = [
        entry for entry in entries
        if entry.platform == "mqtt" and entry.device_id == receiver.device_id
        and entry.entity_id.startswith("button.")
        and entry.config_entry_id == receiver.config_entry_id and not entry.disabled_by
        and entry.unique_id == f"{prefix}_learn_ir_code_{topic}"
    ]
    return matches[0] if len(matches) == 1 else None


async def receive(hass, receiver):
    """Subscribe for one valid frame, detaching even on timeout or cancellation."""
    if isinstance(receiver, ir_tasmota.Endpoint):
        return await ir_tasmota.receive(hass, receiver)
    if receiver.entity_id.startswith("remote."):
        return await ir_remotes.receive(hass, receiver)
    result = asyncio.get_running_loop().create_future()

    @callback
    def received(signal):
        if result.done():
            return
        try:
            command = ir_signals.capture(signal.timings, signal.modulation)
        except (ValueError, TypeError):
            return  # Ignore malformed events and short noise during the same wait.
        result.set_result(command)

    unsubscribe = infrared.async_subscribe_receiver(hass, receiver.id, received)
    try:
        arm = _learn_button(hass, receiver)
        if arm:
            await hass.services.async_call(
                "button", "press", {"entity_id": arm.entity_id}, blocking=True
            )
        return await result
    finally:
        unsubscribe()


async def send(hass, emitter, command):
    if isinstance(emitter, ir_tasmota.Endpoint):
        await ir_tasmota.send(hass, emitter, command)
    elif emitter.entity_id.startswith("remote."):
        await ir_remotes.send(hass, emitter, command)
    else:
        check_command(emitter, command)
        await infrared.async_send_command(hass, emitter.id, RawCommand(command))
