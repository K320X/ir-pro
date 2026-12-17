"""Independent calibration fixtures plus complete automation and registry checks.

The hex fixtures were produced outside IR Pro with IRremoteESP8266 1e2f0f3,
using its native AC classes and wire encoders. They are synthetic, not user
recordings. Sequence: cool 24 low, up, down, second and last speed, optional
auto and off. LG uses the adjustment bit. Kelon 168 clears the one-shot power
bit on adjustments. Repeated layouts keep one logical payload in the fixture.
"""

import json
from pathlib import Path
import unittest
from uuid import uuid4

from tests import test_setup_guide as base
from tests.test_setup_guide import ac, guide, old, packets, profiles, setup


VECTORS = json.loads((Path(__file__).parent / "fixtures" / "ac_profiles.json").read_text())


def series(key, **overrides):
    v = ac.VARIANTS[key]
    options = dict(positions=0, stop=False, continuous=False, count=len(v.speeds),
                   automatic=v.automatic is not None)
    config, plan = setup.plan_for(old.options(**{**options, **overrides}))
    codes = [ac.wire_for(key, "off" if n == len(VECTORS[key]) - 1 else "on").encode(bytes.fromhex(b))
             for n, b in enumerate(VECTORS[key])]
    return config, plan, codes


def detect(key):
    config, plan, codes = series(key)
    frames = [ac.identify(code, off_for=key if i == len(codes)-1 else None) for i, code in enumerate(codes)]
    result = profiles.calibrate(config, plan, frames)
    assert result and result["protocol"] == key, (key, frames)
    profile = guide.restore_profile({**result, "enabled": True, "fields": guide.CLIMATE,
                                     "config": config, "refs": [uuid4().hex for _ in codes]})
    return profile, frames, plan, codes


class ExtendedTests(unittest.TestCase):
    def test_external_vectors_and_full_ranges(self):
        self.assertEqual(set(ac.EXTENDED), set(VECTORS))
        for key in VECTORS:
            with self.subTest(key=key):
                profile, frames, plan, codes = detect(key)
                config = profile["config"]
                self.assertEqual([frame.hex() for _, frame in frames], VECTORS[key])
                self.assertEqual(guide.resolve(profile, {"power": False}, "off", config["limits"]),
                                 {"ref": profile["refs"][-1]})
                seen = set()
                for state in profiles.targets(dict(guide=profile, limits=config["limits"])):
                    if not state["power"]:
                        continue
                    target = {"temperature": 24, **state}
                    on = guide.resolve(profile, target, "on", config["limits"])
                    adjust = guide.resolve(profile, target, "adjust", config["limits"])
                    self.assertIsNotNone(on, (key, target))
                    self.assertIsNotNone(adjust, (key, target))
                    self.assertNotIn(on["command"], seen, (key, target))
                    seen.add(on["command"])
                    for command in (on, adjust):
                        match = ac.identify(command["command"][4:])
                        self.assertTrue(match and match[0] == key, (key, target, match))
                    if key in ac.ext.TOGGLE_POWER:
                        self.assertTrue(ac.identify(on["command"][4:])[1][2] & 4)
                        self.assertFalse(ac.identify(adjust["command"][4:])[1][2] & 4)
                self.assertGreater(len(seen), 70)
                self.assertIsNone(profiles.calibrate(config, plan, [*frames[:-1], frames[1]]))
                self.assertIsNone(profiles.calibrate(config, plan, [frames[0], frames[2], *frames[2:]]))
                self.assertIsNone(profiles.calibrate(config, plan, [("gree64", b""), *frames[1:]]))
                raw = packets.read_pulses(codes[0])
                for changed in (raw[:-2], raw + raw[1:], [1] + raw[1:]):
                    self.assertIsNone(ac.identify(packets.write_pulses(changed)))
                broken = bytearray(frames[0][1])
                broken[-1] ^= 128
                self.assertIsNone(ac.identify(ac.VARIANTS[key].wire.encode(bytes(broken))))
                self.assertIsNone(guide.resolve(profile, {**plan[0]["state"], "temperature": 66},
                                                "on", config["limits"]))

    def test_hardware_limits_including_heat_and_half_degrees(self):
        for key, variant in ac.EXTENDED.items():
            with self.subTest(key=key):
                profile, _, _, _ = detect(key)
                limits = {mode: dict(low=1, high=99, step=.5 if variant.half else 1)
                          for mode in ac.MODES}
                caps = profiles.capabilities(profile, limits)
                for mode in ("cool", "heat"):
                    cap = caps[mode]
                    self.assertEqual((cap["low"], cap["high"]), (18, 32)
                                     if key == "daikin152" and mode == "cool" else variant.bounds)
                    for temp in (cap["low"], cap["low"] + cap["step"], cap["high"]):
                        state = dict(power=True, mode=mode, temperature=temp, fan="low")
                        signal = guide.resolve(profile, state, "adjust", limits)
                        self.assertEqual(ac.identify(signal["command"][4:])[0], key)
                    for temp in (cap["low"] - cap["step"], cap["high"] + cap["step"]):
                        self.assertIsNone(guide.resolve(profile, dict(state, temperature=temp), "adjust", limits))

    def test_dg11_integrity_and_clock(self):
        # DG11R2, IRremoteESP8266 ir_Kelon_test.cpp, 343-pulse example.
        original = bytes.fromhex("8306037000008d1700000080187120000000380018")
        self.assertTrue(ac.valid("kelon168", original))
        self.assertFalse(ac.valid("kelon168", original[:12] + bytes(1) + original[13:]))
        for key in ac.ext.DG11:
            profile, frames, plan, _ = detect(key)
            sample = bytearray(frames[2][1])
            sample[7] ^= 1
            frames[2] = key, ac._finish(key, sample)
            self.assertTrue(profiles.calibrate(profile["config"], plan, frames))
            sample[2] ^= 4
            frames[2] = key, ac._finish(key, sample)
            self.assertIsNone(profiles.calibrate(profile["config"], plan, frames))

    def test_sharp_auto_has_no_temperature_target(self):
        profile, _, _, _ = detect("sharp104")
        auto = [state for state in profiles.targets(dict(guide=profile, limits=profile["config"]["limits"]))
                if state.get("mode") == "auto"]
        self.assertEqual(auto, [dict(mode="auto", power=True, fan="auto")])

    def test_combined_swing_unique_target_for_each_position(self):
        for key in ac.EXTENDED.keys() & ac._VANES.keys():
            with self.subTest(key=key):
                _, frames, _, _ = detect(key)
                config, plan, _ = series(key, continuous=True, stop=True)
                values = [ac.vane(key, frames[0][1]) ^ 1, ac.vane(key, frames[0][1])]
                samples = [(key, profiles._patch(key, config, frames[1][1], "swing", step["state"], vane))
                           for step, vane in zip(plan[-3:-1], values, strict=True)]
                match = profiles.calibrate(config, plan, [*frames[:-1], *samples, frames[-1]])
                self.assertIsNotNone(match)
                self.assertIsNone(profiles.calibrate(config, plan, [*frames[:-1], *samples[:1]*2, frames[-1]]))
                profile = guide.restore_profile({**match, "enabled": True, "fields": guide.CLIMATE+["swing"],
                                                 "config": config, "refs": [uuid4().hex for _ in plan]})
                outputs = [guide.resolve(profile, {**plan[0]["state"], "swing": s}, "on", config["limits"])
                           for s in ("auto", "off")]
                self.assertTrue(all(outputs))
                self.assertNotEqual(*outputs)
                profile["calibration"]["vanes"]["auto"] = 255
                self.assertFalse(profiles.valid_profile(profile))

        self.assertFalse(profiles._valid_vanes("haier112", {"auto": 2, "off": 3}))

    def test_fujitsu_off_cannot_be_substituted_or_addressed_to_another_unit(self):
        profile, frames, plan, _ = detect("fujitsu128")
        other = bytes.fromhex("146310101002fd")
        self.assertTrue(ac.valid("fujitsu128", other))
        self.assertIsNone(profiles.calibrate(profile["config"], plan, [*frames[:-1], ("fujitsu128", other)]))
        self.assertIsNone(profiles.calibrate(profile["config"], plan, [*frames[:-1], frames[0]]))

    def test_electrolux_yal1f_uses_the_same_layout_as_gree(self):
        cfg, plan, _ = series("haier112")
        wire = packets.Wire((9000, 4000), 620, 540, 1600, (4, 4), 19000, gree=True)
        codes = [wire.encode(bytes.fromhex(b)) for b in (
            "19082050002000d0", "19092050002000e0", "19082050002000d0",
            "29082050002000d0", "39082050002000d0", "09082050002000d0", "0408205000200080")]
        frames = [ac.identify(code) for code in codes]
        self.assertEqual(profiles.calibrate(cfg, plan, frames)["protocol"], "gree64")


class RegistrationTests(unittest.IsolatedAsyncioTestCase):
    # Reuse the same HA boundary and real manager as the original wizard tests.
    setUpClass = classmethod(base.SetupTests.setUpClass.__func__)
    asyncSetUp = base.SetupTests.asyncSetUp
    run_step = base.SetupTests.run_step
    collect = base.SetupTests.collect
    apply = base.SetupTests.apply
    register = base.SetupTests.register

    async def test_all_profiles_register_reload_duplicate_and_send(self):
        for key in VECTORS:
            with self.subTest(key=key):
                await self.asyncSetUp()
                config, _, codes = series(key)
                review = await self.collect(config, codes)
                self.assertEqual(review["protocol"], key)
                await self.register()
                device = await self.apply(key)
                rows = (await self.manager.async_state_entities(self.device))["rows"]
                self.assertGreater(len(rows), 70)
                self.assertEqual(len(rows), review["states"])
                self.assertEqual(len(set(row["entity"] for row in rows)), len(rows))
                self.assertEqual(len(set(row["id"] for row in rows)), len(rows))
                caps = device["studio"]["guide"]["capabilities"]
                self.assertEqual(len(rows), 1 + sum(len(c["fans"]) * (1 + int((c["high"] - c["low"]) / c["step"])
                                                         if c["step"] else 1) for c in caps.values()))
                clone = self.manager_class(self.hass, self.manager.entry)
                await clone.async_load()
                await clone.async_sync_entities()
                self.assertEqual((await clone.async_state_entities(self.device))["rows"], rows)
                destination = await old.GuidedTests.add_emitter(self)
                await self.manager.async_duplicate(self.device, destination["id"], "Otro split", self.manager.revision)
                second = self.manager.model["emitters"][1]["devices"][0]
                duplicate = (await self.manager.async_state_entities(second["id"]))["rows"]
                self.assertEqual([r["settings"] for r in duplicate], [r["settings"] for r in rows])
                self.assertTrue(all("ir_atico_otro_split" in r["entity"] for r in duplicate))
                self.assertEqual(len(duplicate), (await self.manager.async_setup_status(second["id"]))["ready"])
                await self.manager.async_press(rows[1]["id"])
                await self.manager.async_press(duplicate[1]["id"])
                first, copied = [call[2] for call in self.hass.services.calls[-2:]]
                self.assertEqual(first["command"], copied["command"])
                self.assertNotEqual(first["entity_id"], copied["entity_id"])
                self.assertEqual(ac.identify(first["command"][4:])[0], key)
                if key in ac.ext.TOGGLE_POWER:
                    self.assertTrue(review["togglePower"])
                    self.assertEqual(rows[0]["intent"], "toggle")
                    self.assertIn("alternar_encendido", rows[0]["entity"])
                    self.assertTrue(all("ajuste" in row["entity"] for row in rows[1:]))
                    self.assertFalse(ac.identify(first["command"][4:])[1][2] & 4)
                    self.assertFalse(self.manager.model["emitters"][1]["devices"][0]["studio"]["state"]["power"])
                    await self.manager.async_press(rows[0]["id"])
                    self.assertTrue(ac.identify(self.hass.services.calls[-1][2]["command"][4:])[1][2] & 4)
                await self.manager.async_press(rows[0]["id"])
                self.assertEqual(self.hass.services.calls[-1][2]["command"], "b64:" + codes[-1])

    async def test_toshiba_separate_swing_retains_independent_keys(self):
        config, _, codes = series("toshiba72", continuous=True, stop=True)
        short = packets.Wire((4400, 4300), 580, 490, 1600, (7,), msb=True)
        swings = [short.encode(bytes.fromhex(b)) for b in ("f20d01fe210120", "f20d01fe210223")]
        review = await self.collect(config, [*codes[:-1], *swings, codes[-1]])
        self.assertEqual(review["fields"], guide.CLIMATE)
        self.assertEqual(review["independent"], 2)
        device = await self.apply("toshiba72")
        self.assertEqual(len(device["functions"]), 2)

    async def test_one_swing_key_sending_two_combined_states(self):
        key = "whirlpool191"
        _, frames, _, _ = detect(key)
        config, plan, codes = series(key, continuous=True, stop=True, toggle=True)
        samples = [ac.VARIANTS[key].wire.encode(
            profiles._patch(key, config, frames[1][1], "swing", step["state"], vane))
            for step, vane in zip(plan[-3:-1], (1, 0), strict=True)]
        review = await self.collect(config, [*codes[:-1], *samples, codes[-1]])
        self.assertEqual(review["fields"], guide.CLIMATE + ["swing"])
        self.assertEqual(review["protocol"], key)
        self.assertEqual(review["independent"], 0)
        device = await self.apply(key)
        self.assertFalse(device["studio"]["guide"]["config"]["toggle"])

    async def test_coolix_toggle_and_light(self):
        config, _, codes = series("coolix_repeat", continuous=True, stop=True, toggle=True)
        wire = ac.VARIANTS["coolix_repeat"].wire
        swing = wire.encode(bytes.fromhex("b24d6b94e01f"))
        light = wire.encode(bytes.fromhex("b54af50aa55a"))
        review = await self.collect(dict(config, extras=["light"]),
                                    [*codes[:-1], swing, swing, codes[-1], light, light])
        self.assertEqual(review["independent"], 2)
        device = await self.apply("coolix_repeat")
        self.assertEqual(device["functions"][0]["state_effect"], {"swing_toggle": True})
