"""Synthetic Home Assistant infrared endpoints. No network or physical devices."""

import asyncio
from base64 import b64decode, b64encode
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from tests import test_ac_extended as extra, test_setup_guide as ac_tests
from tests.ha_fakes import FakeHass, fake_ha_modules
from tests.helpers import DEVICE, EMITTER, FUNCTION, SOURCE, backend_module, get_function, model_fixture
from tests.test_guided import WORDS, error, lg, options

signals = backend_module("ir_signals")
TX, RX, SECOND = "c" * 32, "d" * 32, "e" * 32
PULSES = [9001, -4501, 551, -1653, 549, -549, 550]


class SignalTests(unittest.TestCase):
    def test_signed_unsigned_gaps_and_non_default_carrier(self):
        raw = signals.capture(PULSES + [-19980], 56000)
        self.assertEqual(signals.decode(raw), (PULSES + [-19980], 56000))
        self.assertEqual(signals.decode(signals.capture(list(map(abs, PULSES)), None)), (PULSES, 38000))
        with self.assertRaises(ValueError):
            signals.packet(raw)
        code = signals.packet(signals.capture(PULSES + [-19980], None))
        timings, hz = signals.decode("b64:" + code)
        self.assertEqual(hz, 38000)
        self.assertTrue(all(abs(a - b) <= 16 for a, b in zip(PULSES, timings, strict=True)))

    def test_reject_noise_malformed_frames_rf_and_repeated_packets(self):
        for frame in ([22], [500, -500, 0], [1, -800, 500], [500, -500, -550],
                      [500, -500, True], [500] * 4097, [-500, 500, -500],
                      [999999] * 3, [500, 1.5, 550], None):
            with self.subTest(frame=str(frame)[:20]), self.assertRaises(ValueError):
                signals.capture(frame, None)
        for hz in (0, 1000000, True, "38000"):
            with self.assertRaises(ValueError):
                signals.capture(PULSES, hz)
        packet = b64decode(lg.encode(WORDS[0]))
        for data in (b"", packet[:-2], packet + b"x", packet + bytes(17),
                     b"\xb2" + packet[1:], b"\x26\x01" + packet[2:],
                     b"\x26\0\x04\0\x12\x13\x14\0"):
            with self.assertRaises(ValueError):
                signals.decode("b64:" + b64encode(data).decode())
        for data in ("not-a-packet", "b64:...", "raw:null", "raw:[100,[]]"):
            with self.assertRaises((ValueError, TypeError)):
                signals.decode(data)

    def test_native_roundtrip_keeps_all_ac_profiles_recognizable(self):
        def loopback(code):
            timings, carrier = signals.decode("b64:" + code)
            captured = signals.capture(timings + [-10000], carrier)
            normalized = signals.packet(captured)
            self.assertEqual(normalized, code)
            return normalized

        for word in WORDS:
            self.assertEqual(lg.decode(loopback(lg.encode(word))), word)
        for key, variant in ac_tests.ac.VARIANTS.items():
            with self.subTest(key=key):
                if key in ac_tests.SEEDS:
                    config, plan = ac_tests.setup.plan_for(options(
                        positions=0, stop=False, continuous=False, count=len(variant.speeds),
                        automatic=variant.automatic is not None))
                    codes = ac_tests.samples(key, config)
                else:
                    config, plan, codes = extra.series(key)
                frames = [ac_tests.ac.identify(loopback(code), off_for=key if i == len(codes)-1 else None)
                          for i, code in enumerate(codes)]
                self.assertEqual(ac_tests.profiles.calibrate(config, plan, frames)["protocol"], key)


class NativeTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        with fake_ha_modules():
            cls.backend = backend_module("manager")

    def endpoint(self, uid, name, device="esp", platform="esphome", *, rx=False):
        entry = SimpleNamespace(id=uid, entity_id=name, platform=platform, device_id=device,
                                original_name=name, name=name, unique_id=uid, disabled_by=None,
                                config_entry_id="config_" + device)
        self.hass.er.entities[name] = entry
        self.hass.states.values[name] = SimpleNamespace(state="unknown", name=name, attributes={})
        if name.startswith("infrared."):
            (self.hass.ir_receivers if rx else self.hass.ir_emitters).append(name)
        return entry

    def setUp(self):
        self.hass = FakeHass()
        self.hass.config = SimpleNamespace(language="es")
        self.manager = self.backend.IRProManager(self.hass, SimpleNamespace(entry_id="entry"))
        self.tx = self.endpoint(TX, "infrared.room_tx")
        self.rx = self.endpoint(RX, "infrared.room_rx", rx=True)
        self.model = model_fixture()
        self.emitter = self.model["emitters"][0]
        self.emitter.update(sourceId=TX, receiverId=RX, name="IR room", model="Proxy")

    def add_destination(self, source=SOURCE, receiver=None):
        target = dict(id=str(uuid4()), sourceId=source, name="IR other", model="Test", devices=[])
        if receiver is not None:
            target["receiverId"] = receiver
        self.model["emitters"].append(target)
        return target

    async def start_capture(self, source=TX, *, receiver=RX, device=DEVICE, key=FUNCTION, **kwargs):
        task = asyncio.create_task(self.manager.async_learn(source, device, key, "press", **kwargs))
        await asyncio.sleep(0)
        if task.done():
            await task
        self.assertIn(receiver, self.hass.ir_listeners)
        return task

    async def capture(self, pulses=PULSES, frequency=None, source=TX, **kwargs):
        task = await self.start_capture(source, **kwargs)
        self.hass.ir_listeners[RX](SimpleNamespace(timings=pulses, modulation=frequency))
        result = await task
        self.assertFalse(self.hass.ir_listeners)
        return result["signal_ref"]

    async def bind(self, ref):
        model = self.manager.envelope()["model"]
        get_function(model)["signal_refs"] = {"press": ref}
        await self.manager.async_save_model(model, self.manager.revision)

    async def test_identity_availability_discovery_and_sensor_scope(self):
        self.endpoint("x", "infrared.duplicate", "broadlink_device", "broadlink")
        self.endpoint("y", "remote.unrelated", "other", "other")
        self.endpoint("z", "sensor.room")
        self.endpoint("w", "sensor.wrong", "other")
        for name in ("sensor.room", "sensor.wrong"):
            state = self.hass.states.values[name]
            state.state = "21" if name.endswith("room") else "23"
            state.attributes = dict(device_class="temperature", unit_of_measurement="°C")
        result = self.manager.envelope()
        self.assertEqual({e["id"] for e in result["catalog"]}, {SOURCE, TX})
        self.assertEqual({e["id"] for e in result["receivers"]}, {SOURCE, RX})
        tx = next(e for e in result["catalog"] if e["id"] == TX)
        self.assertTrue(tx["available"])
        self.assertEqual(tx["receiverId"], RX)
        self.assertEqual(tx["ambient"]["temperature"]["state"], 21)
        self.endpoint("v", "infrared.second_rx", rx=True)
        self.assertEqual(next(e for e in self.manager.catalog() if e["id"] == TX)["receiverId"], "")
        self.hass.states.values[self.tx.entity_id].state = "unavailable"
        self.assertFalse(next(e for e in self.manager.catalog() if e["id"] == TX)["available"])
        self.assertFalse(self.hass.services.calls or self.hass.ir_sent or self.hass.ir_listeners)

    async def test_disabled_broadlink_remote_does_not_hide_only_usable_emitter(self):
        other = self.endpoint("native_bl", "infrared.led", "broadlink_device", "broadlink")
        remote = self.hass.er.async_get(SOURCE)
        remote.disabled_by = "user"
        self.assertEqual({e["id"] for e in self.manager.catalog()}, {other.id, TX})
        self.emitter.update(sourceId=other.id, receiverId="")
        await self.manager.async_save_model(self.model, 0)
        remote.disabled_by = None
        self.assertEqual({e["id"] for e in self.manager.catalog()}, {other.id, TX})
        self.assertIn(SOURCE, {e["id"] for e in self.manager.envelope()["receivers"]})

    async def test_source_and_receiver_spoofing_and_send_only(self):
        for field, key in (("sourceId", RX), ("receiverId", TX), ("receiverId", "unknown"),
                           ("receiverId", "infrared.room_rx"), ("receiverId", None)):
            candidate = deepcopy(self.model)
            candidate["emitters"][0][field] = key
            with self.assertRaises(error):
                await self.manager.async_save_model(candidate, 0)
        self.emitter["receiverId"] = ""
        await self.manager.async_save_model(self.model, 0)
        with self.assertRaisesRegex(error, "Selecciona un receptor"):
            await self.manager.async_learn(TX, DEVICE, FUNCTION, "press")
        self.assertFalse(self.hass.ir_listeners or self.hass.services.calls or self.hass.ir_sent)

    async def test_native_private_capture_rename_reload_and_one_press(self):
        await self.manager.async_save_model(self.model, 0)
        ref = await self.capture(frequency=56000)
        await self.bind(ref)
        before = self.manager.envelope()["model"]
        self.assertNotIn("raw:", str(self.manager.envelope()))
        self.assertFalse(self.hass.services.calls or self.hass.ir_sent)
        old_id = self.tx.entity_id
        self.hass.er.async_update_entity(old_id, new_entity_id="infrared.renamed")
        self.hass.ir_emitters[:] = [self.tx.entity_id]
        self.hass.states.values[self.tx.entity_id] = self.hass.states.values.pop(old_id)
        manager = self.backend.IRProManager(self.hass, self.manager.entry)
        await manager.async_load()
        self.assertEqual(manager.envelope()["model"], before)
        self.hass.ir_receivers.clear()
        await manager.async_press(FUNCTION)
        (source, command), = self.hass.ir_sent
        self.assertEqual((source, command.modulation, command.repeat_count), (TX, 56000, 0))
        self.assertEqual(command.get_raw_timings(), PULSES)
        with self.assertRaisesRegex(error, "receptor seleccionado"):
            await manager.async_learn(TX, DEVICE, FUNCTION, "press")
        before["emitters"][0].pop("receiverId")
        await manager.async_save_model(before, manager.revision)
        self.assertEqual(manager.model["emitters"][0]["receiverId"], RX)
        self.assertTrue(manager.function_available(FUNCTION))
        self.hass.ir_emitters.clear()
        self.assertFalse(manager.function_available(FUNCTION))
        with self.assertRaises(error):
            await manager.async_press(FUNCTION)
        self.assertEqual(len(self.hass.ir_sent), 1)

    async def test_cancel_timeout_disconnect_and_shared_receiver(self):
        self.endpoint(SECOND, "infrared.other", "other")
        other = self.add_destination(SECOND, RX)
        other["devices"] = [dict(deepcopy(self.emitter["devices"][0]), id=str(uuid4()),
                                 functions=[], layout=None)]
        await self.manager.async_save_model(self.model, 0)
        session = self.backend.LearnSession()
        task = await self.start_capture(session=session)
        self.hass.ir_listeners[RX](SimpleNamespace(timings=[520], modulation=None))
        self.assertFalse(task.done())
        with self.assertRaisesRegex(error, "ocupado"):
            await self.manager.async_learn(SECOND, other["devices"][0]["id"], str(uuid4()), "press")
        session.cancel()
        self.assertEqual(await task, {"cancelled": True})
        self.assertFalse(self.hass.ir_listeners)
        with patch.object(self.backend, "LEARN_TIMEOUT", 0.01), self.assertRaises(error):
            await self.manager.async_learn(TX, DEVICE, FUNCTION, "press")
        self.assertFalse(self.hass.ir_listeners)
        task = await self.start_capture()
        self.emitter["receiverId"] = ""
        await self.manager.async_save_model(self.model, 1)
        self.hass.ir_listeners[RX](SimpleNamespace(timings=PULSES, modulation=None))
        with self.assertRaises(error):
            await task
        self.assertFalse(self.manager.signals)
        self.emitter["receiverId"] = RX
        await self.manager.async_save_model(self.model, 2)
        ref = await self.capture()
        task = await self.start_capture()
        await self.manager.async_unload()
        self.assertTrue(task.cancelled())
        self.assertFalse(self.hass.ir_listeners)
        self.assertEqual(list(self.manager.signals), [ref])

    async def test_explicit_mqtt_learning_uses_only_matching_device_and_unsubscribes(self):
        self.rx.platform = "mqtt"
        self.rx.unique_id = "0x123_learned_ir_timings_zigbee2mqtt"
        arm = self.endpoint("arm", "button.renamed", platform="mqtt")
        arm.unique_id = "0x123_learn_ir_code_zigbee2mqtt"
        self.endpoint("other", "button.other_learn_ir_code", "other", "mqtt").unique_id = arm.unique_id
        self.endpoint("bad", "button.bad_learn_ir_code", platform="mqtt")
        await self.manager.async_save_model(self.model, 0)
        self.assertFalse(self.hass.services.calls)
        await self.capture()
        self.assertEqual([("button", "press", {"entity_id": arm.entity_id}, True, {})], self.hass.services.calls)

        async def broken(*args):
            raise RuntimeError("private diagnostic")

        self.hass.services.hook = broken
        with self.assertRaises(error) as failure:
            await self.manager.async_learn(TX, DEVICE, FUNCTION, "press")
        self.assertNotIn("private diagnostic", str(failure.exception))
        self.assertFalse(self.hass.ir_listeners)
        self.assertEqual(len(self.manager.signals), 1)

    async def test_send_errors_are_private_and_recoverable(self):
        await self.manager.async_save_model(self.model, 0)
        await self.bind(await self.capture())
        with patch.object(self.backend.ir_native, "send", side_effect=RuntimeError("private waveform")):
            with self.assertRaises(error) as failure:
                await self.manager.async_press(FUNCTION)
            self.assertEqual(failure.exception.code, "command_failed")
            self.assertNotIn("private waveform", str(failure.exception))
        await self.manager.async_press(FUNCTION)
        self.assertEqual(len(self.hass.ir_sent), 1)

    async def test_timestamp_updates_do_not_refresh_the_page(self):
        calls = []
        self.manager.async_add_listener(lambda: calls.append(True))
        await self.manager.async_start()
        for value in ("2026-01-02T00:00:00", "unavailable"):
            await self.hass.bus.async_fire("state_changed", dict(
                entity_id=self.rx.entity_id, old_state=SimpleNamespace(state="unknown"),
                new_state=SimpleNamespace(state=value)))
            await asyncio.sleep(0)
            self.assertEqual(len(calls), int(value == "unavailable"))
        await self.manager.async_unload()

    async def test_broadlink_as_external_receiver_and_no_storage_dependency_after_learning(self):
        self.emitter["receiverId"] = SOURCE
        await self.manager.async_save_model(self.model, 0)
        with TemporaryDirectory() as path:
            self.hass.config.path = lambda *args: str(Path(path) / args[-1])
            self.hass.async_add_executor_job = asyncio.to_thread
            async def save_code(domain, service, data):
                self.assertEqual(data["entity_id"], "remote.ir_salon")
                if service == "learn_command":
                    file = Path(path) / "broadlink_remote_1cd1d7a40fb6_codes"
                    file.write_text(json.dumps({"data": {data["device"]: {
                        data["command"]: lg.encode(WORDS[0])}}}), encoding="utf-8")
                else:
                    self.assertEqual(data["num_repeats"], 0)
            self.hass.services.hook = save_code
            ref = (await self.manager.async_learn(TX, DEVICE, FUNCTION, "press"))["signal_ref"]
        self.assertEqual(len(self.hass.services.calls), 2)
        await self.bind(ref)
        self.assertFalse(self.hass.ir_sent)
        await self.manager.async_press(FUNCTION)
        self.assertEqual(self.hass.ir_sent[0][1].get_raw_timings(), signals.decode("b64:" + lg.encode(WORDS[0]))[0])

    async def test_native_receiver_to_broadlink_and_back_with_no_partial_copies(self):
        self.emitter["sourceId"] = SOURCE
        dest = self.add_destination(TX, "")
        m = self.manager
        await m.async_save_model(self.model, 0)
        ref = await self.capture(source=SOURCE)
        await self.bind(ref)
        self.assertTrue(m.signals[ref]["command"].startswith("b64:"))
        await m.async_duplicate(DEVICE, dest["id"], "Copy", m.revision)
        self.assertFalse(self.hass.services.calls or self.hass.ir_sent)
        clone = m.model["emitters"][1]["devices"][0]
        await m.async_press(clone["functions"][0]["key"])
        self.assertEqual(self.hass.ir_sent[0][0], TX)
        await m.async_press(FUNCTION)
        self.assertEqual(self.hass.services.calls[-1][2]["command"], m.signals[ref]["command"])
        before = m.envelope()
        m.signals[ref]["command"] = "b64:" + b64encode(b"\x26\x01\x04\x00abcd").decode()
        with self.assertRaisesRegex(error, "parcial"):
            await m.async_duplicate(DEVICE, dest["id"], "Incomplete", m.revision)
        self.assertEqual(m.envelope(), before)

    async def test_preserve_nonstandard_carrier_between_native_endpoints_only(self):
        self.endpoint(SECOND, "infrared.second", "other")
        tx2 = self.add_destination(SECOND, "")
        legacy = self.add_destination()
        m = self.manager
        await m.async_save_model(self.model, 0)
        await self.bind(await self.capture(frequency=56000))
        await m.async_duplicate(DEVICE, tx2["id"], "Copy", m.revision)
        clone = m.model["emitters"][1]["devices"][0]
        await m.async_press(clone["functions"][0]["key"])
        self.assertEqual(self.hass.ir_sent[-1][1].modulation, 56000)
        before = deepcopy(self.hass.storage)
        with self.assertRaisesRegex(error, "parcial"):
            await m.async_duplicate(DEVICE, legacy["id"], "Unsupported", m.revision)
        self.assertEqual(self.hass.storage, before)

    async def test_lg_native_guide_all_states_and_cross_transport_copies(self):
        destination = self.add_destination()
        self.endpoint(SECOND, "infrared.second", "other")
        again = self.add_destination(SECOND, "")
        m = self.manager
        await m.async_save_model(self.model, 0)
        device, draft, refs = str(uuid4()), {}, []
        request = dict(device_id=device, emitter_id=EMITTER, expected_revision=m.revision,
                       name="New split", icon="air-vent", language="es")
        await m.async_setup_remote(draft, dict(request, operation="plan", config=options()))
        for word in WORDS:
            frame, _ = signals.decode("b64:" + lg.encode(word))
            refs.append(await self.capture(frame, device=device, key=str(uuid4()), draft=draft))
        review = await m.async_setup_remote(draft, dict(request, operation="review", refs=refs))
        self.assertEqual(review["states"], 283)
        await m.async_setup_remote(draft, dict(request, operation="apply", refs=refs, protocol="lg2"))
        await m.async_duplicate(device, destination["id"], "Copy", m.revision)
        clone = m.model["emitters"][1]["devices"][0]
        await m.async_duplicate(clone["id"], again["id"], "Return", m.revision)
        self.assertFalse(self.hass.ir_sent or self.hass.services.calls)
        self.assertNotIn("raw:", str(m.envelope()))
        self.assertNotIn("b64:", str(m.envelope()))
        await ac_tests.SetupTests.register(self)
        all_entities = set()
        for emitter in m.model["emitters"]:
            remote = emitter["devices"][-1]
            status = await m.async_setup_status(remote["id"])
            self.assertEqual(status["ready"], status["total"])
            states = list(ac_tests.presets.buttons(emitter, remote, "es", {}))
            self.assertEqual(len(states), 283)
            all_entities.update(s["entity"] for s in states)
            for index, s in enumerate(states):
                if not index % 20:
                    await asyncio.sleep(0)
                await m.async_press(s["key"])
                if emitter["sourceId"] == SOURCE:
                    command = self.hass.services.calls[-1][2]["command"]
                    self.assertTrue(command.startswith("b64:"))
                    code = command[4:]
                else:
                    key, command = self.hass.ir_sent[-1]
                    self.assertEqual(key, emitter["sourceId"])
                    code = signals.packet(signals.capture(command.get_raw_timings(), command.modulation))
                expected = lg.climate_word({"temperature": 24, **s["settings"]},
                                           "on" if s["settings"]["power"] else "off", options())
                self.assertEqual(lg.decode(code), expected)
        self.assertEqual(len(self.hass.ir_sent), 566)
        self.assertEqual(len(self.hass.services.calls), 283)
        self.assertEqual(len(all_entities), 849)
