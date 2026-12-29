"""Guided learning and LG2 regression tests. No network or physical devices."""

import asyncio
from base64 import b64decode, b64encode
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import threading
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch
import unittest
from uuid import uuid4

from tests.ha_fakes import FakeHass, fake_ha_modules
from tests.helpers import DEVICE, FUNCTION, REF, SOURCE, backend_module, get_function, signal_fixture
from tests.test_controlled_states import scoped_fixture
from tests.test_studio import get_studio, settings

guide = backend_module("guided")
lg = backend_module("protocol_lg")
error = backend_module("errors").IRProError


def options(**kwargs):
    config = dict(mode="cool", split=False, count=5, automatic=True,
                  positions=6, continuous=True, stop=True, toggle=False)
    config["limits"] = {mode: dict(low=16, high=30, step=0 if mode in ("fan", "dry") else 1)
                        for mode in lg.MODES}
    return guide.options({**config, **kwargs})


# Independently specified vectors, including a return to the same target as step one.
WORDS = (0x8800909, 0x8808A02, 0x8808901, 0x880899A, 0x8808945, 0x8808956,
         0x8813048, 0x8813059, 0x881306A, 0x881307B, 0x881308C, 0x881309D,
         0x8813149, 0x881315A, 0x88C0051)


class ProtocolTests(unittest.TestCase):
    def test_roundtrip_reject_other_packets_and_invalid_checksum(self):
        for word in WORDS:
            self.assertEqual(lg.decode(lg.encode(word)), word)
            self.assertIsNone(lg.decode(lg.encode(word ^ 1)))
        packet = bytearray(b64decode(lg.encode(WORDS[0])))
        for index, value in [(0, 0xb1), (1, 1), (2, 33), (4, 33), (8, 2), (9, 32), (67, 1)]:
            changed = packet[:]
            changed[index] = value
            self.assertIsNone(lg.decode(b64encode(changed).decode()))
        for invalid in ("a" * 91, None, [lg.encode(WORDS[0])], "!" * 92, "é" * 92):
            self.assertIsNone(lg.decode(invalid))

    def test_exact_intent_mode_and_checksum(self):
        s = settings(temperature=24)
        self.assertEqual(lg.climate_word(s, "on", options()), 0x880492F)
        self.assertEqual(lg.climate_word(s, "adjust", options()), 0x880C927)
        self.assertIsNone(lg.climate_word(s, "off", options()))
        self.assertIsNone(lg.climate_word(settings(power=False), "adjust", options()))
        self.assertIsNone(lg.climate_word(settings(temperature=14), "on", options()))
        for mode in lg.MODES:
            for temperature in range(16, 31):
                for fan in (*lg.FAN_VALUES, "auto"):
                    state = settings(mode=mode, temperature=temperature, fan=fan)
                    for action in ("on", "adjust"):
                        word = lg.climate_word(state, action, options())
                        self.assertEqual(lg.decode(lg.encode(word)), word)
                        self.assertEqual(bool(word & (1 << 15)), action == "adjust")

    def test_dynamic_plan_limits_and_independent_controls(self):
        plan = guide.build_plan(options(), guide.CLIMATE)
        self.assertEqual(len(plan), 15)
        self.assertEqual(plan[0]["state"], plan[2]["state"])
        self.assertNotIn("swing", plan[0]["state"])
        self.assertEqual(plan[6]["state"], {"swing": "position_1"})
        self.assertEqual(plan[-1]["state"], {"power": False})
        small = options(mode="dry", count=1, automatic=False, positions=0, toggle=True)
        self.assertEqual([s["action"] for s in guide.build_plan(small, guide.CLIMATE)], ["on", "swing", "swing", "off"])
        small["mode"] = "heat"
        small["limits"]["heat"] = {"low": 14, "high": 22, "step": .5}
        plan = guide.build_plan(guide.options(small), guide.CLIMATE)
        self.assertEqual([step["state"]["temperature"] for step in plan[:3]], [21.5, 22, 21.5])
        with self.assertRaises(error):
            guide.build_plan(small, ["power", "mode", "temperature"])
        for bad in (dict(mode="other"), dict(positions=7), dict(count=True), dict(count=0), dict(limits={}), dict(toggle=True)):
            with self.assertRaises(error):
                options(**bad)


class GuidedTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with fake_ha_modules():
            cls.manager_class = backend_module("manager").IRProManager

    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(path=lambda *parts: str(Path(self.temp.name, *parts)))
        self.hass.async_add_executor_job = asyncio.to_thread
        identifier = self.hass.er.async_get(SOURCE).unique_id
        self.path = Path(self.temp.name, ".storage", f"broadlink_remote_{identifier}_codes")
        self.path.parent.mkdir()
        self.manager = self.manager_class(self.hass, SimpleNamespace(entry_id="entry"))
        model = scoped_fixture()
        self.manager.signals[REF] = signal_fixture(captured=True)
        get_function(model)["signal_refs"] = {"press": REF}
        await self.manager.async_save_model(model, 0)
        self.initial = deepcopy(self.manager.model)
        self.refs = []
        self.codes = {}
        for word in WORDS:
            signal = await self.manager.async_learn(SOURCE, DEVICE, str(uuid4()), "press")
            self.refs.append(signal["signal_ref"])
            record = self.manager.signals[self.refs[-1]]
            self.codes[record["command"]] = lg.encode(word)
        self.path.write_text(json.dumps({"data": {record["device"]: self.codes}}), encoding="utf-8")
        self.hass.services.calls.clear()

    async def run_guide(self, operation, protocol=None):
        return await self.manager.async_guided(DEVICE, 1, operation, options(), self.refs, protocol, "es")

    async def test_skip_missing_step_and_preserve_existing_profile(self):
        skipped = self.refs[:]
        skipped[1] = None
        result = await self.manager.async_guided(DEVICE, 1, "review", options(), skipped)
        self.assertEqual(result["skipped"], [2])
        self.assertEqual(result["protocol"], "manual")
        self.assertIn(2, result["blocked"])
        await self.run_guide("apply", "lg2")
        before = deepcopy(self.manager.model)
        result = await self.manager.async_guided(DEVICE, 2, "review", options(), skipped)
        self.assertEqual(result["protocol"], "lg2")
        repeated = skipped[:]
        repeated[0] = self.refs[1]
        with self.assertRaises(error):
            await self.manager.async_guided(DEVICE, 2, "review", options(), repeated)
        changed = options(mode="heat")
        result = await self.manager.async_guided(DEVICE, 2, "review", changed, skipped)
        self.assertFalse(result["canApply"])
        with self.assertRaises(error):
            await self.manager.async_guided(DEVICE, 2, "apply", changed, skipped, "manual")
        self.assertEqual(self.manager.model, before)
        self.assertFalse(self.hass.services.calls)

    async def test_native_reads_are_off_loop_and_never_lose_private_snapshots(self):
        source = self.hass.er.async_get(SOURCE)
        native = self.manager.signals[self.refs[0]]
        snapshot = {"command": "b64:" + lg.encode(WORDS[1])}
        records = [native, snapshot]
        main_thread = threading.get_ident()
        reader = guide.read_codes

        def verify_worker(path, rows):
            self.assertNotEqual(main_thread, threading.get_ident())
            self.assertEqual(Path(path), self.path)
            return reader(path, rows)

        with patch.object(guide, "read_codes", verify_worker):
            self.assertEqual(await guide.async_codes(self.hass, source, records),
                             [lg.encode(WORDS[0]), lg.encode(WORDS[1])])
        valid = json.loads(self.path.read_bytes())
        for metadata in ({"version": 1, "key": self.path.name}, {"version": 2}, {"key": "other"}):
            self.path.write_text(json.dumps({**valid, **metadata}), encoding="utf-8")
            expected = lg.encode(WORDS[0]) if metadata.get("version") == 1 else None
            self.assertEqual(await guide.async_codes(self.hass, source, records), [expected, lg.encode(WORDS[1])])
        unexpected = {"data": {native["device"]: {native["command"]: [lg.encode(WORDS[0])]}}}
        for content in (b"\xff", b"{", b"[]", b'{"data":[]}', json.dumps(unexpected).encode()):
            self.path.write_bytes(content)
            self.assertEqual(await guide.async_codes(self.hass, source, records), [None, lg.encode(WORDS[1])])
            self.assertEqual(self.path.read_bytes(), content)
        with patch.object(self.hass.config, "path", side_effect=AssertionError("unexpected path access")):
            for identifier in ("../../other", "0" * 13, None):
                self.assertEqual(await guide.async_codes(self.hass, SimpleNamespace(unique_id=identifier), records),
                                 [None, lg.encode(WORDS[1])])
            self.assertEqual(await guide.async_codes(self.hass, source, [snapshot]), [lg.encode(WORDS[1])])
        self.assertFalse(self.hass.services.calls)

    async def send(self, state, action):
        model = deepcopy(self.manager.model)
        get_studio(model)["state"] = state
        await self.manager.async_save_model(model, self.manager.revision)
        return await self.manager.async_send_state(DEVICE, state, action=action, expected_revision=self.manager.revision)

    def register_buttons(self, batch):
        """Create registry rows synchronously like an HA platform after setup."""
        for button in batch:
            if self.hass.er.async_get_entity_id("button", "ir_pro", button.key):
                continue
            entity = button.entity_id
            self.assertNotIn(entity, self.hass.er.entities)
            self.hass.er.entities[entity] = SimpleNamespace(
                id=uuid4().hex, entity_id=entity, unique_id=button.key, disabled_by=None, device_id=None,
                config_entry_id="entry", platform="ir_pro", domain="button",
            )

    @staticmethod
    def make_button(manager, key):
        return SimpleNamespace(key=key, entity_id=manager.find_function(key)[2]["entity"], hass=None)

    async def install_buttons(self):
        self.hass.config.language = "es"
        await self.manager.async_register_platform("button", self.register_buttons, self.make_button)
        return (await self.manager.async_state_entities(DEVICE))["rows"]

    async def test_automation_buttons_cover_every_combination_without_duplicate_recordings(self):
        self.assertEqual(await self.install_buttons(), [])
        result = await self.run_guide("apply", "lg2")
        studio = get_studio(result["model"])
        self.assertEqual(studio["guide"]["generatedCount"], 282)
        rows = (await self.manager.async_state_entities(DEVICE))["rows"]
        self.assertEqual(len(rows), 282)
        self.assertEqual(len({r["entity"] for r in rows}), 282)
        self.assertEqual(sum(not row["settings"]["power"] for row in rows), 1)
        self.assertEqual(len(studio["savedStates"]), 1)
        self.assertEqual(len(result["model"]["emitters"][0]["devices"][0]["functions"]), 9)
        self.assertEqual(get_function(result["model"]), get_function(self.initial))
        self.assertNotIn("preset:", json.dumps(self.hass.storage))
        self.assertNotIn("preset:", json.dumps(result))
        expected = set()
        for mode in ("heat", "cool", "auto", "fan", "dry"):
            for fan in (*lg.FAN_VALUES, "auto"):
                for target in ((None,) if mode in ("dry", "fan") else range(16, 31)):
                    expected.add((mode, fan, target))
        actual = {(s["mode"], s["fan"], s.get("temperature"))
                  for row in rows if (s := row["settings"])["power"]}
        self.assertEqual(actual, expected - {("heat", "high", 22)})
        self.assertEqual(self.hass.services.calls, [])
        self.assertFalse(any("command" in r or "ref" in r for r in rows))
        await self.manager.async_press(FUNCTION)
        self.assertEqual(self.hass.services.calls[-1][2]["command"], self.manager.signals[REF]["command"])

    async def test_absolute_targets_then_dry_and_off_leave_independent_settings_intact(self):
        await self.run_guide("apply", "lg2")
        rows = await self.install_buttons()
        def state():
            return get_studio(self.manager.model)["state"]
        for index, (suffix, word) in enumerate((
            ("encendido_calor_26_c_ventilador_3", 0x8804B21),
            ("encendido_calor_28_c_ventilador_3", 0x8804D23),
            ("encendido_deshumidificar_ventilador_automatico", 0x8801056),
            ("apagado", lg.OFF),
        ), 1):
            row = next(r for r in rows if r["entity"].endswith("_" + suffix))
            before = deepcopy(state())
            await self.manager.async_press(row["id"])
            self.assertEqual(state(), {**before, **row["settings"]})
            self.assertEqual(len(self.hass.services.calls), index)
            command = self.hass.services.calls[-1][2]["command"]
            sent = lg.decode(command[4:]) if command.startswith("b64:") else lg.decode(self.codes[command])
            self.assertEqual(sent, word)
        self.assertEqual(state(), settings(power=False, mode="dry", temperature=28, fan="auto", swing="position_6"))
        self.assertEqual(get_studio(self.hass.saved[-1]["model"])["state"], state())

    async def test_automation_reconciliation_preserves_renames_and_disallows_stale_actions(self):
        await self.run_guide("apply", "lg2")
        rows = await self.install_buttons()
        row = next(r for r in rows if r["entity"].endswith("calor_26_c_ventilador_3"))
        self.hass.er.async_update_entity(row["entity"], new_entity_id="button.custom_target")
        self.manager = self.manager_class(self.hass, self.manager.entry)
        await self.manager.async_load()
        reloaded = await self.install_buttons()
        self.assertIn({**row, "entity": "button.custom_target"}, reloaded)
        self.assertEqual(len(reloaded), len(rows))
        config = options()
        config["limits"]["heat"]["high"] = 25
        await self.manager.async_guided(DEVICE, self.manager.revision, "limits", config)
        self.assertEqual(len(await self.install_buttons()), 252)
        self.assertFalse(self.manager.function_available(row["id"]))
        with self.assertRaises(error):
            await self.manager.async_press(row["id"])
        await self.manager.async_guided(DEVICE, self.manager.revision, "disable")
        self.assertEqual(await self.install_buttons(), [])
        await self.manager.async_guided(DEVICE, self.manager.revision, "limits", options())
        await self.manager.async_guided(DEVICE, self.manager.revision, "enable")
        self.assertEqual(await self.install_buttons(), reloaded)
        model = deepcopy(self.manager.model)
        get_studio(model)["rows"][1]["cells"][1]["sendMode"] = "independent"
        await self.manager.async_save_model(model, self.manager.revision)
        self.assertEqual(await self.install_buttons(), [])
        self.assertEqual(self.hass.services.calls, [])
        model["emitters"][0]["devices"] = []
        await self.manager.async_save_model(model, self.manager.revision)
        self.assertFalse(any(e.platform == "ir_pro" for e in self.hass.er.entities.values()))

    async def test_generated_button_response_failure_does_not_change_the_display(self):
        await self.run_guide("apply", "lg2")
        row = (await self.install_buttons())[1]
        original = deepcopy(self.manager.model)
        async def fail(*args):
            raise OSError("fake failure")
        self.hass.services.hook = fail
        with self.assertRaises(error):
            await self.manager.async_press(row["id"])
        self.assertEqual(self.manager.model, original)
        self.assertEqual(self.manager.revision, 2)
        self.hass.states.values["remote.ir_salon"].state = "unavailable"
        self.assertFalse(self.manager.function_available(row["id"]))
        self.assertEqual(len(self.hass.services.calls), 1)

    async def test_real_entity_class_and_no_command_on_registry_or_source_change(self):
        await self.run_guide("apply", "lg2")
        row = (await self.install_buttons())[1]
        api, entity = ModuleType("homeassistant.components.button"), ModuleType("homeassistant.helpers.entity")
        api.ButtonEntity = type("ButtonEntity", (), {})
        entity.Entity = type("Entity", (), {})
        # HA 2026.11+ uses a dataclass, with mapping access deprecated.
        entity.DeviceInfo = SimpleNamespace
        with fake_ha_modules(), patch.dict(sys.modules, {"homeassistant.components.button": api, "homeassistant.helpers.entity": entity}):
            entity_module = backend_module("entity")
            button = backend_module("button").IRProButton(self.manager, row["id"])
        self.assertEqual(button.entity_id, row["entity"])
        self.assertEqual(button.device_info.identifiers, {("ir_pro", DEVICE)})
        self.assertEqual(button.device_info.via_device_id, "broadlink_device")
        for language, model in (("es-MX", "Mando virtual"), ("en-GB", "Virtual remote"), ("fr", "Virtual remote")):
            self.hass.config.language = language
            await self.manager.async_sync_entities()
            self.assertEqual(button.device_info.model, model)
            self.assertEqual(self.hass.dr.entries["virtual_" + DEVICE].model, model)
            self.assertEqual(button.entity_id, row["entity"])
        with patch.object(entity_module, "DeviceInfo", dict):
            self.assertEqual(button.device_info["via_device_id"], "broadlink_device")
            with patch.object(self.hass.er.async_get(SOURCE), "device_id", None):
                self.assertNotIn("via_device_id", button.device_info)
        self.assertEqual(button._attr_unique_id, row["id"])
        self.assertTrue(button.available)
        seen = []
        self.manager.async_add_listener(lambda: seen.append(button.available), preset=True)
        await self.manager.async_start()
        for event in ("create", "remove", "update"):
            await self.hass.bus.async_fire("entity_registry_updated", {"entity_id": row["entity"], "action": event})
        await asyncio.sleep(0)
        self.assertEqual(seen, [])
        for status in ("unavailable", "on"):
            self.hass.states.values["remote.ir_salon"].state = status
            await self.hass.bus.async_fire("state_changed", {"entity_id": "remote.ir_salon"})
            await asyncio.sleep(0)
        self.assertEqual(seen, [False, True])
        with self.assertRaises(error):
            await self.manager.async_learn(SOURCE, DEVICE, row["id"], "press")
        self.assertEqual(self.hass.services.calls, [])
        await button.async_press()
        self.assertEqual(len(self.hass.services.calls), 1)
        self.assertEqual(get_studio(self.manager.model)["state"], {**get_studio(self.initial)["state"], **row["settings"]})
        await self.manager.async_unload()

    async def test_collision_and_new_manual_capture_do_not_break_existing_targets(self):
        original_id = "button.ir_salon_split_salon_encendido_calor_26_c_ventilador_3"
        self.hass.er.entities[original_id] = SimpleNamespace(
            id="unrelated", entity_id=original_id, platform="other", config_entry_id="other",
            unique_id="other", device_id=None, disabled_by=None,
        )
        await self.install_buttons()
        await self.run_guide("apply", "lg2")
        rows = (await self.manager.async_state_entities(DEVICE))["rows"]
        target = next(row for row in rows if row["entity"] == original_id + "_2")
        model = deepcopy(self.manager.model)
        device = model["emitters"][0]["devices"][0]
        fn, state = deepcopy(get_function(model)), deepcopy(get_studio(model)["savedStates"][0])
        fn.update(key="new_learning", entity=original_id)
        state.update(id=fn["key"], settings=target["settings"])
        device["functions"].append(fn)
        device["studio"]["savedStates"].append(state)
        device["layout"]["rows"].append(dict(id="new", columns=1, height=2, cells=[fn["key"]]))
        await self.manager.async_save_model(model, self.manager.revision)
        self.assertIn(target, (await self.manager.async_state_entities(DEVICE))["rows"])
        self.assertEqual(self.manager.find_function("new_learning")[2]["entity"], original_id + "_3")
        self.assertEqual(self.hass.er.async_get(original_id).platform, "other")
        self.assertEqual(self.hass.services.calls, [])

    async def prepare_full_remote(self):
        # A synthetic remote with a full temperature series and three other keys.
        model = deepcopy(self.initial)
        device = model["emitters"][0]["devices"][0]
        studio = get_studio(model)
        studio["savedStates"][0]["createdAt"] = "2026-01-01T10:00:00.000Z"
        labels = backend_module("presets")
        captures = {"ir_pro_command": lg.encode(lg.climate_word(studio["savedStates"][0]["settings"], "on", options()))}
        get_function(model)["name"] = labels._label(studio["savedStates"][0]["settings"], True)[0]
        for index, target in enumerate([
            *[dict(power=True, mode="heat", temperature=t, fan="speed_5") for t in range(16, 31)],
            dict(power=True, mode="cool", temperature=22, fan="low"), dict(power=False),
        ]):
            fn, saved = deepcopy(device["functions"][0]), deepcopy(studio["savedStates"][0])
            ref, command = uuid4().hex, f"capture_{index}"
            fn.update(key=f"historical_{index}", entity=f"button.historical_{index}", signal_refs={"press": ref},
                      name=labels._label(target, True)[0])
            self.manager.signals[ref] = signal_fixture(function_key=fn["key"], command=command, captured=True)
            captures[command] = lg.encode(lg.climate_word(target, "on" if target["power"] else "off", options()))
            saved.update(id=fn["key"], settings=target, createdAt=f"2026-01-01T10:01:{index:02}.000Z")
            if not target["power"]:
                saved["controlled_fields"] = ["power"]
            device["functions"].append(fn)
            studio["savedStates"].append(saved)
            device["layout"]["rows"].append(dict(id=f"row_{index}", columns=1, height=2, cells=[fn["key"]]))
        self.path.write_text(json.dumps({"data": {
            "ir_pro_" + DEVICE: self.codes, "ir_pro_test": captures
        }}), encoding="utf-8")
        await self.manager.async_save_model(model, 1)
        await self.install_buttons()
        previous = {e.unique_id: e.entity_id for e in self.hass.er.entities.values()}
        await self.manager.async_guided(DEVICE, 2, "apply", options(), self.refs, "lg2", "es")
        return previous

    async def test_complete_remote_reuses_18_captures_and_checks_every_generated_command(self):
        previous = await self.prepare_full_remote()
        studio = get_studio(self.manager.model)
        rows = await self.install_buttons()
        self.assertEqual(len(rows), 265)
        self.assertTrue(all(r["settings"]["power"] for r in rows))
        self.assertEqual(self.hass.services.calls, [])
        self.assertTrue(all(self.hass.er.async_get(entity).unique_id == key for key, entity in previous.items()))
        words = set()
        for row in rows:
            state = {**studio["state"], **row["settings"]}
            command = guide.resolve(get_studio(self.manager.model)["guide"], state, "on", options()["limits"])
            code = self.codes[self.manager.signals[command["ref"]]["command"]] if "ref" in command else command["command"][4:]
            word = lg.decode(code)
            self.assertEqual(word, lg.climate_word(state, "on", options()))
            self.assertFalse(word & 0x8000)
            words.add(word)
        self.assertEqual(len(words), 265)
        self.assertEqual(len(get_studio(self.manager.model)["savedStates"]), 18)

    async def add_emitter(self, slug="atico"):
        other = deepcopy(self.hass.er.async_get(SOURCE))
        other.id, other.entity_id = uuid4().hex, "remote.ir_" + slug
        other.unique_id, other.device_id = other.id[:12], uuid4().hex
        self.hass.er.entities[other.entity_id] = other
        self.hass.states.values[other.entity_id] = deepcopy(self.hass.states.get("remote.ir_salon"))
        model = deepcopy(self.manager.model)
        emitter = dict(id=uuid4().hex, name="IR " + slug, devices=[], sourceId=other.id, model="Broadlink")
        model["emitters"].append(emitter)
        await self.manager.async_save_model(model, self.manager.revision)
        return emitter

    async def test_four_remote_startup_burst_only_writes_entities_whose_values_changed(self):
        await self.prepare_full_remote()
        m = self.manager
        for room in ("west", "east", "south"):
            other = await self.add_emitter(room)
            await m.async_duplicate(DEVICE, other["id"], "AC " + room, m.revision)
        self.assertEqual(len(m._presets), 4 * 265)
        writes, panels, removers = [], [], []

        class FakeEntity:
            async def async_added_to_hass(self):
                pass

            def async_write_ha_state(self):
                writes.append(self.key)

            def async_on_remove(self, remove):
                removers.append(remove)

        fake = ModuleType("homeassistant.helpers.entity")
        fake.Entity, fake.DeviceInfo = FakeEntity, dict
        with fake_ha_modules(), patch.dict(sys.modules, {"homeassistant.helpers.entity": fake}):
            entity_class = backend_module("entity").IRProEntity
        for key in m._entities:
            await entity_class(m, key).async_added_to_hass()
        self.assertEqual(len(removers), 4 * (283 + 8))
        m.async_add_listener(lambda: panels.append(m.revision))
        await m.async_start()
        bus = self.hass.bus
        # A registry burst and ambient changes must not publish button states.
        for item in tuple(self.hass.er.entities.values()):
            if item.platform == "ir_pro":
                await bus.async_fire("entity_registry_updated", {"entity_id": item.entity_id, "action": "update"})
                await bus.async_fire("state_changed", {"entity_id": item.entity_id})
        await bus.async_fire("entity_registry_updated", {"entity_id": "light.unrelated", "action": "update"})
        await asyncio.sleep(0)
        self.assertEqual((writes, panels), ([], []))
        sensor = SimpleNamespace(id="sensor", entity_id="sensor.temperature", platform="broadlink",
                                 device_id="broadlink_device", config_entry_id="sensor", disabled_by=None)
        self.hass.er.entities[sensor.entity_id] = sensor
        for _ in range(100):
            await bus.async_fire("state_changed", {"entity_id": sensor.entity_id})
        self.assertEqual(panels, [])
        await asyncio.sleep(0)
        self.assertEqual(len(panels), 1)
        self.assertEqual(writes, [])
        original = m.model["emitters"][0]["devices"][0]
        expected = {fn["key"] for fn in original["functions"]}
        expected.update(key for key, row in m._presets.items() if row["device_id"] == DEVICE)
        for status in ("unavailable", "on"):
            self.hass.states.values["remote.ir_salon"].state = status
            for _ in range(100):
                await bus.async_fire("state_changed", {"entity_id": "remote.ir_salon"})
            self.assertEqual(writes, [])
            await asyncio.sleep(0)
            self.assertEqual(set(writes), expected)
            self.assertEqual(len(writes), len(expected))
            writes.clear()
            await bus.async_fire("state_changed", {"entity_id": "remote.ir_salon"})
            await asyncio.sleep(0)
            self.assertEqual(writes, [])
        changed = m.envelope()["model"]
        get_function(changed)["name"] = "Renamed"
        await m.async_save_model(changed, m.revision)
        self.assertEqual(writes, [FUNCTION])
        for remove in removers:
            remove()
        seen = list(panels)
        await bus.async_fire("state_changed", {"entity_id": "remote.ir_salon"})
        await m.async_unload()
        await asyncio.sleep(0)
        self.assertEqual(panels, seen)
        self.assertEqual(self.hass.services.calls, [])

    async def test_copy_broadlink_history_to_native_preserves_automation_ids_and_signals(self):
        await self.prepare_full_remote()
        m = self.manager
        original = deepcopy(m.model["emitters"][0])
        registry = {row.unique_id: row.entity_id for row in self.hass.er.entities.values()
                    if row.platform == "ir_pro"}
        source = SimpleNamespace(id=uuid4().hex, entity_id="infrared.led", platform="esphome",
                                 device_id="proxy", disabled_by=None, unique_id="led", config_entry_id="esp")
        self.hass.er.entities[source.entity_id] = source
        self.hass.ir_emitters.append(source.entity_id)
        self.hass.states.values[source.entity_id] = SimpleNamespace(state="unknown", name="LED")
        model = deepcopy(m.model)
        target = dict(id=uuid4().hex, sourceId=source.id, name="IR nuevo", devices=[],
                      model="Proxy", receiverId="")
        model["emitters"].append(target)
        await m.async_save_model(model, m.revision)
        before = self.path.read_bytes()
        await m.async_duplicate(DEVICE, target["id"], "Nuevo", m.revision)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(m.model["emitters"][0], original)
        self.assertTrue(all(self.hass.er.async_get(entity).unique_id == key for key, entity in registry.items()))
        self.assertFalse(self.hass.ir_sent or self.hass.services.calls)
        clone = m.model["emitters"][1]["devices"][0]
        saved = clone["studio"]["savedStates"]
        rows = (await m.async_state_entities(clone["id"]))["rows"]
        self.assertEqual((len(saved), len(rows)), (18, 265))
        self.assertEqual(len({r["entity"] for r in rows + saved}), 283)
        self.path.unlink()  # The fixture is temporary. The copy must be self-contained.
        for key in (saved[0]["id"], rows[0]["id"]):
            await m.async_press(key)
        self.assertEqual([uid for uid, _ in self.hass.ir_sent], [source.id, source.id])

    async def test_duplicate_full_guide_across_rooms_and_duplicate_the_copy(self):
        await self.prepare_full_remote()
        target = await self.add_emitter()
        m = self.manager
        original = deepcopy(m.model["emitters"][0]["devices"][0])
        before_file = self.path.read_bytes()
        wire = await m.async_duplicate(DEVICE, target["id"], "Split ático", m.revision)
        self.assertEqual(self.path.read_bytes(), before_file)
        self.assertNotIn("b64:", json.dumps(wire))
        self.assertEqual(m.model["emitters"][0]["devices"][0], original)
        clone = m.model["emitters"][1]["devices"][0]
        self.assertNotEqual(clone["id"], original["id"])
        self.assertTrue(set(f["key"] for f in original["functions"]).isdisjoint(f["key"] for f in clone["functions"]))
        copied = clone["studio"]
        self.assertEqual(len(copied["savedStates"]), 18)
        self.assertEqual(len(copied["guide"]["refs"]), 15)
        self.assertTrue(set(self.refs).isdisjoint(copied["guide"]["refs"]))
        self.assertNotIn("refs", wire["model"]["emitters"][1]["devices"][0]["studio"]["guide"])
        self.assertEqual(wire["model"]["emitters"][1]["devices"][0]["studio"]["guide"]["generatedCount"], 265)
        self.assertTrue(all(m.function_available(f["key"]) for f in clone["functions"]))
        self.assertTrue(all(row["signal"] for row in copied["savedStates"]))
        rows = (await m.async_state_entities(clone["id"]))["rows"]
        self.assertEqual(len(rows), 265)
        self.assertEqual([r["settings"] for r in rows], [r["settings"] for r in (await m.async_state_entities(DEVICE))["rows"]])
        all_states = rows + copied["savedStates"]
        self.assertEqual(len({r["entity"] for r in all_states}), 283)
        self.assertTrue(all(r["entity"].startswith("button.ir_atico_split_atico_") for r in all_states))
        self.assertTrue(all(self.hass.er.async_get(r["entity"]).unique_id == r["id"] for r in all_states))
        self.assertTrue(all(m.signals[r]["device_id"] == clone["id"] and m.signals[r]["source_id"] == target["sourceId"]
                            for r in copied["guide"]["refs"]))
        self.assertEqual(self.hass.services.calls, [])
        # Exercise every manual, generated and exact sample route using only the service fake.
        for item in all_states:
            await asyncio.sleep(0)
            await m.async_press(item["id"])
            sent = self.hass.services.calls[-1][2]
            self.assertEqual(sent["entity_id"], "remote.ir_atico")
            self.assertEqual(sent["device"], "ir_pro_" + clone["id"])
            self.assertEqual(lg.decode(sent["command"][4:]), lg.climate_word(
                item["settings"], "on" if item["settings"]["power"] else "off", options()))
        self.assertEqual(len(self.hass.services.calls), 283)
        self.assertEqual(m.model["emitters"][0]["devices"][0], original)
        for i, child in enumerate(copied["rows"][1]["cells"][2]["independentActions"]):
            await m.async_press(child["id"])
            sent = self.hass.services.calls[-1][2]
            self.assertEqual(sent["entity_id"], "remote.ir_atico")
            self.assertEqual(sent["command"], "b64:" + lg.encode(WORDS[6+i]))
        self.hass.services.calls.clear()
        # Clear the original, save the copy through the public envelope, and restart.
        model = m.envelope()["model"]
        model["emitters"][0]["devices"].clear()
        await m.async_save_model(model, m.revision)
        self.path.unlink()
        self.manager = self.manager_class(self.hass, m.entry)
        m = self.manager
        await m.async_load()
        await self.install_copy_buttons()
        target2 = await self.add_emitter("estudio")
        result = await m.async_duplicate(clone["id"], target2["id"], "Aire", m.revision)
        second = result["model"]["emitters"][2]["devices"][0]
        self.assertEqual(second["studio"]["guide"]["generatedCount"], 265)
        self.assertEqual(self.hass.services.calls, [])
        await m.async_press(second["studio"]["savedStates"][-1]["id"])
        self.assertEqual(self.hass.services.calls[-1][2]["entity_id"], "remote.ir_estudio")
        self.assertEqual(self.hass.services.calls[-1][2]["command"], "b64:" + lg.encode(lg.OFF))

    async def install_copy_buttons(self):
        await self.manager.async_register_platform("button", self.register_buttons, self.make_button)

    async def test_copied_switch_has_two_separate_recordings_and_its_own_state(self):
        from tests.helpers import model_fixture
        model = model_fixture()
        fn = get_function(model)
        fn.update(type="switch", entity="switch.test_power", signal_refs={"on": self.refs[0], "off": self.refs[-1]})
        for side, ref in fn["signal_refs"].items():
            self.manager.signals[ref].update(signal=side, function_key=FUNCTION)
        self.manager.model = {"version": 2, "emitters": []}
        await self.manager.async_save_model(model, self.manager.revision)
        target = await self.add_emitter()
        m = self.manager
        await m.async_press(FUNCTION, True)
        self.hass.services.calls.clear()
        wire = await m.async_duplicate(DEVICE, target["id"], "Televisor", m.revision)
        other = wire["model"]["emitters"][1]["devices"][0]["functions"][0]
        self.assertEqual(other["entity"], "switch.ir_atico_televisor_encender")
        self.assertTrue(get_function(m.model)["on"])
        self.assertIsNone(other["on"])
        self.assertEqual(self.hass.services.calls, [])
        for side, word in [(True, WORDS[0]), (False, WORDS[-1])]:
            await m.async_press(other["key"], side)
            call = self.hass.services.calls[-1][2]
            self.assertEqual(call["entity_id"], "remote.ir_atico")
            self.assertEqual(call["command"], "b64:" + lg.encode(word))
        self.assertTrue(get_function(m.model)["on"])
        self.assertEqual(len(self.hass.services.calls), 2)

    async def test_paused_or_partial_guide_is_never_promoted_by_a_copy(self):
        self.refs[1], self.refs[2] = self.refs[2], self.refs[1]
        await self.run_guide("apply", "manual")
        await self.manager.async_guided(DEVICE, 2, "disable")
        target = await self.add_emitter()
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        doc["data"]["ir_pro_test"] = {"ir_pro_command": lg.encode(WORDS[0])}
        self.path.write_text(json.dumps(doc), encoding="utf-8")
        m = self.manager
        result = await m.async_duplicate(DEVICE, target["id"], "Remote", m.revision)
        copied = result["model"]["emitters"][1]["devices"][0]
        guide = copied["studio"]["guide"]
        self.assertEqual(guide["protocol"], "manual")
        self.assertFalse(guide["enabled"])
        self.assertEqual(guide["blocked"], get_studio(m.model)["guide"]["blocked"])
        self.assertEqual(guide["generatedCount"], 0)
        self.assertEqual(self.hass.services.calls, [])

    async def test_duplicate_on_same_emitter_rebinds_exact_samples_and_resolves_collisions(self):
        await self.run_guide("apply", "lg2")
        await self.install_buttons()
        original = self.manager.model["emitters"][0]
        self.path.unlink()
        result = await self.manager.async_duplicate(DEVICE, original["id"], "Split salón", 2)
        cloned = result["model"]["emitters"][0]["devices"][1]
        rows = (await self.manager.async_state_entities(cloned["id"]))["rows"]
        self.assertEqual(len(rows), 282)
        self.assertTrue(all(r["entity"].endswith("_2") for r in rows))
        self.assertEqual(self.hass.services.calls, [])
        row = next(r for r in rows if not r["settings"]["power"])
        await self.manager.async_press(row["id"])
        self.assertEqual(self.hass.services.calls[-1][2]["command"], self.manager.signals[self.refs[-1]]["command"])
        self.assertEqual(self.hass.services.calls[-1][2]["entity_id"], "remote.ir_salon")

    async def test_failed_duplicate_is_atomic_and_never_promotes_foreign_signals(self):
        await self.prepare_full_remote()
        other = await self.add_emitter()
        m = self.manager
        before = deepcopy(self.hass.storage)
        revision = m.revision
        for emitter, name, rev in [(other["id"], "Split", revision-1), ("wrong", "Split", revision),
                                   (other["id"], " ", revision), (other["id"], "Split", revision)]:
            self.hass.fail_save = True
            with self.assertRaises(error):
                await m.async_duplicate(DEVICE, emitter, name, rev)
            self.assertEqual(self.hass.storage, before)
            self.assertEqual(m.revision, revision)
            self.assertEqual(m.model["emitters"][1]["devices"], [])
        self.hass.fail_save = False
        doc = json.loads(self.path.read_text(encoding="utf-8"))
        for bad in (None, "!", [], b64encode(b"\xb2\x00\x02\x00\x01\x02").decode(), lg.encode(lg.OFF)[:-8]):
            doc["data"]["ir_pro_test"]["ir_pro_command"] = bad
            self.path.write_text(json.dumps(doc), encoding="utf-8")
            with self.assertRaises(error) as failure:
                await m.async_duplicate(DEVICE, other["id"], "Split", revision)
            self.assertEqual(failure.exception.translation_key, "incomplete_copy")
            self.assertEqual(self.hass.storage, before)
            self.assertEqual(m.signals, before["ir_pro"]["signals"])
        self.assertEqual(self.hass.services.calls, [])

    async def test_migrate_only_unambiguous_legacy_copies_and_keep_all_existing_ids(self):
        await self.prepare_full_remote()
        target = await self.add_emitter()
        m = self.manager
        stored = deepcopy(self.hass.storage["ir_pro"])
        stored.pop("complete_copies")
        source, room = stored["model"]["emitters"]
        orig = source["devices"][0]
        clone = backend_module("duplication").new_device(stored["model"], room, orig, "Split ático", [])
        room["devices"].append(clone)
        del clone["studio"]["guide"]
        clone["studio"]["state"]["temperature"] = 27
        for fn in clone["functions"]:
            fn.update(signal_refs={}, signals={})
        backend_module("studio").sync_studio(clone["studio"], clone["functions"])
        identities = [(f["key"], f["entity"]) for f in clone["functions"]]
        for reason in ("different", "edited", "own", "ambiguous", "modern", "unreadable", "write_error"):
            candidate = deepcopy(stored)
            source2, room2 = candidate["model"]["emitters"]
            test = room2["devices"][0]
            if reason == "different":
                test["studio"]["savedStates"][0]["createdAt"] = "another"
            elif reason == "edited":
                test["studio"]["rows"][1]["height"] = 1
            elif reason == "own":
                candidate["signals"]["new"] = signal_fixture(device_id=test["id"], source_id=target["sourceId"])
            elif reason == "ambiguous":
                second = backend_module("duplication").new_device(candidate["model"], source2, orig, "Segundo", [])
                source2["devices"].append(second)
            elif reason == "modern":
                candidate["complete_copies"] = True
            elif reason == "unreadable":
                self.path.rename(self.path.with_suffix(".missing"))
            else:
                self.hass.fail_save = True
            self.hass.storage["ir_pro"] = deepcopy(candidate)
            restored = self.manager_class(self.hass, m.entry)
            if reason in ("unreadable", "write_error"):
                with self.assertLogs(self.manager_class.__module__, level="WARNING"):
                    await restored.async_load()
            else:
                await restored.async_load()
            self.assertNotIn("guide", restored.model["emitters"][1]["devices"][0]["studio"], reason)
            self.assertEqual(self.hass.storage["ir_pro"], candidate)
            if reason == "unreadable":
                self.path.with_suffix(".missing").rename(self.path)
        self.hass.storage["ir_pro"] = deepcopy(stored)
        self.manager = self.manager_class(self.hass, m.entry)
        await self.manager.async_load()
        await self.install_copy_buttons()
        upgraded = self.manager.model["emitters"][1]["devices"][0]
        self.assertEqual(identities, [(f["key"], f["entity"]) for f in upgraded["functions"]])
        self.assertEqual(upgraded["studio"]["state"]["temperature"], 27)
        self.assertEqual(upgraded["studio"]["guide"]["protocol"], "lg2")
        self.assertEqual(len((await self.manager.async_state_entities(upgraded["id"]))["rows"]), 265)
        self.assertEqual(self.manager.revision, stored["revision"]+1)
        self.assertEqual(self.manager.model["emitters"][0]["devices"][0], orig)
        self.assertEqual(self.hass.services.calls, [])
        self.assertTrue(self.hass.storage["ir_pro"]["complete_copies"])
        restored = self.manager_class(self.hass, m.entry)
        await restored.async_load()
        self.assertEqual(self.manager.revision, restored.revision)
        self.assertEqual(self.manager.model, restored.model)

    async def test_missing_manual_signal_and_other_profile_sizes(self):
        await self.run_guide("apply", "lg2")
        model = deepcopy(self.manager.model)
        get_function(model)["signal_refs"] = {}
        await self.manager.async_save_model(model, 2)
        self.assertEqual(len(await self.install_buttons()), 283)
        self.assertFalse(self.manager.function_available(FUNCTION))
        device = self.manager.model["emitters"][0]["devices"][0]
        studio = device["studio"]
        for count, automatic in ((3, True), (3, False), (5, False)):
            studio["guide"]["config"].update(count=count, automatic=automatic)
            studio["rows"][1]["cells"][1].update(fanSpeedCount=count, fanAuto=automatic)
            studio["limits"]["cool"].update(low=18, high=28)
            studio["limits"]["auto"]["step"] = 0.5
            buttons = list(backend_module("presets").buttons(self.manager.model["emitters"][0], device, "en", {}))
            self.assertEqual(len(buttons), (11+15+2)*(count+automatic)+1)
            self.assertFalse(any(b["settings"].get("mode") == "auto" for b in buttons))
            self.assertEqual(buttons[0]["name"], "Off")

    async def test_no_synthetic_buttons_for_unknown_profiles_and_no_stale_lookups(self):
        self.path.write_text("{}", encoding="utf-8")
        await self.run_guide("apply", "manual")
        self.assertEqual(await self.install_buttons(), [])
        with self.assertRaises(error):
            await self.manager.async_state_entities("missing")
        self.assertEqual(self.hass.services.calls, [])

    async def test_complete_plan_transaction_then_generated_commands_and_reload(self):
        self.assertEqual(len((await self.run_guide("plan"))["plan"]), 15)
        self.assertEqual((await self.run_guide("review"))["protocol"], "lg2")
        self.assertEqual(self.manager.model, self.initial)
        with self.assertRaises(error):
            await self.run_guide("apply", "manual")
        self.hass.fail_save = True
        with self.assertRaises(error):
            await self.run_guide("apply", "lg2")
        self.assertEqual(self.manager.model, self.initial)
        result = await self.run_guide("apply", "lg2")
        self.assertEqual(self.hass.services.calls, [])
        self.assertEqual(get_studio(result["model"])["savedStates"], get_studio(self.initial)["savedStates"])
        self.assertEqual(get_function(result["model"]), get_function(self.initial))
        swing = get_studio(result["model"])["rows"][1]["cells"][2]
        self.assertEqual(len(swing["independentActions"]), 8)
        self.assertEqual(swing["independentActions"][0]["signal_refs"]["press"], self.refs[6])
        for record in self.manager.signals.values():
            record["created"] = 0
        state = settings(temperature=24)
        for action, expected in (("on", 0x880492F), ("down", 0x880C927)):
            await self.send(state, action)
            payload = self.hass.services.calls[-1][2]["command"]
            self.assertTrue(payload.startswith("b64:"))
            self.assertEqual(lg.decode(payload[4:]), expected)
        self.assertTrue(set(self.refs).issubset(self.manager.signals))
        restored = self.manager_class(self.hass, self.manager.entry)
        await restored.async_load()
        self.assertEqual(get_studio(restored.model)["guide"], get_studio(self.manager.model)["guide"])
        self.assertEqual(get_function(restored.model)["signal_refs"], {"press": REF})
        await restored.async_guided(DEVICE, restored.revision, "disable")
        self.assertFalse(get_studio(restored.model)["guide"]["enabled"])
        await restored.async_guided(DEVICE, restored.revision, "enable")
        with self.assertRaises(error):
            await restored.async_send_state(DEVICE, state, action="on", expected_revision=1)
        self.assertEqual(len(self.hass.services.calls), 2)

    async def test_unknown_protocol_exact_actions_no_cross_replay_and_no_forgery(self):
        self.path.write_text("{}", encoding="utf-8")
        self.assertEqual((await self.run_guide("review"))["protocol"], "manual")
        with self.assertRaises(error):
            await self.run_guide("apply", "lg2")
        await self.run_guide("apply", "manual")
        model = deepcopy(self.manager.model)
        get_studio(model)["guide"]["protocol"] = "lg2"
        await self.manager.async_save_model(model, 2)
        self.assertEqual(get_studio(self.manager.model)["guide"]["protocol"], "manual")
        for action, index in [("on", 0), ("down", 2), ("off", -1)]:
            await self.send(settings(mode="cool", temperature=24, fan="low", power=action != "off"), action)
            self.assertEqual(self.hass.services.calls[-1][2]["command"], self.manager.signals[self.refs[index]]["command"])
        for target in (24, 22):
            response = await self.send(settings(temperature=target), "down")
            self.assertEqual(response["status"], "unlearned")
        self.assertEqual(len(self.hass.services.calls), 3)
        await self.send(settings(), "on")
        self.assertEqual(self.hass.services.calls[-1][2]["command"], self.manager.signals[REF]["command"])

    async def test_mismatch_and_cross_device_guards(self):
        self.refs[1], self.refs[2] = self.refs[2], self.refs[1]
        review = await self.run_guide("review")
        self.assertEqual(review["protocol"], "manual")
        self.assertEqual(review["mismatch"], [2, 3])
        self.manager.signals[self.refs[0]]["device_id"] = "another"
        with self.assertRaises(error):
            await self.run_guide("apply", "manual")
        self.refs[1] = self.refs[2]
        with self.assertRaises(error):
            await self.run_guide("review")
        self.assertEqual(self.hass.services.calls, [])

    async def test_preserve_learned_swing_on_second_pass(self):
        await self.run_guide("apply", "lg2")
        original = deepcopy(get_studio(self.manager.model)["rows"][1]["cells"][2])
        refs = self.refs[:]
        replacement = await self.manager.async_learn(SOURCE, DEVICE, str(uuid4()), "press")
        refs[6] = replacement["signal_ref"]
        self.hass.services.calls.clear()
        await self.manager.async_guided(DEVICE, 2, "apply", options(), refs, "lg2", "es")
        self.assertEqual(get_studio(self.manager.model)["rows"][1]["cells"][2], original)
        self.assertEqual(self.hass.services.calls, [])

    async def test_custom_limits_survive_reload_with_historical_entities_and_no_profile(self):
        config = options(split=True)
        config["limits"]["cool"] = {"low": 14, "high": 22, "step": 0.5}
        with self.assertRaises(error):
            await self.manager.async_guided(DEVICE, 1, "limits", {"limits": {}})
        result = await self.manager.async_guided(DEVICE, 1, "limits", {"limits": config["limits"]})
        studio = get_studio(result["model"])
        self.assertNotIn("guide", studio)
        self.assertEqual(studio["state"]["temperature"], 22)
        studio["state"]["temperature"] = 14.5
        await self.manager.async_save_model(result["model"], 2)
        restored = self.manager_class(self.hass, self.manager.entry)
        await restored.async_load()
        self.assertEqual(get_studio(restored.model)["state"]["temperature"], 14.5)
        self.assertEqual(get_studio(restored.model)["savedStates"], get_studio(self.initial)["savedStates"])
        self.assertEqual(self.hass.services.calls, [])

    async def test_manual_adjust_and_power_at_same_target_have_distinct_entities(self):
        self.path.write_text("{}", encoding="utf-8")
        result = await self.run_guide("apply", "manual")
        self.assertNotIn("refs", get_studio(result["model"])["guide"])
        model = result["model"]
        device = model["emitters"][0]["devices"][0]
        record = deepcopy(device["studio"]["savedStates"][0])
        fn = deepcopy(get_function(model))
        fn.update(key="adjust-key", entity="button.adjust", signal_refs={"press": self.refs[1]})
        record.update(id="adjust-key", intent="adjust")
        device["functions"].append(fn)
        device["studio"]["savedStates"].append(record)
        device["layout"]["rows"].append(dict(id="adjust-row", columns=1, height=2, cells=[fn["key"]]))
        await self.manager.async_save_model(model, 2)
        for action, ref in [("on", REF), ("down", self.refs[1])]:
            await self.send(settings(), action)
            self.assertEqual(self.hass.services.calls[-1][2]["command"], self.manager.signals[ref]["command"])

    async def test_former_panel_and_altered_scope_do_not_authorize_synthesis(self):
        result = await self.run_guide("apply", "lg2")
        model = result["model"]
        studio = get_studio(model)
        studio["rows"][1]["cells"][1]["sendMode"] = "independent"
        studio["state"] = settings()
        await self.manager.async_save_model(model, 2)
        with self.assertRaises(error):
            await self.manager.async_send_state(DEVICE, settings(), action="on", expected_revision=3)
        self.assertEqual(self.hass.services.calls, [])

    async def test_recognized_wrong_power_key_is_not_saved_as_an_adjustment(self):
        self.refs[0], self.refs[2] = self.refs[2], self.refs[0]
        review = await self.run_guide("review")
        self.assertEqual(review["blocked"], [1, 3])
        await self.run_guide("apply", "manual")
        state = settings(mode="cool", temperature=24, fan="low")
        for action in ("on", "down"):
            self.assertEqual((await self.send(state, action))["status"], "unlearned")
        self.assertEqual(self.hass.services.calls, [])
