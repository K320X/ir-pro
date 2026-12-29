"""Local IR bridges whose HA remote service does not return the learned frame."""

import asyncio

from . import ir_codecs

TUYA = ("tuya_local", "localtuya")
XIAOMI = "xiaomi_miio"
_MODELS = ("chuangmi.ir.v2", "chuangmi.remote.v2", "chuangmi.remote.h102a03",
           "chuangmi.remote.h102c01", "chuangmi-remote-h102a03")


def _remote(hass, entry):
    # Core's remote component owns the authenticated instance. Never copy a token,
    # scan notifications for codes or guess a host from a user-supplied name.
    component = hass.data.get("remote")
    entity = component.get_entity(entry.entity_id) if component else None
    if entity is not None and entry.unique_id and getattr(entity, "unique_id", None) == entry.unique_id:
        return entity
    return None


def supported(hass, entry, *, learn=False):
    if not entry.entity_id.startswith("remote.") or entry.platform not in (*TUYA, XIAOMI):
        return False
    entity = _remote(hass, entry)
    if entity is None:
        return False
    if entry.platform == XIAOMI:
        if not entry.unique_id.startswith(tuple(model + "-" for model in _MODELS)):
            return False
        if learn and (type(getattr(entity, "slot", None)) is not int or not 1 <= entity.slot <= 1000000):
            return False
        methods = ("learn", "read") if learn else ("play_raw",)
        return all(callable(getattr(getattr(entity, "device", None), method, None)) for method in methods)
    if entry.platform == "tuya_local":
        if learn:
            return (getattr(getattr(entity, "_receive_dp", None), "id", None) is not None
                    and callable(getattr(getattr(entity, "_device", None), "anticipate_property_value", None))
                    and callable(getattr(entity, "_async_learn_command", None))
                    and isinstance(getattr(entity, "_lock", None), asyncio.Lock))
        return callable(getattr(entity, "_extract_codes", None))
    # LocalTuya forks differ. Only the raw_b64 variant implements this contract.
    return (callable(getattr(entity, "send_signal", None))
            and hasattr(entity, "_last_code")
            and isinstance(getattr(entity, "_event", None), asyncio.Event)
            and isinstance(getattr(entity, "_lock", None), asyncio.Lock))


async def _device_call(hass, method, *args):
    """Keep the per-device lock until the blocking miIO call actually returns."""
    job = asyncio.ensure_future(hass.async_add_executor_job(method, *args))
    try:
        reply = await asyncio.shield(job)
    except asyncio.CancelledError:
        await asyncio.gather(job, return_exceptions=True)
        raise
    if reply is False:
        raise ValueError("miIO rejected the command")
    return reply


async def _xiaomi_learn(hass, entity):
    device, slot = entity.device, entity.slot

    async def start():
        reply = await _device_call(hass, device.learn, slot)
        if isinstance(reply, dict) and reply.get("error"):
            raise ValueError("Xiaomi learning rejected")

    await start()
    while True:
        try:
            result = await _device_call(hass, device.read, slot)
        except Exception as err:
            # python-miio raises DeviceError for some firmware replies.
            if getattr(err, "code", None) not in (-5002, -5003):
                raise
            result = {"error": {"code": err.code}}
        if not isinstance(result, dict):
            raise ValueError("Invalid miIO response")
        if result.get("code"):
            if str(result.get("key", slot)) != str(slot):
                raise ValueError("Unexpected Xiaomi slot")
            return ir_codecs.xiaomi_capture(result["code"])
        error = result.get("error", {})
        expired = error.get("code") == -5003 or error.get("message") == "learn timeout"
        if error and not expired and error.get("code") != -5002:
            raise ValueError("Xiaomi learning failed")
        await asyncio.sleep(1)
        if expired:
            await start()


async def receive(hass, entry):
    entity = _remote(hass, entry)
    if entity is None:
        raise ValueError("IR receiver changed")
    if entry.platform == XIAOMI:
        return await _xiaomi_learn(hass, entity)
    if entity._lock.locked():
        raise ValueError("Tuya receiver busy")
    if entry.platform == "tuya_local":
        # Reuse the provider's single IR capture including its study_exit finally.
        # The public batch method saves to a second store, returning no data.
        async with entity._lock:
            # A previous HA session may still have the last value cached.
            entity._device.anticipate_property_value(entity._receive_dp.id, None)
            code = await entity._async_learn_command("IR Pro", is_rf=False)
    else:
        # Use the same event as LocalTuya's batch method, without saving a
        # temporary command to its shared code store or reading stale events.
        async with entity._lock:
            entity._event.clear()
            try:
                await entity.send_signal("study", rf=False)
                await asyncio.wait_for(entity._event.wait(), 30)
                code = entity._last_code
            finally:
                entity._event.clear()
                await entity.send_signal("study_exit", rf=False)
    return ir_codecs.tuya_capture(code)


async def send(hass, entry, command):
    entity = _remote(hass, entry)
    if entity is None:
        raise ValueError("IR transmitter changed")
    if entry.platform == XIAOMI:
        # Core's XiaomiMiioRemote.send_command logs device errors and returns
        # success. Use its already configured client so a failure reaches IR Pro.
        payload, frequency = ir_codecs.xiaomi_payload(command)
        reply = await _device_call(hass, entity.device.play_raw, payload, frequency)
        if isinstance(reply, dict) and reply.get("error"):
            raise ValueError("Xiaomi send rejected")
        return
    code = ir_codecs.tuya_payload(command)
    args = {"entity_id": entry.entity_id, "command": ["b64:" + code], "num_repeats": 1}
    if entry.platform == "localtuya":
        args.update(device="raw_b64", command=[code])
    await hass.services.async_call("remote", "send_command", args, blocking=True)
