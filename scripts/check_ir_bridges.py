"""Offline bridge check using Core, python-miio, TinyTuya and HATasmota.

Run python -m scripts.check_ir_bridges with the optional providers installed.
Only the device, MQTT broker and community remote are simulated.
"""

import asyncio
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from hatasmota.utils import get_topic_command, get_topic_stat_result, get_topic_tele
from homeassistant.components.infrared.const import DATA_COMPONENT as INFRARED
from homeassistant.components.mqtt.models import DATA_MQTT
from homeassistant.components.remote.const import DATA_COMPONENT as REMOTE
from homeassistant.components.tasmota.discovery import DISCOVERY_DATA, TASMOTA_DISCOVERY_INSTANCE
from homeassistant.components.xiaomi_miio.remote import XiaomiMiioRemote
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import __version__
from homeassistant.helpers import device_registry as dr, entity_registry as er
from miio import ChuangmiIr
from tinytuya.Contrib.IRRemoteControlDevice import IRRemoteControlDevice

from custom_components.ir_pro import ir_codecs, ir_native, ir_signals
from custom_components.ir_pro.manager import IRProManager
from scripts.check_infrared import new_hass
from tests.helpers import DEVICE, FUNCTION, get_function, model_fixture


class VirtualBroker:
    connected = True

    def __init__(self):
        self.listeners = {}
        self.sent = []
        self.listening = asyncio.Event()

    def is_active_subscription(self, topic):
        return topic in self.listeners

    def is_pending_subscription(self, topic):
        return False

    def async_subscribe(self, topic, listener, qos, encoding, job_type=None):
        assert topic not in self.listeners and qos == 0
        self.listeners[topic] = listener
        self.listening.set()
        return lambda: self.listeners.pop(topic)

    def receive(self, topic, payload):
        self.listeners[topic](SimpleNamespace(topic=topic, retain=False, payload=payload))

    async def async_publish(self, topic, payload, qos, retain, **kwargs):
        assert not retain and qos == 0
        self.sent.append((topic, payload))
        self.receive(get_topic_stat_result(CONFIG), '{"IRSend":"Done"}')


MAC = "AABBCC112233"
CONFIG = dict(mac=MAC, hn="virtual_ir", t="room", tp=["cmnd", "stat", "tele"],
              ft="local/%id%/%prefix%/%topic%/", so={"4": 0})


async def check(folder):
    hass = await new_hass(folder)
    hass.data[INFRARED] = SimpleNamespace(entities=[], get_entity={}.get)
    remotes = {}
    hass.data[REMOTE] = SimpleNamespace(get_entity=remotes.get)
    broker = VirtualBroker()
    hass.data[DATA_MQTT] = SimpleNamespace(client=broker)
    hass.data[DISCOVERY_DATA] = {MAC: CONFIG}
    hass.data[TASMOTA_DISCOVERY_INSTANCE] = object()

    def register(domain):
        entry = ConfigEntry(
            domain=domain, title=domain, source="user", version=1, minor_version=1,
            data={}, options={}, unique_id=domain, discovery_keys={}, subentries_data=[],
        )
        hass.config_entries._entries[entry.entry_id] = entry
        return entry

    def remote(platform, entity):
        row = er.async_get(hass).async_get_or_create("remote", platform, entity.unique_id,
                                                     suggested_object_id=platform)
        entity.entity_id = row.entity_id
        remotes[row.entity_id] = entity
        hass.states.async_set(row.entity_id, "on", {"supported_features": 1})
        return row

    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=register("tasmota").entry_id, connections={("mac", MAC)}, name="Virtual Tasmota")
    frame = ir_signals.capture([9000, -4500, 560, -1690, 560], 38000)
    mi = Mock(spec=ChuangmiIr)
    mi.read.return_value = {"key": "3", "code": ir_codecs.xiaomi_payload(frame)[0]}
    xiaomi = remote("xiaomi_miio", XiaomiMiioRemote("IR", mi, "chuangmi.ir.v2-0011", 3, 10, {}))
    tuya = remote("tuya_local", SimpleNamespace(
        unique_id="demo", _device=Mock(), _receive_dp=SimpleNamespace(id=202),
        _lock=asyncio.Lock(), _extract_codes=Mock(), _async_learn_command=AsyncMock(
            return_value=IRRemoteControlDevice.pulses_to_base64([9000, 4500, 560, 1690, 560, 5000]))))
    manager = IRProManager(hass, register("ir_pro"))
    await manager.async_start()
    sources = {row["id"]: row for row in manager.catalog()}
    tasmota = "tasmota_" + device.id
    assert set(sources) == {xiaomi.id, tuya.id, tasmota}
    assert all(row["available"] and row["receiverId"] == row["id"] for row in sources.values())
    assert await ir_native.receive(hass, xiaomi) == frame
    mi.learn.assert_called_once_with(3)
    await ir_native.send(hass, xiaomi, frame)
    mi.play_raw.assert_called_once_with(*ir_codecs.xiaomi_payload(frame))
    assert ir_signals.packet(await ir_native.receive(hass, tuya)) == ir_signals.packet(frame)
    model = model_fixture()
    model["emitters"][0].update(sourceId=tasmota, receiverId=tasmota)
    await manager.async_save_model(model, 0)
    task = asyncio.create_task(manager.async_learn(tasmota, DEVICE, FUNCTION, "press"))
    await asyncio.wait_for(broker.listening.wait(), 2)
    broker.receive(get_topic_tele(CONFIG) + "RESULT",
                   '{"IrReceived":{"RawData":"+9000-4500+560-1690C","RawDataInfo":[5,5,0]}}')
    ref = (await asyncio.wait_for(task, 2))["signal_ref"]
    model = manager.envelope()["model"]
    get_function(model)["signal_refs"] = {"press": ref}
    await manager.async_save_model(model, 1)
    assert not broker.sent and not broker.listeners
    await manager.async_press(FUNCTION)
    assert broker.sent == [(get_topic_command(CONFIG) + "IRSend", ir_codecs.tasmota_payload(frame))]
    assert not broker.listeners
    await manager.async_unload()
    await hass.async_block_till_done()
    print(f"Home Assistant {__version__} passed Xiaomi, Tuya and Tasmota MQTT bridge checks.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(check(directory))
