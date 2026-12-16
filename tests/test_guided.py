"""Guided learning and LG2 regression tests. No network or physical devices."""

import asyncio
from base64 import b64decode, b64encode
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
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

    async def send(self, state, action):
        model = deepcopy(self.manager.model)
        get_studio(model)["state"] = state
        await self.manager.async_save_model(model, self.manager.revision)
        return await self.manager.async_send_state(DEVICE, state, action=action, expected_revision=self.manager.revision)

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
        result = await self.manager.async_guided(DEVICE, 1, "limits", config)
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
