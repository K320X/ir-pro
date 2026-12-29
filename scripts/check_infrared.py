"""Offline checks with installed Home Assistant Core and two virtual IR endpoints.

Run from the repository root with python -m scripts.check_infrared. Uses a new
temporary config directory and never starts a server or calls real hardware.
"""

import asyncio
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from homeassistant import core
from homeassistant.components import infrared
from homeassistant.components.infrared.const import DATA_COMPONENT
from homeassistant.config_entries import ConfigEntries, ConfigEntry
from homeassistant.const import __version__
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.ir_pro.manager import IRProManager
from tests.helpers import DEVICE, FUNCTION, get_function, model_fixture


class VirtualEmitter(infrared.InfraredEmitterEntity):
    """Record commands delivered by Core's infrared dispatch."""

    def __init__(self):
        self.sent = []

    async def async_send_command(self, command):
        assert isinstance(command, infrared.InfraredCommand)
        self.sent.append((command.get_raw_timings(), command.modulation, command.repeat_count))

    def async_write_ha_state(self):
        self.hass.states.async_set(self.entity_id, self.state or "unknown")


class VirtualReceiver(infrared.InfraredReceiverEntity):
    """Feed synthetic frames to Core's actual receiver subscription callbacks."""

    def async_write_ha_state(self):
        self.hass.states.async_set(self.entity_id, self.state or "unknown")

    def capture(self, frame):
        self._handle_received_signal(infrared.InfraredReceivedSignal(timings=frame))


async def new_hass(folder):
    hass = core.HomeAssistant(folder)
    hass.config_entries = ConfigEntries(hass, {})
    await hass.config_entries.async_initialize()
    dr.async_setup(hass)
    await dr.async_load(hass, load_empty=True)
    await er.async_load(hass, load_empty=True)
    return hass


async def check(folder):
    hass = await new_hass(folder)
    # Supply just the component lookup table. Use public Core IR helpers,
    # registry, state machine and storage, without starting integrations.
    entities = {}
    hass.data[DATA_COMPONENT] = SimpleNamespace(entities=entities.values(), get_entity=entities.get)
    tx, rx = VirtualEmitter(), VirtualReceiver()
    for name, endpoint in (("virtual_tx", tx), ("virtual_rx", rx)):
        row = er.async_get(hass).async_get_or_create("infrared", "virtual", name, suggested_object_id=name)
        endpoint.hass, endpoint.entity_id = hass, row.entity_id
        entities[row.entity_id] = endpoint
        endpoint.async_write_ha_state()
    entry = ConfigEntry(
        domain="ir_pro", title="IR Pro", source="user", version=1, minor_version=1,
        data={}, options={}, unique_id="demo", discovery_keys={}, subentries_data=[],
    )
    hass.config_entries._entries[entry.entry_id] = entry
    manager = IRProManager(hass, entry)
    data = manager.envelope()
    assert len(data["catalog"]) == len(data["receivers"]) == 1
    tx_id = data["catalog"][0]["id"]
    model = model_fixture()
    model["emitters"][0].update(sourceId=tx_id, receiverId=data["receivers"][0]["id"])
    await manager.async_save_model(model, 0)
    await manager.async_start()
    task = asyncio.create_task(manager.async_learn(tx_id, DEVICE, FUNCTION, "press"))
    await asyncio.sleep(0)
    frame = [9001, -4502, 551, -560, 560, -1690, 558]
    rx.capture(frame)
    ref = (await asyncio.wait_for(task, 2))["signal_ref"]
    model = manager.envelope()["model"]
    get_function(model)["signal_refs"] = {"press": ref}
    await manager.async_save_model(model, 1)
    await manager.async_unload()
    reloaded = IRProManager(hass, entry)
    await reloaded.async_load()
    assert not tx.sent
    await reloaded.async_press(FUNCTION)
    assert tx.sent == [(frame, 38000, 0)]
    assert "raw:" not in str(reloaded.envelope())
    await reloaded.async_unload()
    await hass.async_block_till_done()
    print(f"Home Assistant {__version__} passed discovery, learning, storage, reload and one IR send.")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(check(directory))
