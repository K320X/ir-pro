"""Protocol and Home Assistant boundary tests for new AC setup. Synthetic IR only."""

import asyncio
from copy import deepcopy
from types import SimpleNamespace
import unittest
from uuid import uuid4

from tests import test_guided as old
from tests.ha_fakes import FakeHass, fake_ha_modules
from tests.helpers import DEVICE, EMITTER, SOURCE, backend_module, model_fixture

ac = backend_module("ac_protocols")
profiles = backend_module("ac_profiles")
packets = backend_module("ac_packets")
setup = backend_module("setup_guide")
presets = backend_module("presets")
lg = old.lg
guide = old.guide


# Templates are synthetic. Power is explicitly set in each variant's layout.
SEEDS = {
    "gree64": "1908605000230000", "haier72": "a581200100c0200000",
    "midea48": "a18847ffff00", "electra104": "c3870000600020000020000000",
    "mitsubishi136": "23cb262100408132000000000000000000",
    "mitsubishi144": "23cb26010020180836410000000000000000",
    "tcl112": "23cb260100240307020000008000",
    "panasonic216": "0220e004000000060220e004003130803f00000660000081000600",
    "samsung": "02920f000000f001d20f0000000001e2fe718015f0",
    "daikin280": "11da2700c500000011da27004200000011da2700003930003000000000000000000000",
}
POWER = {"gree64": (0, 8), "haier72": (1, 15), "midea48": (1, 128),
         "electra104": (9, 32), "mitsubishi136": (5, 64), "mitsubishi144": (5, 32),
         "tcl112": (5, 4), "panasonic216": (13, 1), "samsung": (6, 48), "daikin280": (21, 1)}


def samples(key, config):
    _, plan = setup.plan_for(config)
    result = []
    seed = bytes.fromhex(SEEDS[key])
    for step in plan:
        action, state = step["action"], step["state"]
        wire = ac.wire_for(key, action)
        template = seed if key != "samsung" or action in ("on", "off") else seed[:7] + seed[14:]
        if action == "off":
            frame = bytearray(template)
            index, mask = POWER[key]
            frame[index] &= ~mask
            if key == "samsung":
                frame[-1] &= ~48
            frame = ac._finish(key, frame)
        else:
            vane = ac.vane(key, seed)
            if action == "swing":
                if key == "mitsubishi144":
                    direction = state["swing"]
                    vane = int(direction[-1]) if direction.startswith("position_") else (
                        7 if direction == "auto" else vane
                    )
                else:
                    vane = {"auto": 65, "off": 0, "position_1": 2, "position_2": 3}[state["swing"]]
            frame = profiles._patch(key, config, template, action, state, vane)
        result.append(wire.encode(frame))
    return result


class ProtocolTests(unittest.TestCase):
    def test_all_supported_layouts_roundtrip_every_exposed_preset(self):
        self.assertEqual(set(SEEDS), set(ac.VARIANTS) - set(ac.EXTENDED))
        for key in SEEDS:
            variant = ac.VARIANTS[key]
            with self.subTest(key=key):
                config, plan = setup.plan_for(old.options(positions=0, stop=False, continuous=False,
                                                         count=len(variant.speeds), automatic=variant.automatic is not None))
                codes = samples(key, config)
                frames = [ac.identify(code) for code in codes]
                result = profiles.calibrate(config, plan, frames)
                self.assertIsNotNone(result, (key, frames))
                profile = guide.restore_profile({**result, "enabled": True, "fields": guide.CLIMATE, "config": config,
                                                 "refs": [uuid4().hex for _ in codes]})
                seen = set()
                for state in profiles.targets(dict(guide=profile, limits=config["limits"])):
                    settings = {"temperature": 22, "swing": "off", **state}
                    if not state["power"]:
                        self.assertEqual(guide.resolve(profile, settings, "off", config["limits"]), {"ref": profile["refs"][-1]})
                        continue
                    command = guide.resolve(profile, settings, "on", config["limits"])["command"]
                    self.assertNotIn(command, seen)
                    seen.add(command)
                    detected, frame = ac.identify(command[4:])
                    self.assertEqual(detected, key)
                    self.assertTrue(ac.power(key, frame))
                self.assertGreater(len(seen), 80)
                self.assertIsNone(profiles.calibrate(config, plan, [*frames[:-1], frames[0]]))
                self.assertIsNone(profiles.calibrate(config, plan, [frames[0], frames[2], *frames[2:]]))
                raw = packets.read_pulses(codes[0])
                for changed in (raw[:-2], raw + raw[1:], [1] + raw[1:]):
                    self.assertIsNone(ac.identify(packets.write_pulses(changed)))
                broken = bytearray(frames[0][1])
                broken[-1] ^= 128
                self.assertIsNone(ac.identify(variant.wire.encode(bytes(broken))))

    def test_independent_expected_gree_vector_and_rejected_options(self):
        frame = bytes.fromhex("190a6050022300f0")
        self.assertTrue(ac.valid("gree64", frame))
        self.assertEqual(ac.encode_state("gree64", frame, "on", "cool", 26, 1, 2), frame)
        self.assertFalse(ac.valid("gree64", ac._finish("gree64", bytes.fromhex("190a6058022300f0"))))
        self.assertIsNone(ac.identify("not IR"))
        with self.assertRaises(old.error):
            setup.plan_for(dict(old.options(), modes=["heat"]))
        with self.assertRaises(old.error):
            setup.plan_for(dict(old.options(), extras=["light", "light"]))


class SetupTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with fake_ha_modules():
            cls.manager_class = backend_module("manager").IRProManager

    async def asyncSetUp(self):
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(language="es")
        self.manager = self.manager_class(self.hass, SimpleNamespace(entry_id="entry"))
        await self.manager.async_save_model(model_fixture(), 0)
        self.initial = deepcopy(self.manager.model["emitters"][0]["devices"][0])
        self.draft = {}
        self.device = str(uuid4())
        self.base = dict(device_id=self.device, emitter_id=EMITTER, expected_revision=1,
                         name="Split nuevo", icon="air-vent", language="es")
        self.refs = []

    async def run_step(self, op, **kwargs):
        return await self.manager.async_setup_remote(self.draft, {**self.base, "operation": op, **kwargs})

    async def collect(self, config, codes):
        response = await self.run_step("plan", config=config)
        self.assertEqual(len(response["plan"]), len(codes))
        for code in codes:
            result = await self.manager.async_learn(SOURCE, self.device, str(uuid4()), "press", draft=self.draft)
            ref = result["signal_ref"]
            self.refs.append(ref)
            self.draft["records"][ref]["command"] = "b64:" + code
        self.assertFalse(self.manager.signals)
        self.assertEqual(len(self.hass.saved), 1)
        self.assertTrue(all(call[1] == "learn_command" or call[2].get("num_repeats") == 0
                            for call in self.hass.services.calls))
        return await self.run_step("review", refs=self.refs)

    async def apply(self, key):
        response = await self.run_step("apply", refs=self.refs, protocol=key)
        self.assertFalse(self.draft)
        devices = response["model"]["emitters"][0]["devices"]
        self.assertEqual(devices[0], self.initial)
        profile = devices[-1]["studio"]["guide"]
        self.assertNotIn("calibration", profile)
        self.assertNotIn("refs", profile)
        self.assertNotIn("b64:", str(response))
        return devices[-1]

    async def register(self):
        def register(batch):
            old.GuidedTests.register_buttons(self, batch)
            for button in batch:
                self.hass.states.values[button.entity_id] = SimpleNamespace(state="unknown")
        await self.manager.async_register_platform("button", register, old.GuidedTests.make_button)

    async def test_lg_swing_independent_preview_status_and_unavailable(self):
        config = dict(old.options(), extras=["light", "eco"])
        review = await self.collect(config, [lg.encode(x) for x in (*old.WORDS, 0x88C00A6, 0x88C00A6,
                                                                   old.WORDS[0], old.WORDS[0])])
        self.assertEqual(review["states"], 283)
        self.assertEqual(review["independent"], 10)
        self.assertEqual(review["pending"], ["eco"])
        result = await self.apply("lg2")
        self.assertEqual(len(result["functions"]), 10)
        self.assertEqual((await self.manager.async_setup_status(self.device))["registered"], 0)
        await self.register()
        self.assertEqual(await self.manager.async_setup_status(self.device),
                         dict(total=293, registered=293, ready=292, disabled=0))
        entity = result["functions"][0]["entity"]
        self.hass.er.entities[entity].disabled_by = "user"
        self.assertEqual((await self.manager.async_setup_status(self.device))["disabled"], 1)
        self.assertEqual((await self.manager.async_setup_status(self.device))["ready"], 291)

    async def test_mode_button_one_press_or_two_per_mode_and_no_fallback(self):
        config = dict(old.options(), extras=["turbo", "eco"], dualExtras=["eco"],
                      extraModes={"turbo": ["cool", "heat"], "eco": ["cool", "heat"]})
        # Six distinct synthetic IR recordings, with no brand-specific decoding.
        extra = [packets.write_pulses([400] * (151 + i*2)) for i in range(6)]
        review = await self.collect(config, [lg.encode(x) for x in old.WORDS] + extra)
        self.assertEqual(review["states"], 283)
        self.assertEqual(len(review["modeKeys"]), 4)
        self.assertEqual([s["signal"] for s in self.draft["plan"][-6:]],
                         ["press", "press", "on", "off", "on", "off"])
        device = await self.apply("lg2")
        turbo, eco = device["studio"]["rows"][-1]["cells"]
        self.assertEqual(turbo["modeMap"], {"cool": "cool", "heat": "heat"})
        cool, heat = turbo["children"]
        pair, hot = eco["children"]
        self.assertEqual(len({n["entity"] for n in (cool, heat, pair, hot)}), 4)
        self.assertTrue(cool["entity"].startswith("button."))
        self.assertTrue(hot["entity"].startswith("switch."))
        self.assertEqual(cool["signals"], {"press": True})
        self.assertEqual(hot["signals"], {"on": True, "off": True})
        self.assertFalse(self.manager.function_available(hot["id"]))
        self.hass.services.calls.clear()
        with self.assertRaises(old.error):
            await self.manager.async_press(hot["id"], True)
        self.assertFalse(self.hass.services.calls)
        for key in (cool["id"], cool["id"], pair["id"], pair["id"]):
            await self.manager.async_press(key)
        self.assertEqual([c[2]["command"] for c in self.hass.services.calls],
                         ["b64:" + extra[i] for i in (0, 0, 2, 3)])
        self.assertEqual(self.manager.model["emitters"][0]["devices"][-1]["studio"]["state"],
                         device["studio"]["state"])
        model = deepcopy(self.manager.model)
        studio = model["emitters"][0]["devices"][-1]["studio"]
        studio["state"]["mode"] = "fan"
        await self.manager.async_save_model(model, self.manager.revision)
        for child in (cool, heat, pair, hot):
            self.assertFalse(self.manager.function_available(child["id"]))
            with self.assertRaises(old.error):
                await self.manager.async_press(child["id"])
        self.assertEqual(len(self.hass.services.calls), 4)
        studio["state"]["mode"] = "heat"
        await self.manager.async_save_model(model, self.manager.revision)
        for action in (None, True, False):
            await self.manager.async_press(hot["id"], action)
        await self.manager.async_press(heat["id"])
        self.assertEqual([c[2]["command"] for c in self.hass.services.calls[-4:]],
                         ["b64:" + extra[i] for i in (4, 4, 5, 1)])
        studio["state"]["mode"] = "dry"
        studio["rows"][-1]["cells"][0]["modeMap"]["dry"] = "cool"
        await self.manager.async_save_model(model, self.manager.revision)
        clone = self.manager_class(self.hass, self.manager.entry)
        await clone.async_load()
        await clone.async_press(cool["id"])
        self.assertEqual(self.hass.services.calls[-1][2]["command"], "b64:" + extra[0])
        self.assertFalse(clone.function_available(pair["id"]))
        await clone.async_duplicate(self.device, EMITTER, "Copia", clone.revision)
        copied = clone.model["emitters"][0]["devices"][-1]["studio"]["rows"][-1]["cells"]
        self.assertEqual(copied[0]["modeMap"]["dry"], "cool")
        self.assertNotEqual(copied[1]["children"][0]["id"], pair["id"])
        await clone.async_press(copied[0]["children"][0]["id"])
        self.assertEqual(self.hass.services.calls[-1][2]["command"], "b64:" + extra[0])
        for invalid in ({"cool": "heat", "heat": "cool"}, {"cool": "cool", "heat": "heat", "fan": "dry"},
                        {"cool": "cool", "heat": "heat", "invalid": "cool"}):
            studio["rows"][-1]["cells"][0]["modeMap"] = invalid
            with self.assertRaises(old.error):
                await self.manager.async_save_model(model, self.manager.revision)

    async def test_omissions_keep_slots_review_and_learned_controls(self):
        config = dict(old.options(), extras=["sleep", "turbo"],
                      extraModes={"turbo": ["cool", "heat"]}, dualExtras=["turbo"])
        await self.collect(config, [lg.encode(x) for x in (*old.WORDS, *old.WORDS[:6])])
        self.assertEqual(self.draft["plan"][15]["control"], "sleep")
        self.refs[6] = self.refs[15] = self.refs[16] = self.refs[18] = None
        review = await self.run_step("review", refs=self.refs)
        self.assertEqual(review["blocked"], [7])
        self.assertEqual(review["states"], 283)
        self.assertEqual(review["modeKeys"][0]["missing"], ["off"])
        self.assertEqual(review["pending"], [])
        device = await self.apply("lg2")
        self.assertNotIn(None, self.manager.signals)
        swing = device["studio"]["rows"][2]["cells"][1]["independentActions"]
        self.assertEqual(swing[0]["value"], "position_2")
        self.assertEqual(swing[0]["signal_refs"]["press"], self.refs[7])
        turbo, = device["studio"]["rows"][-1]["cells"]
        self.assertFalse(any(fn["icon"] == "moon" for fn in device["functions"]))
        self.assertFalse(self.manager.function_available(turbo["children"][0]["id"]))
        self.assertEqual(turbo["children"][1]["signal_refs"], {"on": self.refs[19], "off": self.refs[20]})
        restored = self.manager_class(self.hass, self.manager.entry)
        await restored.async_load()
        await restored.async_duplicate(self.device, EMITTER, "Copia parcial", restored.revision)
        self.assertIsNone(restored.model["emitters"][0]["devices"][-1]["studio"]["guide"]["refs"][6])

    async def test_scheduling_is_not_a_guided_key_or_a_light_command(self):
        for routes in ({}, {"timer": ["cool"]}):
            with self.assertRaises(old.error):
                setup.plan_for(dict(old.options(), extras=["timer"], extraModes=routes))
        config = dict(old.options(), extras=["light"])
        timer = 0x8890000 | (60 << 4)
        timer |= lg.checksum(timer)
        review = await self.collect(config, [lg.encode(x) for x in (*old.WORDS, timer, timer)])
        self.assertIsNone(setup._auxiliary(lg.encode(timer)))
        self.assertIsNone(setup._auxiliary(lg.encode(timer), "light"))
        self.assertEqual(review["pending"], ["light"])
        device = await self.apply("lg2")
        self.assertEqual(len(self.refs), 17)
        self.assertFalse(any(fn["icon"] == "timer" for fn in device["functions"]))
        self.assertEqual(review["states"], 283)

    async def test_saved_timer_button_survives_reload_and_new_setup(self):
        model = self.manager.envelope()["model"]
        button = model["emitters"][0]["devices"][0]["functions"][0]
        original_entity = button["entity"]
        result = await self.manager.async_learn(SOURCE, DEVICE, button["key"], "press")
        button.update(icon="timer", name="Temporizador",
                      signal_refs={"press": result["signal_ref"]})
        await self.manager.async_save_model(model, self.manager.revision)
        saved = deepcopy(self.manager.model["emitters"][0]["devices"][0])
        restored = self.manager_class(self.hass, self.manager.entry)
        await restored.async_load()
        await restored.async_setup_remote(self.draft, {
            **self.base, "expected_revision": restored.revision, "operation": "plan", "config": old.options()
        })
        self.assertEqual(restored.model["emitters"][0]["devices"][0], saved)
        self.assertTrue(restored.function_available(button["key"]))
        self.assertEqual(saved["functions"][0]["signal_refs"], {"press": result["signal_ref"]})
        self.assertEqual(saved["functions"][0]["entity"], original_entity)
        self.assertEqual(saved["functions"][0]["icon"], "timer")

    async def test_invalid_mode_plans_and_no_captures(self):
        for options in ({"extraModes": {"light": ["cool"]}}, {"extraModes": {"turbo": []}},
                        {"extraModes": {"turbo": ["cool", "cool"]}}, {"dualExtras": ["turbo"]},
                        {"extraModes": {"turbo": ["dry"]}}, {"dualExtras": ["timer"]}):
            with self.assertRaises(old.error):
                setup.plan_for(dict(old.options(), modes=["cool"], extras=["turbo"], **options))
        await self.run_step("plan", config=old.options())
        with self.assertRaises(old.error):
            await self.run_step("review", refs=[None]*15)

    async def test_skip_climate_keeps_only_verified_exact_samples_and_extras(self):
        opts = dict(old.options(), extras=["turbo"], extraModes={"turbo": ["cool", "heat"]})
        await self.collect(opts, [lg.encode(x) for x in (*old.WORDS, 0x8810089, old.WORDS[5])])
        self.refs[1] = self.refs[-1] = None
        review = await self.run_step("review", refs=self.refs)
        self.assertEqual(review["protocol"], "manual")
        self.assertEqual(review["states"], 6)
        self.assertEqual(len(review["modeKeys"]), 1)
        device = await self.apply("manual")
        self.assertEqual(device["studio"]["guide"]["generatedCount"], 0)
        self.assertEqual(device["studio"]["rows"][-1]["cells"][0]["modeMap"], {"cool": "cool"})

    async def test_combined_swing_all_buttons_stable_reload_duplicate_and_press(self):
        config = dict(old.options(count=3, positions=2), modes=["cool", "dry"])
        review = await self.collect(config, samples("gree64", config))
        self.assertEqual(review["protocol"], "gree64")
        self.assertEqual(review["states"], (15 * 4 + 1) * 4 + 1)
        self.assertEqual(review["independent"], 0)
        await self.register()
        device = await self.apply("gree64")
        self.assertEqual(device["functions"], [])
        rows = (await self.manager.async_state_entities(self.device))["rows"]
        self.assertEqual(len(rows), review["states"])
        self.assertEqual(len(set(row["entity"] for row in rows)), len(rows))
        self.assertEqual(len({row["id"] for row in rows}), len(rows))
        for row in rows:
            self.assertTrue(row["entity"].startswith("button.ir_salon_split_nuevo_"))
        await self.manager.async_press(rows[-1]["id"])
        _, frame = ac.identify(self.hass.services.calls[-1][2]["command"][4:])
        self.assertEqual(ac.vane("gree64", frame), 0)
        clone = self.manager_class(self.hass, self.manager.entry)
        await clone.async_load()
        await clone.async_sync_entities()
        self.assertEqual((await clone.async_state_entities(self.device))["rows"], rows)
        destination = await old.GuidedTests.add_emitter(self)
        await self.manager.async_duplicate(self.device, destination["id"], "Otra habitación", self.manager.revision)
        second = self.manager.model["emitters"][1]["devices"][0]
        duplicate = (await self.manager.async_state_entities(second["id"]))["rows"]
        self.assertEqual([r["settings"] for r in duplicate], [r["settings"] for r in rows])
        self.assertTrue(all("ir_atico_otra_habitacion" in r["entity"] for r in duplicate))
        self.assertEqual(len(duplicate), (await self.manager.async_setup_status(second["id"]))["ready"])
        await self.manager.async_press(duplicate[-1]["id"])
        first, copied = [call[2] for call in self.hass.services.calls[-2:]]
        self.assertEqual(first["command"], copied["command"])
        self.assertNotEqual(first["entity_id"], copied["entity_id"])
        self.assertFalse(set(row["id"] for row in rows) & {r["id"] for r in duplicate})

    async def test_four_large_remotes_register_and_reload_without_sending(self):
        config = dict(old.options(count=4), modes=list(ac.MODES))
        for mode in ("cool", "heat", "auto"):
            config["limits"][mode].update(step=.5, high=31)
        review = await self.collect(config, samples("mitsubishi144", config))
        # 31 half-degree targets in each of 3 modes, plus fan and dry.
        count = (31 * 3 + 2) * 5 * 8 + 1
        self.assertEqual(review["states"], count)
        self.hass.services.calls.clear()
        # Match HA's indexed registry lookups instead of scanning the test
        # registry for each of the 15,204 automation buttons.
        index = {}

        def lookup(domain, platform, unique_id):
            return index.get((domain, platform, unique_id))

        self.hass.er.async_get_entity_id = lookup
        sizes, progress = [], []

        def register(batch):
            sizes.append(len(batch))
            old.GuidedTests.register_buttons(self, batch)
            for button in batch:
                self.assertEqual(index.get(("button", "ir_pro", button.key), button.entity_id), button.entity_id)
                index["button", "ir_pro", button.key] = button.entity_id
                self.hass.states.values[button.entity_id] = SimpleNamespace(state="unknown")
            asyncio.get_running_loop().call_soon(lambda: progress.append(len(index)))

        manager = self.manager
        await manager.async_register_platform("button", register, old.GuidedTests.make_button)
        await self.apply("mitsubishi144")
        self.assertTrue(any(0 < n < count for n in progress))
        devices = [self.device]
        for room in ("west", "east", "south"):
            other = await old.GuidedTests.add_emitter(self, room)
            await manager.async_duplicate(self.device, other["id"], "AC " + room, manager.revision)
            devices.append(manager.model["emitters"][-1]["devices"][0]["id"])

        previous = dict(index)
        saved = deepcopy(self.hass.storage)
        loaded = self.manager_class(self.hass, manager.entry)
        await loaded.async_load()
        self.hass.config.language = "en"
        await loaded.async_register_platform("button", register, old.GuidedTests.make_button)
        self.assertEqual(index, previous)
        all_ids = set()
        for device_id in devices:
            rows = (await loaded.async_state_entities(device_id))["rows"]
            self.assertEqual(len(rows), count)
            self.assertEqual((await loaded.async_setup_status(device_id))["ready"], count)
            self.assertEqual(rows, (await manager.async_state_entities(device_id))["rows"])
            all_ids.update(row["entity"] for row in rows)
        self.assertEqual(len(all_ids), 4 * count)
        self.assertLessEqual(max(sizes), 128)
        self.assertEqual(self.hass.storage, saved)
        self.assertFalse(self.hass.services.calls)

    async def test_no_swing_and_nonmatching_unknown(self):
        config = old.options(count=3, positions=0, continuous=False, stop=False)
        review = await self.collect(config, [packets.write_pulses([400] * (151 + i*2)) for i in range(7)])
        self.assertEqual(review["protocol"], "manual")
        self.assertEqual(review["states"], 7)
        self.assertEqual((await self.apply("manual"))["studio"]["guide"]["generatedCount"], 0)

    async def test_single_swing_toggle_never_creates_two_absolute_actions(self):
        config = old.options(count=5, positions=0, toggle=True)
        words = [*old.WORDS[:6], 0x8810001, 0x8810001, old.WORDS[-1]]
        review = await self.collect(config, [lg.encode(x) for x in words])
        self.assertEqual(review["states"], 283)
        self.assertEqual(review["independent"], 1)
        device = await self.apply("lg2")
        self.assertEqual(device["functions"][0]["state_effect"], {"swing_toggle": True})

    async def test_unknown_does_not_guess_bad_captures_or_preserve_deleted_states(self):
        config = old.options(count=3, positions=0, continuous=False, stop=False)
        codes = samples("gree64", config)
        codes[1], codes[2] = codes[2], codes[1]
        review = await self.collect(config, codes)
        self.assertEqual(review["protocol"], "manual")
        self.assertEqual(review["states"], 0)
        self.assertEqual(len(review["blocked"]), len(codes))
        await self.apply("manual")
        self.assertFalse(self.manager.signals)
        self.assertEqual((await self.manager.async_setup_status(self.device))["total"], 0)

    async def test_forgery_cancel_conflict_and_atomic_failure(self):
        config = old.options(count=3, positions=0, continuous=False, stop=False)
        with self.assertRaises(old.error):
            await self.run_step("plan", config=config, device_id=DEVICE)
        await self.collect(config, samples("gree64", config))
        for refs in (self.refs[::-1], self.refs[:-1], self.refs[:-1]+[self.refs[0]], self.refs[:-1]+["bogus"]):
            with self.assertRaises(old.error):
                await self.run_step("apply", refs=refs, protocol="gree64")
        self.hass.fail_save = True
        with self.assertRaises(old.error):
            await self.run_step("apply", refs=self.refs, protocol="gree64")
        self.assertEqual(len(self.hass.saved), 1)
        self.assertFalse(self.manager.signals)
        self.manager.revision += 1
        with self.assertRaises(old.error):
            await self.run_step("apply", refs=self.refs, protocol="gree64")
        self.draft.clear()
        with self.assertRaises(old.error):
            await self.manager.async_learn(SOURCE, self.device, str(uuid4()), "press", draft=self.draft)
