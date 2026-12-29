"""Synthetic Wi-Fi IR devices at the Home Assistant service boundary."""

import asyncio
from base64 import b64decode, b64encode
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from tests import test_setup_guide as ac_tests
from tests.ha_fakes import FakeHass, fake_ha_modules
from tests.helpers import DEVICE, EMITTER, FUNCTION, backend_module, get_function, model_fixture
from tests.test_guided import WORDS, error, lg, options

signals = backend_module("ir_signals")
codecs = backend_module("ir_codecs")
SAMPLE = signals.capture([9000, -4500, 560, -1690, 560, -560, 560], 38000)
XIAOMI, TUYA, LED, LOCAL = "e" * 32, "f" * 32, "1" * 32, "2" * 32
TASMOTA = "tasmota_" + "3" * 32
MAC = "AABBCC112233"


def raw_frame(command=SAMPLE):
    payload = codecs.tasmota_payload(command).split(",")[1]
    count = len(signals.decode(command)[0])
    return {"IrReceived": {"RawData": payload, "RawDataInfo": [count, count, 0]}}


class Formats(unittest.TestCase):
    def test_xiaomi_nibbles_match_known_header_and_last_mark(self):
        data = bytes.fromhex("67a50500 d1000000 23010000 03090000") + bytes(52) + b"\x10\x20\x01"
        encoded = b64encode(data).decode()
        frame = signals.capture([209, -291, 209, -2307, 291], None)
        self.assertEqual(codecs.xiaomi_capture(encoded), frame)
        self.assertEqual(codecs.xiaomi_payload(frame), (encoded, 38000))
        for invalid in [data[:-1], data + b"x", data[3:], data[:-1] + b"\xff"]:
            with self.assertRaises(ValueError):
                codecs.xiaomi_capture(b64encode(invalid).decode())

    def test_xiaomi_bounded_jitter_and_distinct_pulses(self):
        timings = list(range(550, 574)) + [560]
        normalized = codecs.xiaomi_capture(codecs.xiaomi_payload(signals.capture(timings, None))[0])
        wave, _ = signals.decode(normalized)
        self.assertEqual(len(wave), len(timings))
        self.assertLess(max(abs(abs(a) - b) for a, b in zip(wave, timings, strict=True)), 13)
        with self.assertRaises(ValueError):
            codecs.xiaomi_payload(signals.capture([i * 200 for i in range(1, 18)], None))

    def test_tuya_payload_known_bytes_rf_and_limits(self):
        data = b64encode(bytes.fromhex("2823 9411 3002 9a06 3002 3002 3002 8813")).decode()
        self.assertEqual(codecs.tuya_payload(SAMPLE), data)
        for prefix in ("", "1"):
            self.assertEqual(signals.packet(codecs.tuya_capture(prefix + data)), signals.packet(SAMPLE))
        for duration in (0x237B, 0x235B):
            frame = signals.capture([duration, 4500, 560, 5000], None)
            self.assertEqual(codecs.tuya_capture(codecs.tuya_payload(frame)), frame)
        for value in (None, "rf:AAAA", "AAAA", "not a code", b64encode(b'{"code":1}').decode()):
            with self.assertRaises(ValueError):
                codecs.tuya_capture(value)
        for duration, hz in ((560, 56000), (65536, 38000)):
            with self.assertRaises(ValueError):
                codecs.tuya_payload(signals.capture([9000, -duration, 560], hz))

    def test_tasmota_signed_dictionary_old_array_truncation_and_overflow(self):
        self.assertEqual(codecs.tasmota_payload(SAMPLE), "38000,+9000-4500+560-1690CcC")
        array = [9000, 4500, 560, 1690, 560, 560, 560]
        for raw in (array, "+9000-4500+560-1690CcC"):
            self.assertEqual(codecs.tasmota_capture(dict(RawData=raw, RawDataInfo=[7, 7, 0])), SAMPLE)
        for raw in ("A+450-560", "+560bbb", "+560-560Q", "+560-560+560!", "-560+560-560"):
            with self.assertRaises(ValueError):
                codecs.tasmota_capture(dict(RawData=raw, RawDataInfo=[3, 3, 0]))
        for info in (None, [9, 7, 0], [7, 7, 1], [6, 6, 0], [7, 7, False]):
            with self.assertRaises(ValueError):
                codecs.tasmota_capture(dict(RawData=array, RawDataInfo=info))

    def test_all_guided_signal_formats(self):
        from tests import test_ac_extended as extra
        frames = [lg.encode(word) for word in WORDS]
        for key, variant in ac_tests.ac.VARIANTS.items():
            if key in ac_tests.SEEDS:
                config, _ = ac_tests.setup.plan_for(options(
                    positions=0, stop=False, continuous=False, count=len(variant.speeds),
                    automatic=variant.automatic is not None))
                frames.extend(ac_tests.samples(key, config))
            else:
                frames.extend(extra.series(key)[2])
        for frame in frames:
            command = "b64:" + frame
            for converted in (codecs.xiaomi_capture(codecs.xiaomi_payload(command)[0]),
                              codecs.tuya_capture(codecs.tuya_payload(command)),
                              codecs.tasmota_capture(raw_frame(command)["IrReceived"])):
                self.assertEqual(signals.packet(converted), frame)


class Broker:
    def __init__(self):
        self.listeners = {}
        self.sent = []
        self.ready = True
        self.response = "Done"
        self.waiters = set()

    def async_subscribe_connection_status(self, hass, changed):
        self.changed = changed
        return lambda: setattr(self, "changed", None)

    async def async_subscribe(self, hass, topic, listener, qos):
        assert qos == 0 and topic not in self.listeners
        self.listeners[topic] = listener
        return lambda: self.listeners.pop(topic)

    def async_on_subscribe_done(self, hass, topic, qos, callback):
        self.waiters.add(callback)
        if self.ready:
            callback()
        return lambda: self.waiters.remove(callback)

    def is_connected(self, hass):
        return hass.data["mqtt"].client.connected

    def emit(self, topic, event, retain=False):
        self.listeners[topic](SimpleNamespace(topic=topic, payload=json.dumps(event), retain=retain))

    async def async_publish(self, hass, topic, payload, qos, retain):
        assert self.is_connected(hass) and not retain and qos == 0
        self.sent.append((topic, payload))
        reply, = self.listeners
        assert reply.startswith("stat/")
        self.emit(reply, {"IRSend": "Done"}, retain=True)
        self.emit(reply, {"POWER": "ON"})
        if self.response is not None:
            self.emit(reply, {"IRSend": self.response})


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        modules = self.enterContext(fake_ha_modules())
        self.backend = backend_module("manager")
        self.hass = hass = FakeHass()
        hass.config = SimpleNamespace(language="es")
        self.manager = self.backend.IRProManager(hass, SimpleNamespace(entry_id="entry"))
        hass.async_add_executor_job = asyncio.to_thread
        self.entities = {}
        hass.data["remote"] = SimpleNamespace(get_entity=self.entities.get)
        self.xiaomi = SimpleNamespace(device=Mock(), slot=7)
        self.xiaomi.device.read.return_value = {"key": "7", "code": codecs.xiaomi_payload(SAMPLE)[0]}
        self.register(XIAOMI, "xiaomi_miio", self.xiaomi, "chuangmi.ir.v2-0011", device=None)
        self.tuya = SimpleNamespace(
            _lock=asyncio.Lock(), _receive_dp=SimpleNamespace(id=202), _device=Mock(),
            _extract_codes=Mock(), _async_learn_command=AsyncMock(return_value=codecs.tuya_payload(SAMPLE)))
        self.register(TUYA, "tuya_local", self.tuya, "tuya_remote", device="tuya_wifi")
        self.register(LED, "tuya_local", None, "tuya_led", device="tuya_wifi")
        self.local = SimpleNamespace(
            _lock=asyncio.Lock(), _last_code=None, _event=asyncio.Event(), send_signal=AsyncMock())
        self.register(LOCAL, "localtuya", self.local, "local", device="other")
        self.mqtt = Broker()
        modules["homeassistant.components"].mqtt = self.mqtt
        hass.data["mqtt"] = SimpleNamespace(client=SimpleNamespace(connected=True))
        self.config = dict(t="ir_room", mac=MAC, tp=["cmnd", "stat", "tele"], ft="%prefix%/%topic%/", so={"4": 0})
        hass.data["tasmota_discovery_instance"] = object()
        hass.data["tasmota_discovery_data"] = {MAC: self.config}
        hass.config_entries = SimpleNamespace(async_entries=lambda domain, **kw: [SimpleNamespace(entry_id=domain)])
        self.device = SimpleNamespace(
            id=TASMOTA.removeprefix("tasmota_"), name="Tasmota IR", name_by_user=None,
            disabled_by=None, identifiers=set(), connections={("mac", "aa:bb:cc:11:22:33")}, config_entry_id="tasmota")
        hass.dr.entries[self.device.id] = self.device

    def register(self, key, platform, entity, uid, device):
        name = "remote." if entity else "infrared."
        name += platform + "_" + key[0]
        self.hass.er.entities[name] = SimpleNamespace(
            id=key, entity_id=name, platform=platform, unique_id=uid, disabled_by=None, name=name,
            device_id=device, config_entry_id="c_" + platform)
        if entity:
            entity.unique_id = uid
            self.entities[name] = entity
        else:
            self.hass.ir_emitters.append(name)
        self.hass.states.values[name] = SimpleNamespace(
            state="on", name=name, attributes={"supported_features": 3 if entity else 0})

    async def configure(self, tx, rx, others=()):
        model = model_fixture()
        model["emitters"][0].update(sourceId=tx, receiverId=rx, name="Test", model="IR")
        for other in others:
            model["emitters"].append(dict(id=str(uuid4()), sourceId=other, receiverId="", name="IR " + other[0],
                                          model="IR", devices=[]))
        await self.manager.async_save_model(model, 0)

    async def bind(self, ref):
        model = self.manager.envelope()["model"]
        get_function(model)["signal_refs"] = {"press": ref}
        await self.manager.async_save_model(model, self.manager.revision)

    async def learn(self, source, **kw):
        return (await self.manager.async_learn(source, DEVICE, FUNCTION, "press", **kw))["signal_ref"]

    async def test_real_id_pairing_deduplication_and_no_generic_remotes(self):
        self.register("non_ir", "xiaomi_miio", SimpleNamespace(device=Mock()), "robot", None)
        self.register("unknown", "localtuya", SimpleNamespace(), "plug", None)
        env = self.manager.envelope()
        by_id = {row["id"]: row for row in env["catalog"]}
        self.assertEqual(by_id[LED]["receiverId"], TUYA)
        self.assertNotIn(TUYA, by_id)
        self.assertNotIn("non_ir", by_id)
        self.assertNotIn("unknown", by_id)
        for key in (XIAOMI, LOCAL, TASMOTA):
            self.assertEqual(by_id[key]["receiverId"], key)
        self.assertEqual(by_id[XIAOMI]["bridge"], "xiaomi_miio")
        self.assertNotIn("cmnd/", str(env))
        self.assertFalse(self.hass.services.calls or self.mqtt.sent)
        with patch.object(self.tuya, "_device", None), patch.object(self.xiaomi, "slot", 0):
            receivers = {row["id"] for row in self.manager.envelope()["receivers"]}
        self.assertNotIn(TUYA, receivers)
        self.assertNotIn(XIAOMI, receivers)
        self.hass.ir_emitters.clear()
        await self.configure(TUYA, TUYA)
        self.hass.ir_emitters.append(self.hass.er.async_get(LED).entity_id)
        by_id = {row["id"] for row in self.manager.catalog()}
        self.assertIn(TUYA, by_id)
        self.assertNotIn(LED, by_id)

    async def test_tuya_local_borrow_receiver_and_abort_cross_device_echo(self):
        await self.configure(XIAOMI, TUYA, [LED])
        ref = await self.learn(XIAOMI)
        self.tuya._device.anticipate_property_value.assert_called_once_with(202, None)
        await self.bind(ref)
        self.assertNotIn("raw:", str(self.manager.envelope()))
        self.assertFalse(self.hass.services.calls or self.hass.ir_sent)
        await self.manager.async_press(FUNCTION)
        self.xiaomi.device.play_raw.assert_called_once_with(*codecs.xiaomi_payload(SAMPLE))
        self.assertEqual(self.manager._lock_key(TUYA), self.manager._lock_key(LED))
        self.tuya._async_learn_command.return_value = "rf:bad"
        with self.assertRaises(error):
            await self.learn(XIAOMI)
        self.assertEqual(len(self.manager.signals), 1)
        self.assertFalse(self.tuya._lock.locked())

    async def test_tuya_remote_alone_sends_once_and_no_alternate_target(self):
        self.hass.ir_emitters.clear()
        await self.configure(TUYA, TUYA)
        await self.bind(await self.learn(TUYA))
        await self.manager.async_press(FUNCTION)
        call, = self.hass.services.calls
        self.assertEqual(call[2]["command"], ["b64:" + codecs.tuya_payload(SAMPLE)])
        self.assertEqual(call[2]["num_repeats"], 1)
        self.tuya.unique_id = "replaced"
        with self.assertRaises(error):
            await self.manager.async_press(FUNCTION)
        self.assertEqual(len(self.hass.services.calls), 1)

    async def test_localtuya_ignores_stale_event_cancels_then_retries(self):
        await self.configure(LOCAL, LOCAL)
        self.local._last_code = "old"
        self.local._event.set()
        session = self.backend.LearnSession()
        task = asyncio.create_task(self.manager.async_learn(LOCAL, DEVICE, FUNCTION, "press", session=session))
        await asyncio.sleep(0)
        session.cancel()
        self.assertEqual(await task, {"cancelled": True})
        self.assertFalse(self.local._lock.locked())
        self.local.send_signal.assert_awaited_with("study_exit", rf=False)
        task = asyncio.create_task(self.learn(LOCAL))
        await asyncio.sleep(0)
        self.local._last_code = codecs.tuya_payload(SAMPLE)
        self.local._event.set()
        await self.bind(await task)
        await self.manager.async_press(FUNCTION)
        call, = self.hass.services.calls
        self.assertEqual(call[2]["device"], "raw_b64")
        self.assertEqual(call[2]["command"], [self.local._last_code])

    async def test_xiaomi_timeout_poll_wrong_slot_rename_and_error_recovery(self):
        await self.configure(XIAOMI, XIAOMI)
        d = self.xiaomi.device
        good = d.read.return_value
        d.read.side_effect = [{"key": 3, "code": good["code"]}, {"error": {"code": -5003}},
                              {"error": {"code": -5002}}, good]
        with self.assertRaises(error):
            await self.learn(XIAOMI)
        self.assertFalse(self.manager.signals)
        with patch("asyncio.sleep", new=AsyncMock()):
            ref = await self.learn(XIAOMI)
        self.assertEqual(d.learn.call_count, 3)
        d.read.assert_called_with(7)
        await self.bind(ref)
        await self.manager.async_unload()
        self.manager = self.backend.IRProManager(self.hass, self.manager.entry)
        await self.manager.async_load()
        old_id = self.hass.er.async_get(XIAOMI).entity_id
        new_id = "remote.new_name"
        self.hass.er.async_update_entity(old_id, new_entity_id=new_id)
        self.hass.states.values[new_id] = self.hass.states.values.pop(old_id)
        self.entities[new_id] = self.entities.pop(old_id)
        d.play_raw.assert_not_called()
        d.play_raw.side_effect = [OSError("private"), None]
        with self.assertRaises(error) as failure:
            await self.manager.async_press(FUNCTION)
        self.assertNotIn("private", str(failure.exception))
        await self.manager.async_press(FUNCTION)
        self.assertEqual(d.play_raw.call_count, 2)

    async def test_xiaomi_rejected_learn_never_reads_an_old_capture(self):
        await self.configure(XIAOMI, XIAOMI)
        d = self.xiaomi.device
        d.learn.return_value = {"error": {"code": -1}}
        with self.assertRaises(error):
            await self.learn(XIAOMI)
        d.read.assert_not_called()
        self.assertFalse(self.manager.signals)
        d.learn.return_value = ["ok"]
        await self.bind(await self.learn(XIAOMI))
        for reply in (False, {"error": {"code": -1}}):
            d.play_raw.return_value = reply
            with self.assertRaises(error):
                await self.manager.async_press(FUNCTION)
        self.assertEqual(d.play_raw.call_count, 2)

    async def test_snapshot_is_shared_only_during_one_notification(self):
        await self.configure(TASMOTA, TASMOTA)
        await self.manager.async_start()
        checks = []
        for _ in range(120):
            self.manager.async_add_listener(lambda: checks.append(self.manager.function_available(FUNCTION)), preset=True)
        with patch.object(self.manager, "_source", wraps=self.manager._source) as source:
            await self.hass.bus.async_fire("device_registry_updated", {"device_id": self.device.id})
            await asyncio.sleep(0)
            self.assertEqual(len(checks), 120)
            self.assertEqual(source.call_count, 1)
            self.hass.data["mqtt"].client.connected = False
            with self.assertRaises(error):
                await self.learn(TASMOTA)
            self.assertEqual(source.call_count, 2)
        self.assertFalse(self.mqtt.sent or self.mqtt.listeners)
        await self.manager.async_unload()
        self.assertIsNone(self.mqtt.changed)

    async def test_tasmota_device_scope_rejects_spoofing_and_topic_collisions(self):
        for config in (dict(t="#"), dict(ft="%prefix%/"), dict(t="tasmotas"), dict(t="+"),
                       dict(tp=["one", "one", "one"]), dict(tp="abc"), dict(t=""), dict(mac="bad"),
                       dict(ft="%hostname%/%prefix%/")):
            with patch.dict(self.config, config), self.assertRaises(error):
                await self.configure(TASMOTA, TASMOTA)
        other = "AA0000000022"
        rows = self.hass.data["tasmota_discovery_data"]
        with patch.dict(rows, {other: dict(self.config, mac=other)}), self.assertRaises(error):
            await self.configure(TASMOTA, TASMOTA)
        with self.assertRaises(error):
            await self.configure("tasmota_forged", TASMOTA)
        self.assertFalse(self.mqtt.sent or self.mqtt.listeners)
        await self.configure(TASMOTA, TASMOTA)
        emitter = self.manager.model["emitters"][0]
        self.assertEqual(self.manager.device_fields(emitter, emitter["devices"][0])["via_device_id"], self.device.id)
        self.hass.data["mqtt"].client.connected = False
        with self.assertRaises(error):
            await self.learn(TASMOTA)
        self.assertFalse(self.mqtt.listeners)
        self.hass.data["mqtt"].client.connected = True
        self.hass.data.pop("tasmota_discovery_instance")
        with self.assertRaises(error):
            await self.learn(TASMOTA)

    async def test_tasmota_capture_reply_is_scoped_cancel_discard_retained_and_incomplete(self):
        await self.configure(TASMOTA, TASMOTA)
        session = self.backend.LearnSession()
        task = asyncio.create_task(self.manager.async_learn(TASMOTA, DEVICE, FUNCTION, "press", session=session))
        await asyncio.sleep(0)
        topic = "tele/ir_room/RESULT"
        self.mqtt.emit(topic, raw_frame(), retain=True)
        self.mqtt.emit(topic, {"POWER": "OFF"})
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        session.cancel()
        self.assertEqual(await task, {"cancelled": True})
        self.assertFalse(self.mqtt.listeners)
        for event, message in (({"IrReceived": {}}, "SetOption58"), (
                {"IrReceived": {"RawData": "+500-500A", "RawDataInfo": [8, 3, 0]}}, "incompleta")):
            task = asyncio.create_task(self.learn(TASMOTA))
            await asyncio.sleep(0)
            self.mqtt.emit(topic, event)
            with self.assertRaisesRegex(error, message):
                await task
            self.assertFalse(self.manager.signals or self.mqtt.listeners)
        task = asyncio.create_task(self.learn(TASMOTA))
        await asyncio.sleep(0)
        self.mqtt.emit(topic, raw_frame())
        await self.bind(await task)
        self.assertFalse(self.mqtt.sent or self.mqtt.listeners)
        self.mqtt.response = "Invalid JSON"
        with self.assertRaisesRegex(error, "confirmado"):
            await self.manager.async_press(FUNCTION)
        self.assertEqual(len(self.mqtt.sent), 1)
        self.assertFalse(self.mqtt.listeners or self.mqtt.waiters)
        self.mqtt.response = "Done"
        await self.manager.async_press(FUNCTION)
        self.assertEqual(self.mqtt.sent[-1], ("cmnd/ir_room/IRSend", codecs.tasmota_payload(SAMPLE)))

    async def test_tasmota_custom_topics_ack_timeout_and_cleanup_on_unload(self):
        self.config.update(ft="house/%topic%/%prefix%/", so={"4": 1})
        await self.configure(TASMOTA, TASMOTA)
        task = asyncio.create_task(self.learn(TASMOTA))
        await asyncio.sleep(0)
        self.mqtt.emit("house/ir_room/tele/IRRECEIVED", raw_frame())
        await self.bind(await task)
        self.mqtt.ready = False
        with patch.object(self.backend, "LEARN_TIMEOUT", 0.02), self.assertRaises(error):
            await self.manager.async_press(FUNCTION)
        self.assertFalse(self.mqtt.sent or self.mqtt.listeners or self.mqtt.waiters)
        self.mqtt.ready = True
        self.mqtt.response = None
        self.mqtt.async_publish = AsyncMock()
        task = asyncio.create_task(self.manager.async_press(FUNCTION))
        await asyncio.sleep(0)
        self.assertIn("house/ir_room/stat/IRSEND", self.mqtt.listeners)
        self.mqtt.emit("house/ir_room/stat/IRSEND", {"IRSend": "Done"})
        await task
        self.mqtt.async_publish.assert_awaited_once()
        task = asyncio.create_task(self.learn(TASMOTA))
        await asyncio.sleep(0)
        await self.manager.async_unload()
        self.assertTrue(task.cancelled())
        self.assertFalse(self.mqtt.listeners or self.mqtt.waiters)

    async def test_copy_incompatible_carrier_fails_atomically(self):
        await self.configure(XIAOMI, XIAOMI, [LED])
        ref = await self.learn(XIAOMI)
        await self.bind(ref)
        self.manager.signals[ref]["command"] = signals.capture([9000, -4500, 560], 56000)
        before = deepcopy(self.manager.model)
        dest = before["emitters"][1]
        with self.assertRaisesRegex(error, "formato"):
            await self.manager.async_duplicate(DEVICE, dest["id"], "Copy", self.manager.revision)
        self.assertEqual(before, self.manager.model)
        self.assertEqual(len(self.manager.signals), 1)

    async def test_guide_xiaomi_to_tuya_to_tasmota_full_automation_matrix(self):
        # Use simulated devices and check every generated action independently.
        await self.configure(XIAOMI, XIAOMI, [LED, TASMOTA])
        manager = self.manager
        device, draft, refs = str(uuid4()), {}, []
        request = dict(device_id=device, emitter_id=EMITTER, expected_revision=manager.revision,
                       name="New split", icon="air-vent", language="es")
        await manager.async_setup_remote(draft, dict(request, operation="plan", config=options()))
        for word in WORDS:
            code, _ = codecs.xiaomi_payload("b64:" + lg.encode(word))
            self.xiaomi.device.read.return_value = {"key": "7", "code": code}
            capture = await manager.async_learn(XIAOMI, device, str(uuid4()), "press", draft=draft)
            refs.append(capture["signal_ref"])
        review = await manager.async_setup_remote(draft, dict(request, operation="review", refs=refs))
        self.assertEqual(review["states"], 283)
        await manager.async_setup_remote(draft, dict(request, operation="apply", refs=refs, protocol="lg2"))
        for index in (1, 2):
            destination = manager.model["emitters"][index]
            await manager.async_duplicate(device, destination["id"], "AC " + str(index), manager.revision)
            device = manager.model["emitters"][index]["devices"][-1]["id"]
        self.assertFalse(self.hass.ir_sent or self.hass.services.calls or self.mqtt.sent)
        self.xiaomi.device.play_raw.assert_not_called()
        await ac_tests.SetupTests.register(self)
        all_entities = set()
        for emitter in manager.model["emitters"]:
            remote = emitter["devices"][-1]
            states = list(ac_tests.presets.buttons(emitter, remote, "es", {}))
            self.assertEqual(len(states), 283)
            all_entities.update(s["entity"] for s in states)
            for i, state in enumerate(states):
                if i % 20 == 0:
                    await asyncio.sleep(0)
                await manager.async_press(state["key"])
                if emitter["sourceId"] == XIAOMI:
                    frame, hz = self.xiaomi.device.play_raw.call_args.args
                    self.assertEqual(hz, 38000)
                    code = codecs.xiaomi_capture(frame)
                elif emitter["sourceId"] == LED:
                    tx, raw = self.hass.ir_sent[-1]
                    self.assertEqual(tx, LED)
                    code = signals.capture(raw.get_raw_timings(), raw.modulation)
                else:
                    topic, payload = self.mqtt.sent[-1]
                    self.assertEqual(topic, "cmnd/ir_room/IRSend")
                    code = signals.capture(codecs._expand_tasmota(payload.split(",")[1]), None)
                expected = lg.climate_word({"temperature": 24, **state["settings"]},
                                           "on" if state["settings"]["power"] else "off", options())
                self.assertEqual(lg.decode(signals.packet(code)), expected)
        self.assertEqual(len(all_entities), 849)
        self.assertEqual((self.xiaomi.device.play_raw.call_count, len(self.hass.ir_sent), len(self.mqtt.sent)),
                         (283, 283, 283))
        self.assertFalse(self.mqtt.listeners or self.mqtt.waiters)
