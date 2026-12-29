"""IR Pro's durable state, IR transports and real command execution."""

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager, nullcontext
from copy import deepcopy
from itertools import batched
import logging
import math
import time
from typing import Any
from uuid import UUID, uuid4

from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.storage import Store

from . import (
    ac_extended, ac_profiles, ac_protocols, duplication, guided,
    ir_native, ir_remotes, ir_signals, ir_tasmota, presets, setup_guide,
)
from .const import DOMAIN, EMPTY_MODEL, LEARN_TIMEOUT, STORAGE_KEY, STORAGE_VERSION, VERSION
from .errors import IRProError
from .localization import normalize_language
from .studio import (
    active_controlled_fields, apply_state_effect, independent_action_owner,
    learned_action_owner, learned_action_signature, mode_allows, record_configuration_key,
    record_fields, scoped_configuration_key, sync_studio, validate_controlled_fields,
)
from .validation import ENTITY, signal_is_learned, validate_model

_LOGGER = logging.getLogger(__name__)

# Home Assistant may register an entire group synchronously on the event loop.
_ENTITY_BATCH_SIZE = 128


class LearnSession:
    """Only the wait for IR input can be interrupted, never a storage write."""

    def __init__(self) -> None:
        self.listener: asyncio.Task | None = None
        self.cancelled = False

    def cancel(self) -> asyncio.Task | None:
        """Stop listening once and wait for the receiver's cleanup."""
        task = self.listener
        if task is not None and not task.done():
            if not self.cancelled and not task.cancelling():
                self.cancelled = True
                task.cancel()
            return task
        return None


class IRProManager:
    """One manager, one Store and immutable identities for a HA instance."""

    def __init__(self, hass, entry) -> None:
        self.hass = hass
        self.entry = entry
        # _write gives Store a detached snapshot, safe to serialize off the loop.
        self.store = Store(
            hass, STORAGE_VERSION, STORAGE_KEY, private=True, atomic_writes=True,
            serialize_in_event_loop=False,
        )
        self.model = deepcopy(EMPTY_MODEL)
        self.revision = 0
        self.signals: dict[str, dict] = {}
        self._lock = asyncio.Lock()
        self._entity_lock = asyncio.Lock()
        self._source_locks: dict[str, asyncio.Lock] = {}
        self._cooldowns: dict[str, float] = {}
        self._listeners: set[Callable] = set()
        self._platforms: dict[str, tuple[Callable, Callable]] = {}
        self._entities: dict[str, Any] = {}
        self._presets: dict[str, dict] = {}
        self._preset_counts: dict[str, int] = {}
        self._preset_listeners: set[Callable] = set()
        self._reporting_availability: dict[str, bool] | None = None
        self._pending_refresh: asyncio.Handle | None = None
        self._source_changed = False
        self._unsubs: list[Callable] = []
        self._operations: set[asyncio.Task] = set()
        self._closing = False
        self._entity_rename_pending = False

    @property
    def registry(self):
        return er.async_get(self.hass)

    def _catalogs(self):
        """List physical adapters and suggest only unambiguous receiver pairs."""
        devices = dr.async_get(self.hass)
        sources, receivers = ir_native.endpoints(
            self.hass, {e["sourceId"] for e in self.model["emitters"]}
        )

        def describe(entry):
            if isinstance(entry, ir_tasmota.Endpoint):
                return {"id": entry.id, "entity_id": entry.topic, "device_id": entry.device_id,
                        "name": entry.name, "model": "Tasmota IR", "bridge": "tasmota",
                        "available": ir_native.available(self.hass, entry)}
            state = self.hass.states.get(entry.entity_id)
            device = devices.async_get(entry.device_id) if entry.device_id else None
            brand = {"tuya_local": "Tuya Local", "localtuya": "LocalTuya",
                     "xiaomi_miio": "Xiaomi Mi IR"}.get(entry.platform)
            name = ((state.name if state else None) or entry.name or entry.original_name
                    or (device and device.name) or entry.entity_id)
            return {
                "id": entry.id, "entity_id": entry.entity_id, "device_id": entry.device_id,
                **({"bridge": entry.platform} if entry.platform == ir_remotes.XIAOMI else {}),
                "name": name, "model": (device.model if device else None) or brand or entry.platform.title(),
                "available": ir_native.available(self.hass, entry),
            }

        def sort_key(item):
            return item["name"].casefold(), item["entity_id"]

        result = []
        for source in sources:
            local = [r for r in receivers if source.device_id and r.device_id == source.device_id
                     and ir_native.available(self.hass, r)]
            suggested = source.id if source in receivers else local[0].id if len(local) == 1 else ""
            result.append({
                **describe(source), "canLearn": bool(suggested), "receiverId": suggested,
                "ambient": self._ambient_readings(source.device_id, source.platform),
            })
        return sorted(result, key=sort_key), sorted(map(describe, receivers), key=sort_key)

    def catalog(self) -> list[dict]:
        return self._catalogs()[0]

    def _ambient_readings(self, device_id: str | None, platform: str) -> dict:
        """Only sensor entities on the physical transmitter and its integration."""
        if not device_id:
            return {}
        result = {}
        entries = er.async_entries_for_device(self.registry, device_id)
        for entity in sorted(entries, key=lambda item: item.entity_id):
            if entity.platform != platform or entity.device_id != device_id or entity.disabled_by or not entity.entity_id.startswith("sensor."):
                continue
            state = self.hass.states.get(entity.entity_id)
            if not state or not isinstance(state.state, (str, int, float)) or isinstance(state.state, bool):
                continue
            try:
                value = float(state.state)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue
            kind = state.attributes.get("device_class")
            unit = state.attributes.get("unit_of_measurement")
            if kind == "temperature" and unit in ("°C", "C", "℃", "°F", "F"):
                unit = "°F" if unit in ("°F", "F") else "°C"
            elif kind == "humidity" and unit == "%" and 0 <= value <= 100:
                pass
            else:
                continue
            if kind not in result:
                result[kind] = {"entity_id": entity.entity_id, "state": value, "unit": unit}
        return result

    def _refresh_entity_ids(self) -> None:
        """Respect renames made in HA's entity registry."""
        if self._entity_rename_pending:
            return
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                for function in device["functions"]:
                    entity_id = self.registry.async_get_entity_id(function["type"], DOMAIN, function["key"])
                    if entity_id:
                        function["entity"] = entity_id

    def envelope(self, notices: list[str] | None = None) -> dict:
        self._refresh_entity_ids()
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                for function in device["functions"]:
                    function["signals"] = {
                        signal: self._learned_reference(function, emitter["sourceId"], signal)
                        for signal in function["signal_refs"]
                    }
                if "studio" in device:
                    sync_studio(device["studio"], device["functions"])
        catalog, receivers = self._catalogs()
        response = {
            "model": deepcopy(self.model), "revision": self.revision,
            "catalog": catalog, "receivers": receivers, "version": VERSION,
        }
        # No raw codes or private guided references are exposed to the UI.
        for emitter in response["model"]["emitters"]:
            for device in emitter["devices"]:
                profile = device.get("studio", {}).get("guide")
                if profile:
                    has_samples = bool(profile.pop("refs", None))
                    if "calibration" in profile:
                        profile.pop("calibration")
                        profile["label"] = ac_protocols.VARIANTS[profile["protocol"]].name
                        if profile["protocol"] in ac_extended.TOGGLE_POWER:
                            profile["togglePower"] = True
                        profile["capabilities"] = ac_profiles.capabilities(profile, device["studio"]["limits"])
                    profile["generatedCount"] = self._preset_counts.get(device["id"], 0)
                    samples = guided.build_plan(profile["config"], profile["fields"])
                    profile["samples"] = [s for i, s in enumerate(samples, 1) if i not in profile["blocked"]]
                    if not has_samples:
                        profile["samples"] = []
        if notices:
            response["notices"] = notices
        return response

    async def async_load(self) -> None:
        """Load only our own storage, starting entirely empty on first setup."""
        stored = await self.store.async_load()
        if stored is None:
            return
        if not isinstance(stored, dict) or not isinstance(stored.get("signals", {}), dict):
            raise IRProError("storage_error", "La configuración guardada de IR Pro no es válida.")
        records = stored.get("signals", {})
        for reference, record in records.items():
            if not isinstance(reference, str) or not isinstance(record, dict) or not all(
                isinstance(record.get(field), str)
                for field in ("source_id", "device_id", "function_key", "signal", "device", "command")
            ) or record["signal"] not in ("press", "on", "off"):
                raise IRProError("storage_error", "Hay una referencia de señal guardada no válida.")
            if record["command"].startswith(ir_signals.RAW):
                try:
                    ir_signals.decode(record["command"])
                except (ValueError, TypeError, RecursionError):
                    raise IRProError("storage_error", "Hay una referencia de señal guardada no válida.") from None
            record["tested"] = record.get("tested") is True
            record["verified"] = record.get("verified") is True
            record["captured"] = record.get("captured") is True
        incoming = stored.get("model", EMPTY_MODEL)
        if not isinstance(incoming, dict) or type(stored.get("revision", 0)) is not int:
            raise IRProError("storage_error", "La configuración guardada de IR Pro no es válida.")
        known = {e["sourceId"] for e in incoming.get("emitters", []) if isinstance(e, dict) and isinstance(e.get("sourceId"), str)}
        self.model, _ = validate_model(incoming, EMPTY_MODEL, known, records, set(), loading=True)
        self.signals = deepcopy(records)
        self.revision = max(0, int(stored.get("revision", 0)))
        # No device acknowledgement exists. A restart must never imply it is on.
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                for function in device["functions"]:
                    function["on"] = None
        if not stored.get("complete_copies"):
            await self._restore_incomplete_copies()

    async def _restore_incomplete_copies(self) -> None:
        """Upgrade only exact, empty pre-1.2.1 copies without changing any ID."""
        model, records = deepcopy(self.model), dict(self.signals)
        changed = False
        for source_id, original, destination_id, target in duplication.legacy_pairs(model, records):
            try:
                await duplication.attach_signals(self.hass, self.registry.async_get(source_id),
                                                 source_id, original, destination_id, target, records)
            except IRProError:
                _LOGGER.warning("Original IR signals unavailable. Leaving an earlier IR Pro copy unchanged")
                continue
            changed = True
        if not changed:
            return
        try:
            model, _ = validate_model(model, self.model, set(), records, set(), loading=True)
            await self._write(model, records, self.revision + 1)
        except IRProError:
            _LOGGER.warning("Could not upgrade earlier IR Pro copies. Keeping the original configuration")
            return
        self.model, self.signals, self.revision = model, records, self.revision + 1

    async def _write(self, model: dict, records: dict, revision: int) -> None:
        try:
            await self.store.async_save({
                "model": deepcopy(model), "signals": deepcopy(records), "revision": revision,
                "complete_copies": True,
            })
        except Exception as err:
            raise IRProError("storage_error", "No se ha podido guardar la configuración.") from err

    def _find_device(self, device_id: str):
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                if device["id"] == device_id:
                    return emitter, device
        raise IRProError("invalid_model", "El dispositivo ya no existe.")

    async def async_state_entities(self, device_id: str) -> dict:
        """Fetch real registry IDs only when the user expands this device."""
        self._find_device(device_id)
        rows = []
        for key, preset in self._presets.items():
            if preset["device_id"] != device_id:
                continue
            entity_id = self.registry.async_get_entity_id("button", DOMAIN, key)
            if entity_id:
                rows.append({"id": key, "entity": entity_id, "settings": dict(preset["settings"]),
                             **({"intent": preset["intent"]} if "intent" in preset else {})})
        return {"rows": rows, "revision": self.revision}

    def find_function(self, key: str):
        if preset := self._presets.get(key):
            emitter, device = self._find_device(preset["device_id"])
            return emitter, device, preset
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                for function in device["functions"]:
                    if function["key"] == key:
                        return emitter, device, function
        return None

    def _source(self, source_id: str):
        source = ir_native.resolve(self.hass, source_id)
        if not source or source.id != source_id or not ir_native.is_emitter(self.hass, source):
            raise IRProError("source_unavailable", "El emisor ya no está disponible en Home Assistant.")
        if not ir_native.available(self.hass, source):
            raise IRProError("source_unavailable", "El emisor está desconectado o desactivado.")
        return source, self.hass.states.get(source.entity_id) if source.entity_id else None

    def _learning_receiver(self, source_id):
        """Never silently substitute a receiver after a rename, deletion or outage."""
        source, _ = self._source(source_id)
        emitter = next((e for e in self.model["emitters"] if e["sourceId"] == source_id), {})
        receiver_id = emitter.get("receiverId", source_id if ir_native.legacy(source) else "")
        if not receiver_id:
            raise IRProError("invalid_signal", "Selecciona un receptor en el menú del emisor para aprender señales.")
        receiver = ir_native.resolve(self.hass, receiver_id)
        if (not receiver or receiver.id != receiver_id or not ir_native.available(self.hass, receiver)
                or not ir_native.is_receiver(self.hass, receiver)):
            raise IRProError("source_unavailable", "El receptor seleccionado no está disponible. Revisa el menú del emisor.")
        return receiver

    def _source_available(self, source_id):
        # A synchronous notification may query thousands of presets on one
        # transmitter. Never reuse this snapshot for a send or after a yield.
        snapshot = self._reporting_availability
        if snapshot is not None and source_id in snapshot:
            return snapshot[source_id]
        try:
            self._source(source_id)
        except IRProError:
            available = False
        else:
            available = True
        if snapshot is not None:
            snapshot[source_id] = available
        return available

    def function_available(self, key: str) -> bool:
        found = self.find_function(key)
        if not found:
            return False
        emitter, device, function = found
        if not self._source_available(emitter["sourceId"]):
            return False
        if key in self._presets:
            return True
        if not mode_allows(device.get("studio", {}), key):
            return False
        required = ("press",) if function["type"] == "button" else ("on", "off")
        return all(self._learned_reference(function, emitter["sourceId"], signal) for signal in required)

    def _learned_reference(self, function: dict, source_id: str, signal: str) -> bool:
        record = self.signals.get(function.get("signal_refs", {}).get(signal, ""))
        return bool(record and record["source_id"] == source_id and record["signal"] == signal and signal_is_learned(record))

    @callback
    def _notify(self, *, source_changed=False) -> None:
        listeners = self._listeners | self._preset_listeners if source_changed else self._listeners
        previous, self._reporting_availability = self._reporting_availability, {}
        try:
            for listener in tuple(listeners):
                try:
                    listener()
                except Exception:
                    _LOGGER.exception("Unable to update an IR Pro entity")
        finally:
            self._reporting_availability = previous

    def async_add_listener(self, listener: Callable, *, preset=False) -> Callable:
        listeners = self._preset_listeners if preset else self._listeners
        listeners.add(listener)
        return lambda: listeners.discard(listener)

    @callback
    def _flush_refresh(self) -> None:
        """Leave the HA event dispatch before writing any entity state."""
        self._pending_refresh = None
        source_changed, self._source_changed = self._source_changed, False
        if not self._closing:
            self._notify(source_changed=source_changed)

    async def async_start(self) -> None:
        """Coalesce only relevant registry, availability and sensor changes."""
        @callback
        def changed(event) -> None:
            if self._closing:
                return
            data = event.data
            entity_id = data.get("entity_id", "")
            registry_event = event.event_type != EVENT_STATE_CHANGED
            old, new = data.get("old_state"), data.get("new_state")
            availability_changed = registry_event or not old or not new or (
                (old.state == STATE_UNAVAILABLE) != (new.state == STATE_UNAVAILABLE)
            )
            if event.event_type == "device_registry_updated":
                device_id = data.get("device_id")
                if not device_id or not any(
                    ir_tasmota.PREFIX + device_id in (item["sourceId"], item.get("receiverId"))
                    for item in self.model["emitters"]
                ):
                    return
                self._source_changed = True
            elif entity_id.startswith("remote."):
                source = self.registry.async_get(entity_id)
                if not (source and source.platform in ("broadlink", *ir_remotes.TUYA, ir_remotes.XIAOMI)):
                    if not registry_event or data.get("action") != "remove":
                        return
                if (not registry_event and old and new and old.state == new.state
                        and old.attributes.get("supported_features") == new.attributes.get("supported_features")
                        and old.attributes.get("friendly_name") == new.attributes.get("friendly_name")):
                    return
                self._source_changed = True
            elif entity_id.startswith("infrared."):
                # Timestamps change on every IR frame. Only availability affects the panel.
                if not availability_changed:
                    return
                self._source_changed = True
            elif entity_id.startswith("sensor."):
                sensor = self.registry.async_get(entity_id)
                if sensor and sensor.platform == "tasmota" and sensor.device_id:
                    if availability_changed:
                        self._source_changed = True
                    elif new.attributes.get("device_class") not in ("temperature", "humidity"):
                        return
                elif not sensor or not sensor.device_id:
                    if not registry_event or data.get("action") != "remove":
                        return
                elif (not registry_event and "new_state" in data and not any(
                    state and state.attributes.get("device_class") in ("temperature", "humidity")
                    for state in (data.get("old_state"), data.get("new_state"))
                )):
                    return
                elif not any(source.platform == sensor.platform and ir_native.is_emitter(self.hass, source)
                             for source in er.async_entries_for_device(self.registry, sensor.device_id)):
                    return
            elif registry_event and entity_id.startswith(("button.", "switch.")) and data.get("old_entity_id"):
                # Only renaming an IR Pro entity affects its ID in the panel.
                # Registration and attribute updates must never fan out to all buttons.
                entry = self.registry.async_get(entity_id)
                if not entry or entry.platform != DOMAIN:
                    return
            elif availability_changed and entity_id.startswith(("binary_sensor.", "switch.", "light.", "fan.", "cover.", "camera.")):
                entry = self.registry.async_get(entity_id)
                if not entry or entry.platform != "tasmota":
                    return
                self._source_changed = True
            else:
                return
            if self._pending_refresh is None:
                self._pending_refresh = asyncio.get_running_loop().call_soon(self._flush_refresh)

        self._unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, changed))
        self._unsubs.append(self.hass.bus.async_listen("entity_registry_updated", changed))
        self._unsubs.append(self.hass.bus.async_listen("device_registry_updated", changed))
        if "mqtt" in self.hass.data:
            from homeassistant.components import mqtt

            @callback
            def connection_changed(connected):
                if not self._closing:
                    self._notify(source_changed=True)

            self._unsubs.append(mqtt.async_subscribe_connection_status(self.hass, connection_changed))

    def _prepare_entity_renames(self, candidate: dict, renames: dict | None) -> tuple[dict, list[tuple[str, str, str]]]:
        """Allow only explicit existing-function renames, before any side effects."""
        if renames is None or renames == {}:
            return self.model, []
        if not isinstance(renames, dict) or len(renames) > 1500:
            raise IRProError("invalid_model", "Los cambios de entidades no son válidos.")
        if not isinstance(candidate, dict):
            raise IRProError("invalid_model", "La configuración no es válida.")
        incoming = {}
        emitters = candidate.get("emitters", [])
        for emitter in emitters if isinstance(emitters, list) else []:
            devices = emitter.get("devices", []) if isinstance(emitter, dict) else []
            for device in devices if isinstance(devices, list) else []:
                functions = device.get("functions", []) if isinstance(device, dict) else []
                for function in functions if isinstance(functions, list) else []:
                    if isinstance(function, dict) and isinstance(function.get("key"), str):
                        incoming.setdefault(function["key"], []).append(function)
        rebased = deepcopy(self.model)
        current = {function["key"]: function for emitter in rebased["emitters"] for device in emitter["devices"] for function in device["functions"]}
        updates = []
        for key, target in renames.items():
            old = current.get(key) if isinstance(key, str) else None
            requested = incoming.get(key, []) if isinstance(key, str) else []
            if old is None or len(requested) != 1 or requested[0].get("type") != old["type"]:
                raise IRProError("invalid_model", "Solo se puede cambiar la entidad de una función existente del mismo tipo.")
            if not isinstance(target, str) or not ENTITY.fullmatch(target) or not target.startswith(old["type"] + ".") or requested[0].get("entity") != target:
                raise IRProError("invalid_model", "El nombre de entidad debe conservar button. o switch. y usar un identificador válido.")
            occupied = self.registry.async_get(target)
            if occupied and not (occupied.platform == DOMAIN and occupied.unique_id == key and occupied.config_entry_id == self.entry.entry_id):
                raise IRProError("invalid_model", "La entidad elegida ya está en uso. Escribe otro identificador.")
            registered = self.registry.async_get_entity_id(old["type"], DOMAIN, key)
            if registered:
                entry = self.registry.async_get(registered)
                if not entry or entry.config_entry_id != self.entry.entry_id:
                    raise IRProError("invalid_model", "La entidad no pertenece a esta integración de IR Pro.")
                if registered != target:
                    updates.append((registered, target, key))
            old["entity"] = target
        return rebased, updates

    def _rollback_entity_renames(self, updates: list[tuple[str, str, str]]) -> None:
        for previous, target, key in reversed(updates):
            entry = self.registry.async_get(target)
            if entry and entry.platform == DOMAIN and entry.unique_id == key and entry.config_entry_id == self.entry.entry_id:
                self.registry.async_update_entity(target, new_entity_id=previous)

    async def async_duplicate(self, device_id: str, emitter_id: str, name: str, expected_revision: int) -> dict:
        """Only the server can duplicate a profile and its complete set of signals."""
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            if type(expected_revision) is not int or expected_revision != self.revision:
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 70:
                raise IRProError("invalid_model", "El nombre del dispositivo no es válido.")
            self._refresh_entity_ids()
            source, original = self._find_device(device_id)
            model, records = deepcopy(self.model), dict(self.signals)
            emitter = next((e for e in model["emitters"] if e["id"] == emitter_id), None)
            if not emitter:
                raise IRProError("invalid_model", "El emisor no está disponible en Home Assistant.")
            target = duplication.new_device(model, emitter, original, name.strip(), self.registry.entities)
            source_id = source["sourceId"]
            destination = ir_native.resolve(self.hass, emitter["sourceId"])
            if source_id != emitter["sourceId"] and (not destination or destination.id != emitter["sourceId"]):
                raise IRProError("source_unavailable", "El emisor ya no está disponible en Home Assistant.")
            await duplication.attach_signals(
                self.hass, self.registry.async_get(source_id), source_id, original,
                emitter["sourceId"], target, records,
                native=bool(destination and not ir_native.legacy(destination)),
            )
            if source_id != emitter["sourceId"]:
                for key in records.keys() - self.signals.keys():
                    self._check_frame(destination, records[key]["command"], "invalid_model")
            emitter["devices"].append(target)
            # All device data comes from our own saved model, including historical
            # captures that may have a different scope than the current controls.
            model, notices = validate_model(model, self.model, set(), records,
                                             set(self.registry.entities), loading=True)
            revision = self.revision + 1
            await self._write(model, records, revision)
            self.model, self.signals, self.revision = model, records, revision
            await self.async_sync_entities()
            return self.envelope(notices)

    async def async_save_model(self, candidate: dict, expected_revision: int, *, entity_renames: dict | None = None) -> dict:
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            if type(expected_revision) is not int or expected_revision != self.revision:
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            self._refresh_entity_ids()
            validation_current, registry_renames = self._prepare_entity_renames(candidate, entity_renames)
            model, notices = validate_model(
                candidate, validation_current, {source["id"] for source in self.catalog()},
                self.signals, set(self.registry.entities),
            )
            previous = {e["id"]: e.get("receiverId") for e in self.model["emitters"]}
            for emitter in model["emitters"]:
                receiver_id = emitter.get("receiverId")
                if receiver_id and previous.get(emitter["id"]) != receiver_id:
                    receiver = ir_native.resolve(self.hass, receiver_id)
                    if (not receiver or receiver.id != receiver_id or not ir_native.is_receiver(self.hass, receiver)
                            or not ir_native.available(self.hass, receiver)):
                        raise IRProError("invalid_model", "El receptor seleccionado no está disponible. Revisa el menú del emisor.")
            # Old drafts are never a source of trusted signals or estimated state.
            referenced = {ref for e in model["emitters"] for d in e["devices"] for f in d["functions"] for ref in f["signal_refs"].values()}
            referenced.update(ref for e in model["emitters"] for d in e["devices"]
                              for ref in d.get("studio", {}).get("guide", {}).get("refs", []))
            old_keys = {f["key"] for e in self.model["emitters"] for d in e["devices"] for f in d["functions"]}
            new_keys = {f["key"] for e in model["emitters"] for d in e["devices"] for f in d["functions"]}
            new_devices = {d["id"] for e in model["emitters"] for d in e["devices"]}
            records = {
                ref: deepcopy(record) for ref, record in self.signals.items()
                if ref in referenced or (
                    record["device_id"] in new_devices
                    and record["function_key"] not in old_keys - new_keys
                    and time.time() - record.get("created", 0) < 86400
                )
            }
            revision = self.revision + 1
            applied = []
            self._entity_rename_pending = bool(registry_renames)
            try:
                for change in registry_renames:
                    applied.append(change)
                    self.registry.async_update_entity(change[0], new_entity_id=change[1])
                await self._write(model, records, revision)
            except BaseException as err:
                try:
                    self._rollback_entity_renames(applied)
                except Exception as rollback_error:
                    raise IRProError("storage_error", "No se ha podido restaurar el nombre de la entidad. Revisa el registro de entidades antes de volver a guardar.") from rollback_error
                if isinstance(err, Exception) and not isinstance(err, IRProError):
                    raise IRProError("storage_error", "No se ha podido guardar el cambio de entidad.") from err
                raise
            finally:
                self._entity_rename_pending = False
            self.model, self.signals, self.revision = model, records, revision
            await self.async_sync_entities()
            return self.envelope(notices)

    async def _remote_call(self, source_id: str, service: str, record: dict, *, validate_only: bool = False) -> None:
        source, _ = self._source(source_id)
        if not ir_native.legacy(source):
            if service != "send_command" or validate_only:
                raise IRProError("invalid_signal", "Este emisor no permite aprender señales.")
            try:
                async with asyncio.timeout(LEARN_TIMEOUT):
                    await ir_native.send(self.hass, source, record["command"])
            except Exception as err:
                _LOGGER.debug("Infrared send failed (%s)", type(err).__name__)
                if isinstance(source, ir_tasmota.Endpoint):
                    raise IRProError("command_failed", "Tasmota no ha confirmado el envío. Comprueba el equipo antes de repetir la orden.") from None
                raise IRProError("command_failed", "No se ha podido completar la operación con el emisor.") from None
            return
        data = {"entity_id": source.entity_id, "device": record["device"], "command": record["command"]}
        if service == "learn_command":
            data["command_type"] = "ir"
        if validate_only:
            # Broadlink validates the stored code before its repeat loop. Zero
            # repetitions checks capture without sending data to the hardware.
            data["num_repeats"] = 0
        deadline = asyncio.timeout(LEARN_TIMEOUT)
        try:
            async with deadline:
                await self.hass.services.async_call("remote", service, data, blocking=True)
        except TimeoutError:
            # Broadlink also raises TimeoutError after a completed IR listen
            # without input. Only our outer deadline implies a stuck listener.
            if service == "learn_command" and not deadline.expired():
                raise IRProError("learn_failed", "No se ha capturado una señal válida. Vuelve a aprenderla.") from None
            self._cooldowns[source_id] = time.monotonic() + 35
            raise IRProError("learn_failed" if service == "learn_command" or validate_only else "command_failed", "El emisor no ha respondido a tiempo. Espera unos segundos y vuelve a intentarlo.") from None
        except Exception as err:
            # Service exceptions can contain the raw IR command.
            _LOGGER.debug("Broadlink %s failed (%s)", service, type(err).__name__)
            message = "No se ha capturado una señal válida. Vuelve a aprenderla." if validate_only else "No se ha podido completar la operación con el emisor."
            raise IRProError("learn_failed" if service == "learn_command" or validate_only else "command_failed", message) from None

    async def _receive_native(self, receiver, source_id):
        """One subscription per explicit learn operation. No test transmission."""
        try:
            async with asyncio.timeout(LEARN_TIMEOUT):
                command = await ir_native.receive(self.hass, receiver)
            source, _ = self._source(source_id)
            if ir_native.legacy(source):
                return ir_signals.PACKET + ir_signals.packet(command)
            return command
        except IRProError:
            raise
        except Exception as err:
            _LOGGER.debug("Infrared capture failed (%s)", type(err).__name__)
            raise IRProError("learn_failed", "No se ha capturado una señal válida. Vuelve a aprenderla.") from None

    @staticmethod
    def _check_frame(source, command, error):
        try:
            ir_native.check_command(source, command)
        except ValueError:
            raise IRProError(error, "Este emisor no admite el formato de la señal. Elige otro emisor.") from None

    def _lock_key(self, source_id):
        # A combined proxy has separate HA IDs for its LED and receiver.
        # Avoid learning our own sends when another remote borrows that receiver.
        endpoint = self.registry.async_get(source_id)
        if endpoint and endpoint.device_id and (endpoint.entity_id.startswith("infrared.")
                                               or endpoint.platform in ir_remotes.TUYA):
            return "infrared:" + endpoint.device_id
        return source_id

    def _operation_lock(self, source_id: str) -> asyncio.Lock:
        if self._closing:
            raise IRProError("source_unavailable", "IR Pro se está recargando.")
        lock = self._source_locks.setdefault(self._lock_key(source_id), asyncio.Lock())
        if lock.locked() or time.monotonic() < self._cooldowns.get(source_id, 0):
            raise IRProError("busy", "El emisor está ocupado. Espera a que termine la operación.")
        return lock

    @asynccontextmanager
    async def _tracked_operation(self, source_id: str):
        async with self._operation_lock(source_id):
            task = asyncio.current_task()
            self._operations.add(task)
            try:
                yield
            finally:
                self._operations.discard(task)

    async def async_learn(self, source_id: str, device_id: str, function_key: str, signal: str,
                          *, session: LearnSession | None = None, draft=None) -> dict:
        if draft is None:
            emitter, _ = self._find_device(device_id)
        else:
            if (not draft or draft["id"] != device_id or draft["revision"] != self.revision
                    or signal != "press" or len(draft["records"]) >= 128 or time.monotonic() >= draft["expires"]):
                guided.invalid()
            emitter = {"sourceId": draft["source"]}
            captures = draft["records"]
        if emitter["sourceId"] != source_id or signal not in ("press", "on", "off"):
            raise IRProError("invalid_signal", "El dispositivo y la señal no corresponden al emisor.")
        found = self.find_function(function_key)
        if found:
            if (function_key in self._presets or found[1]["id"] != device_id
                    or signal not in (("press",) if found[2]["type"] == "button" else ("on", "off"))):
                raise IRProError("invalid_signal", "La señal no corresponde a esta función.")
        else:
            try:
                UUID(function_key)
            except (ValueError, TypeError, AttributeError) as err:
                raise IRProError("invalid_signal", "La función nueva necesita un identificador válido.") from err
        receiver = self._learning_receiver(source_id)
        tx_lock = self._operation_lock(source_id)
        rx_lock = self._operation_lock(receiver.id)
        async with tx_lock, (rx_lock if rx_lock is not tx_lock else nullcontext()):
            task = asyncio.current_task()
            self._operations.add(task)
            reference = uuid4().hex
            record = {
                "source_id": source_id, "device_id": device_id, "function_key": function_key,
                "signal": signal, "device": "ir_pro_" + device_id,
                "command": "ir_pro_" + uuid4().hex, "captured": False,
                "tested": False, "verified": False,
                "created": time.time(),
            }
            try:
                session = session or LearnSession()
                session.listener = task
                try:
                    if ir_native.legacy(receiver):
                        await self._remote_call(receiver.id, "learn_command", record)
                    else:
                        record["command"] = await self._receive_native(receiver, source_id)
                except asyncio.CancelledError:
                    if not session.cancelled or self._closing:
                        raise
                    return {"cancelled": True}
                finally:
                    session.listener = None
                if session.cancelled:
                    return {"cancelled": True}
                if ir_native.legacy(receiver):
                    # Broadlink can swallow capture timeouts. Validate without transmission.
                    await self._remote_call(receiver.id, "send_command", record, validate_only=True)
                    if receiver.id != source_id:
                        code, = await guided.async_codes(self.hass, receiver, [record])
                        try:
                            record["command"] = ir_signals.PACKET + (code or "")
                            ir_signals.decode(record["command"])
                        except (ValueError, TypeError):
                            raise IRProError("learn_failed", "No se ha capturado una señal válida. Vuelve a aprenderla.") from None
                self._check_frame(self._source(source_id)[0], record["command"], "learn_failed")
                record["captured"] = True
                async with self._lock:
                    if self._learning_receiver(source_id).id != receiver.id:
                        raise IRProError("invalid_signal", "El dispositivo ha cambiado durante el aprendizaje.")
                    if draft is not None:
                        if draft.get("records") is not captures or draft["revision"] != self.revision:
                            guided.invalid()
                        captures[reference] = record
                        return {"signal_ref": reference, "learned": True, "needs_test": False}
                    current_emitter, _ = self._find_device(device_id)
                    if current_emitter["sourceId"] != source_id:
                        raise IRProError("invalid_signal", "El dispositivo ha cambiado durante el aprendizaje.")
                    records = deepcopy(self.signals)
                    records[reference] = record
                    await self._write(self.model, records, self.revision)
                    self.signals = records
                return {"signal_ref": reference, "learned": True, "needs_test": False}
            finally:
                self._operations.discard(task)

    def _record(self, reference: str) -> dict:
        if not isinstance(reference, str) or reference not in self.signals:
            raise IRProError("invalid_signal", "La señal no existe. Aprende la señal de nuevo.")
        return deepcopy(self.signals[reference])

    async def async_test_signal(self, signal_ref: str) -> dict:
        record = self._record(signal_ref)
        async with self._tracked_operation(record["source_id"]):
            await self._remote_call(record["source_id"], "send_command", record)
            async with self._lock:
                current = self._record(signal_ref)
                current["tested"] = True
                records = deepcopy(self.signals)
                records[signal_ref] = current
                await self._write(self.model, records, self.revision)
                self.signals = records
            return {"status": "sent_unconfirmed"}

    async def async_confirm_signal(self, signal_ref: str) -> dict:
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            record = self._record(signal_ref)
            if not record.get("tested"):
                raise IRProError("invalid_signal", "Prueba primero la señal y confirma que el aparato ha respondido.")
            record["verified"] = True
            records = deepcopy(self.signals)
            records[signal_ref] = record
            await self._write(self.model, records, self.revision)
            self.signals = records
            self._notify()
            return {"verified": True}

    def _guide_record(self, ref, source_id, device_id):
        record = self._record(ref)
        if (record["device_id"] != device_id or record["source_id"] != source_id
                or record["signal"] != "press" or not record.get("captured")):
            raise IRProError("invalid_signal", "La señal no corresponde a esta función.")
        return record

    async def async_setup_status(self, device_id):
        """Compare planned keys with actual HA registrations. Never send IR."""
        emitter, device = self._find_device(device_id)
        online = self._source_available(emitter["sourceId"])
        keys = {fn["key"]: fn["type"] for fn in device["functions"]}
        keys.update({key: "button" for key, row in self._presets.items() if row["device_id"] == device_id})
        registered = disabled = ready = inactive = 0
        for key, kind in keys.items():
            entity_id = self.registry.async_get_entity_id(kind, DOMAIN, key)
            row = self.registry.async_get(entity_id) if entity_id else None
            if (not row or row.platform != DOMAIN or row.config_entry_id != self.entry.entry_id
                    or row.unique_id != key):
                continue
            registered += 1
            if row.disabled_by:
                disabled += 1
                continue
            if key not in self._presets and not mode_allows(device.get("studio", {}), key):
                inactive += 1
                continue
            state = self.hass.states.get(entity_id)
            if (online and state is not None and state.state != "unavailable"
                    and (key in self._presets or self.function_available(key))):
                ready += 1
        return dict(total=len(keys), registered=registered, disabled=disabled, ready=ready,
                    **({"inactive": inactive} if inactive else {}))

    async def async_setup_remote(self, draft, msg):
        """Plan or atomically add one device, never reconfigure a saved device."""
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            if type(msg.get("expected_revision")) is not int or msg["expected_revision"] != self.revision:
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            device_id = msg["device_id"]
            try:
                UUID(device_id)
            except (TypeError, ValueError, AttributeError):
                guided.invalid()
            if any(d["id"] == device_id for e in self.model["emitters"] for d in e["devices"]):
                guided.invalid()
            if msg["operation"] == "plan":
                name, icon = msg.get("name"), msg.get("icon")
                if not isinstance(name, str) or not 1 <= len(name.strip()) <= 70 or icon not in ("air-vent", "wind"):
                    guided.invalid()
                config, plan = setup_guide.plan_for(msg.get("config"))
                emitter = next((e for e in self.model["emitters"] if e["id"] == msg.get("emitter_id")), None)
                if not emitter:
                    guided.invalid()
                self._learning_receiver(emitter["sourceId"])
                draft.clear()
                draft.update(id=device_id, name=name.strip(), icon=icon, emitter=emitter["id"],
                             source=emitter["sourceId"], config=config, plan=plan, revision=self.revision,
                             records={}, expires=time.monotonic() + 3600)
                return {"plan": plan}
            if (not draft or draft["id"] != device_id or draft["revision"] != self.revision
                    or time.monotonic() >= draft["expires"] or msg["operation"] not in ("review", "apply")):
                guided.invalid()
            refs = msg.get("refs")
            guided.validate_refs(refs, draft["plan"])
            if any(r is not None and r not in draft["records"] for r in refs):
                guided.invalid()
            source, _ = self._source(draft["source"])
            language = normalize_language(msg.get("language"))
            captured = [draft["records"][ref] if ref is not None else None for ref in refs]
            profile, extras = await setup_guide.inspect(self.hass, source, draft["config"], draft["plan"], refs, captured)
            if not draft or self._closing:
                guided.invalid()
            self._refresh_entity_ids()
            model = deepcopy(self.model)
            emitter = next(e for e in model["emitters"] if e["id"] == draft["emitter"])
            target = setup_guide.make_device(draft, emitter, profile, extras, language)
            emitter["devices"].append(target)
            records = dict(self.signals)
            records.update((ref, draft["records"][ref]) for ref in target["studio"]["guide"]["refs"] if ref)
            for fn in target["functions"]:
                for side, ref in fn["signal_refs"].items():
                    # The draft receiver captures neutral samples. Bind each to
                    # the server-planned side only when building the candidate.
                    records[ref] = dict(draft["records"][ref], function_key=fn["key"], signal=side)
            # Only a server-built device can pass through the loading path.
            candidate, notices = validate_model(model, self.model, set(), records,
                                                 set(self.registry.entities), loading=True)
            device = next(d for e in candidate["emitters"] for d in e["devices"] if d["id"] == device_id)
            emitter["devices"][-1] = device
            if msg["operation"] == "review":
                draft["review"] = (tuple(refs), profile, extras, language)
                return setup_guide.preview(emitter, device, language, extras, profile["blocked"])
            if (draft.get("review") != (tuple(refs), profile, extras, language)
                    or msg.get("protocol") != profile["protocol"]):
                raise IRProError("invalid_signal", "No se ha capturado una señal válida. Vuelve a aprenderla.")
            revision = self.revision + 1
            await self._write(model, records, revision)
            self.model, self.signals, self.revision = model, records, revision
            draft.clear()
            await self.async_sync_entities()
            return self.envelope(notices)

    async def async_guided(self, device_id, expected_revision, operation, config=None, refs=None,
                           protocol=None, language="en"):
        """Plan, inspect, then explicitly commit. None of these operations transmits IR."""
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            if type(expected_revision) is not int or expected_revision != self.revision:
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            emitter, device = self._find_device(device_id)
            studio = device.get("studio")
            if not studio or studio["type"] != "stateful":
                raise IRProError("invalid_model", "Este dispositivo no es un mando con estados.")
            source_id = emitter["sourceId"]
            fields = active_controlled_fields(studio, True)
            if operation == "limits":
                limits = guided.validate_limits(config.get("limits") if isinstance(config, dict) else None)
                model = deepcopy(self.model)
                target = next(d for e in model["emitters"] for d in e["devices"] if d["id"] == device_id)
                target["studio"]["limits"] = limits
                guided.apply_limits(target["studio"])
                await self._write(model, self.signals, self.revision + 1)
                self.model, self.revision = model, self.revision + 1
                await self.async_sync_entities()
                return self.envelope()
            if ("calibration" in studio.get("guide", {}) and operation not in ("disable", "enable")):
                guided.invalid()
            if operation in ("disable", "enable"):
                profile = deepcopy(studio.get("guide"))
                if not profile:
                    guided.invalid()
                profile["enabled"] = operation == "enable"
            else:
                config = guided.options(config)
                plan = guided.build_plan(config, fields)
                if operation == "plan":
                    self._learning_receiver(source_id)
                    return {"plan": plan}
                if operation not in ("review", "apply"):
                    guided.invalid()
                guided.validate_refs(refs, plan)
                previous = studio.get("guide")
                if previous and None in refs:
                    # Preserve a previously validated sample only in the same slot
                    # of an identical plan. Do not mix different calibrations.
                    if (previous["config"] == config and previous["fields"] == fields
                            and len(previous["refs"]) == len(plan)):
                        refs = [new or old for new, old in zip(refs, previous["refs"], strict=True)]
                        guided.validate_refs(refs, plan)
                    elif previous["refs"]:
                        if operation == "review":
                            return {"canApply": False}
                        guided.invalid()
                records = [self._guide_record(ref, source_id, device_id) if ref else None for ref in refs]
                source, _ = self._source(source_id)
                result = await guided.analyze(self.hass, source, config, fields, records)
                if operation == "review":
                    return result
                if protocol != result["protocol"]:
                    raise IRProError("invalid_signal", "No se ha capturado una señal válida. Vuelve a aprenderla.")
                profile = guided.make_profile(config, fields, refs, result)
            candidate = deepcopy(self.model)
            target = next(d for e in candidate["emitters"] for d in e["devices"] if d["id"] == device_id)
            if operation == "apply":
                guided.configure_folders(target, profile, normalize_language(language))
            # Validate proposed folder changes through the normal registry and
            # identity checks. Only the server can attach the analyzed profile.
            model, notices = validate_model(candidate, self.model, {item["id"] for item in self.catalog()},
                                            self.signals, set(self.registry.entities))
            updated = next(d for e in model["emitters"] for d in e["devices"] if d["id"] == device_id)
            updated["studio"]["guide"] = guided.restore_profile(profile)
            if operation == "apply":
                updated["studio"]["limits"] = deepcopy(config["limits"])
                guided.apply_limits(updated["studio"])
            if operation == "enable" and not guided.active(updated["studio"], fields):
                raise IRProError("invalid_model", "Los ajustes combinados del mando han cambiado. Recarga antes de enviarlos.")
            revision = self.revision + 1
            await self._write(model, self.signals, revision)
            self.model, self.revision = model, revision
            await self.async_sync_entities()
            return self.envelope(notices)

    async def async_send_state(self, device_id: str, state: dict, controlled_fields: list[str] | None = None,
                               *, action=None, expected_revision=None) -> dict:
        """Route a deliberate panel action or replay a manually learned state."""
        if not isinstance(state, dict) or type(state.get("power")) is not bool:
            raise IRProError("invalid_model", "El estado del mando no es válido.")
        _, device = self._find_device(device_id)
        studio = device.get("studio")
        if not studio or studio["type"] != "stateful":
            raise IRProError("invalid_model", "Este dispositivo no es un mando con estados.")
        fields = active_controlled_fields(studio, state["power"])
        if controlled_fields is not None and validate_controlled_fields(controlled_fields) != fields:
            raise IRProError("invalid_model", "Los ajustes combinados del mando han cambiado. Recarga antes de enviarlos.")
        key = scoped_configuration_key(state, fields, extended=bool(studio.get("limits")))
        enabled = guided.active(studio, active_controlled_fields(studio, True))
        if action is not None and not enabled:
            raise IRProError("invalid_model", "Los ajustes combinados del mando han cambiado. Recarga antes de enviarlos.")
        if enabled and action is not None:
            if (type(expected_revision) is not int or expected_revision != self.revision
                    or state != studio["state"]):
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            command = guided.resolve(studio["guide"], studio["state"], action, studio["limits"])
            if command:
                emitter, _ = self._find_device(device_id)
                source = emitter["sourceId"]
                record = (self._guide_record(command["ref"], source, device_id) if "ref" in command
                          else {"device": "ir_pro_" + device_id, "command": command["command"]})
                async with self._tracked_operation(source):
                    await self._remote_call(source, "send_command", record)
                return {"status": "sent_unconfirmed", **self.envelope()}
        matches = [item for item in studio["savedStates"] if record_fields(item) == fields and record_configuration_key(item) == key]
        # Legacy callers replay the power-key state, never an adjustment.
        intent = "adjust" if enabled and action not in (None, "on", "off") else "on"
        matches = [item for item in matches if item.get("intent", "on") == intent]
        explicit = [item for item in matches if "controlled_fields" in item]
        matches = explicit or matches
        if len(matches) > 1:
            raise IRProError("ambiguous_state", "Hay varias capturas para estos ajustes. Conserva una sola antes de enviar el estado.")
        record = matches[0] if matches else None
        if not record:
            if enabled and action is not None:
                return {"status": "unlearned", **self.envelope()}
            raise IRProError("invalid_signal", "Este estado no tiene una señal aprendida. Aprende primero este estado del mando original.")
        result = await self.async_press(record["id"], _expected_state=key)
        return {**result, **self.envelope()}

    async def async_delete_saved_states(self, device_id: str, expected_revision: int) -> dict:
        """Atomically forget only this remote's complete-state recordings."""
        async with self._lock:
            if self._closing:
                raise IRProError("source_unavailable", "IR Pro se está recargando.")
            if type(expected_revision) is not int or expected_revision != self.revision:
                raise IRProError("revision_conflict", "La configuración ha cambiado en otra ventana. Recarga antes de guardar.")
            _, original = self._find_device(device_id)
            if original.get("studio", {}).get("type") != "stateful":
                raise IRProError("invalid_model", "Este dispositivo no es un mando con estados.")
            removed = {item["id"] for item in original["studio"]["savedStates"]}
            if not removed:
                # A previous committed deletion may still need registry cleanup.
                await self.async_sync_entities()
                return self.envelope()
            model = deepcopy(self.model)
            for emitter in model["emitters"]:
                for device in emitter["devices"]:
                    if device["id"] != device_id:
                        continue
                    device["studio"]["savedStates"] = []
                    device["functions"] = [function for function in device["functions"] if function["key"] not in removed]
                    for row in device["layout"]["rows"]:
                        row["cells"] = [None if key in removed else key for key in row["cells"]]
            referenced = {ref for emitter in model["emitters"] for device in emitter["devices"] for function in device["functions"] for ref in function["signal_refs"].values()}
            referenced.update(ref for e in model["emitters"] for d in e["devices"]
                              for ref in d.get("studio", {}).get("guide", {}).get("refs", []))
            records = {ref: deepcopy(record) for ref, record in self.signals.items() if ref in referenced or record["function_key"] not in removed}
            revision = self.revision + 1
            await self._write(model, records, revision)
            self.model, self.signals, self.revision = model, records, revision
            await self.async_sync_entities()
            return self.envelope()

    async def _press_preset(self, emitter, device, preset):
        """Only explicit toggle buttons may change power on toggle-only units."""
        studio, settings = device["studio"], preset["settings"]
        if preset.get("intent") == "adjust":
            settings = {**settings, "power": studio["state"]["power"]}
            action = "adjust"
        elif preset.get("intent") == "toggle":
            settings = {"power": not studio["state"]["power"]}
            action = "on" if settings["power"] else "off"
        else:
            action = "on" if settings["power"] else "off"
        if not presets.active(studio):
            raise IRProError("invalid_signal", "La función ya no está disponible.")
        target_state = {**studio["state"], **settings}
        if action == "adjust":
            target_state["power"] = True  # encode the adjustment, never a power key
        command = guided.resolve(studio["guide"], target_state, action, studio["limits"])
        if not command:
            raise IRProError("invalid_signal", "La función ya no está disponible.")
        source, device_id = emitter["sourceId"], device["id"]
        record = (self._guide_record(command["ref"], source, device_id) if "ref" in command
                  else {"device": "ir_pro_" + device_id, "command": command["command"]})
        await self._remote_call(source, "send_command", record)
        async with self._lock:
            # The guide or device may have been changed during transmission.
            current = self.find_function(preset["key"])
            if (current and current[0]["sourceId"] == source
                    and current[1]["studio"].get("guide") == studio["guide"]):
                model = deepcopy(self.model)
                target = next(d for e in model["emitters"] for d in e["devices"] if d["id"] == device_id)
                # Another operation may have changed power during the send.
                if preset.get("intent") == "adjust":
                    settings = {k: v for k, v in settings.items() if k != "power"}
                target["studio"]["state"].update(settings)
                await self._write(model, self.signals, self.revision + 1)
                self.model, self.revision = model, self.revision + 1
                self._notify()
        return {"status": "sent_unconfirmed", "on": None}

    async def async_press(self, function_key: str, desired: bool | None = None, *, _expected_state: tuple | None = None) -> dict:
        if desired is not None and type(desired) is not bool:
            raise IRProError("invalid_model", "El estado del botón de doble acción no es válido.")
        found = self.find_function(function_key)
        if not found or not self.function_available(function_key):
            raise IRProError("invalid_signal", "La función no está disponible o necesita aprender sus señales.")
        emitter, _, function = found
        async with self._tracked_operation(emitter["sourceId"]):
            # Re-read after acquiring the lock; a save may have deleted it.
            found = self.find_function(function_key)
            if not found or not self.function_available(function_key):
                raise IRProError("invalid_signal", "La función ya no está disponible.")
            emitter, device, function = found
            if function_key in self._presets:
                return await self._press_preset(emitter, device, function)
            state_record = next((item for item in device.get("studio", {}).get("savedStates", []) if item["id"] == function_key), None)
            if _expected_state is not None and (not state_record or record_configuration_key(state_record) != _expected_state or active_controlled_fields(device.get("studio", {}), state_record["settings"].get("power", device["studio"]["state"]["power"])) != list(_expected_state[0])):
                raise IRProError("invalid_signal", "El estado guardado ha cambiado. Recarga el mando antes de enviarlo.")
            next_state = (not function.get("on")) if desired is None else desired
            signal = "press" if function["type"] == "button" else ("on" if next_state else "off")
            record = self._record(function["signal_refs"][signal])
            sent_settings = deepcopy(state_record["settings"]) if state_record else None
            if _expected_state is not None:
                # Scoped matching marks irrelevant dry/fan temperatures as None.
                # Replaying a match must not overwrite those prepared settings.
                sent_settings = {field: value for field, value in zip(_expected_state[0], _expected_state[1:]) if value is not None}
            sent_effect = deepcopy(function.get("state_effect"))
            owner = independent_action_owner(device.get("studio", {}), function_key) if sent_effect else None
            sent_owner = (owner[0]["id"], owner[1].get("action_index")) if owner and owner[0].get("type") == "dual" else None
            sent_learned_owner = learned_action_signature(learned_action_owner(device.get("studio", {}), function_key))
            sent_device_id, sent_source_id = device["id"], emitter["sourceId"]
            await self._remote_call(emitter["sourceId"], "send_command", record)
            async with self._lock:
                current = self.find_function(function_key)
                if current and (current[2]["type"] == "switch" or state_record or sent_effect or sent_learned_owner):
                    model = deepcopy(self.model)
                    state_updated = False
                    for e in model["emitters"]:
                        for d in e["devices"]:
                            for f in d["functions"]:
                                if f["key"] == function_key:
                                    if f["type"] == "switch":
                                        f["on"] = bool(next_state)
                                    if sent_effect and f.get("state_effect") == sent_effect and d["id"] == sent_device_id and e["sourceId"] == sent_source_id and d.get("studio", {}).get("type") == "stateful":
                                        d["studio"]["state"].update(apply_state_effect(d["studio"]["state"], sent_effect, d["studio"].get("limits")))
                                        owner = independent_action_owner(d["studio"], function_key)
                                        if owner and sent_owner == (owner[0]["id"], owner[1].get("action_index")) and owner[0].get("type") == "dual" and type(owner[1].get("action_index")) is int and owner[1]["action_index"] in (0, 1):
                                            owner[0]["activeSide"] = 1 - owner[1]["action_index"]
                                        state_updated = True
                                    if sent_learned_owner and f["type"] == "button" and not f.get("state_effect") and d["id"] == sent_device_id and e["sourceId"] == sent_source_id and f["signal_refs"].get("press") == function["signal_refs"].get("press"):
                                        learned_owner = learned_action_owner(d.get("studio", {}), function_key)
                                        if learned_action_signature(learned_owner) == sent_learned_owner:
                                            learned_owner[0]["activeSide"] = 1 - learned_owner[1]["action_index"]
                                            state_updated = True
                            current_record = next((item for item in d.get("studio", {}).get("savedStates", []) if item["id"] == function_key), None)
                            if current_record and sent_settings is not None and d["id"] == sent_device_id and e["sourceId"] == sent_source_id and record_configuration_key(current_record) == record_configuration_key(state_record):
                                d["studio"]["state"].update(sent_settings)
                                state_updated = True
                    revision = self.revision + 1 if state_updated else self.revision
                    await self._write(model, self.signals, revision)
                    self.model, self.revision = model, revision
                self._notify()
            result = {"status": "sent_unconfirmed", "on": bool(next_state) if function["type"] == "switch" else None}
            return {**result, **self.envelope()} if sent_effect or sent_learned_owner else result

    async def async_register_platform(self, kind: str, add_entities: Callable, factory: Callable) -> None:
        # Platform setup can run concurrently with other platforms and saves.
        async with self._lock:
            self._platforms[kind] = (add_entities, factory)
            await self.async_sync_entities()

    def device_fields(self, emitter, device) -> dict:
        """Use the same localized metadata for the registry and its entities."""
        language = normalize_language(getattr(getattr(self.hass, "config", None), "language", "en"))
        fields = {
            "identifiers": {(DOMAIN, device["id"])}, "name": device["name"],
            "manufacturer": "IR Pro", "model": "Mando virtual" if language == "es" else "Virtual remote",
        }
        source = ir_native.resolve(self.hass, emitter["sourceId"])
        if source and source.device_id:
            fields["via_device_id"] = source.device_id
        return fields

    async def async_sync_entities(self) -> None:
        """Reconcile only our own entities and virtual devices using public APIs."""
        async with self._entity_lock:
            await self._async_sync_entities()

    async def _async_sync_entities(self) -> None:
        desired = {f["key"]: f for e in self.model["emitters"] for d in e["devices"] for f in d["functions"]}
        # Derived buttons never enter the editor model or its manual capture limits.
        language = normalize_language(getattr(getattr(self.hass, "config", None), "language", "en"))
        generated, counts = {}, {}
        entries = list(er.async_entries_for_config_entry(self.registry, self.entry.entry_id))
        registered = {row.unique_id: row.entity_id for row in entries
                      if row.platform == DOMAIN and row.unique_id.startswith("preset:")}
        reserved = set(self.registry.entities) | {f["entity"] for f in desired.values()}
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                for button in presets.buttons(emitter, device, language, registered):
                    key = button["key"]
                    if key not in registered and key not in self._entities:
                        stem, suffix = button["entity"], 2
                        while button["entity"] in reserved:
                            button["entity"] = f"{stem}_{suffix}"
                            suffix += 1
                        reserved.add(button["entity"])
                    generated[key] = button
                    counts[device["id"]] = counts.get(device["id"], 0) + 1
        self._presets, self._preset_counts = generated, counts
        desired.update(generated)
        for key in list(self._entities):
            if key not in desired:
                entity = self._entities.pop(key)
                if entity.hass is not None:
                    await entity.async_remove()
        guided_devices = {d["id"] for e in self.model["emitters"] for d in e["devices"]
                          if d.get("studio", {}).get("guide")}
        for entity in entries:
            if entity.platform == DOMAIN and entity.unique_id not in desired:
                # Reserve the original HA ID if a profile is paused or narrowed.
                if entity.unique_id.startswith("preset:") and entity.unique_id.split(":")[1] in guided_devices:
                    continue
                self.registry.async_remove(entity.entity_id)
        device_registry = dr.async_get(self.hass)
        wanted_devices = {d["id"] for e in self.model["emitters"] for d in e["devices"]}
        for device in list(dr.async_entries_for_config_entry(device_registry, self.entry.entry_id)):
            ours = [identifier for domain, identifier in device.identifiers if domain == DOMAIN]
            if ours and not any(identity in wanted_devices for identity in ours):
                if not any(entity.device_id == device.id and entity.platform != DOMAIN for entity in self.registry.entities.values()):
                    device_registry.async_remove_device(device.id)
        for emitter in self.model["emitters"]:
            for device in emitter["devices"]:
                device_registry.async_get_or_create(
                    config_entry_id=self.entry.entry_id, **self.device_fields(emitter, device),
                )
        for kind, (add_entities, factory) in self._platforms.items():
            pending = (key for key, fn in desired.items() if key not in self._entities and fn["type"] == kind)
            for keys in batched(pending, _ENTITY_BATCH_SIZE):
                if self._closing:
                    return
                batch = {key: factory(self, key) for key in keys}
                self._entities.update(batch)
                add_entities(list(batch.values()))
                if len(keys) == _ENTITY_BATCH_SIZE:
                    await asyncio.sleep(0)
        self._notify()

    async def async_unload(self) -> None:
        self._closing = True
        if self._pending_refresh is not None:
            self._pending_refresh.cancel()
            self._pending_refresh = None
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        for task in tuple(self._operations):
            task.cancel()
        if self._operations:
            await asyncio.gather(*tuple(self._operations), return_exceptions=True)
        # A metadata save already writing to Store completes before a new manager
        # can load the same key after config-entry reload.
        async with self._lock:
            pass
        self._listeners.clear()
        self._preset_listeners.clear()
