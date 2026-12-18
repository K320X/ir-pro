"""Authenticated and validated WebSocket commands for the IR Pro panel."""

import asyncio
import logging

import probatio
from homeassistant.components import websocket_api

from .const import DOMAIN
from .errors import IRProError
from .localization import localize_message, localize_result
from .manager import LearnSession

_LOGGER = logging.getLogger(__name__)


class _SetupDraft(dict):
    """The subscription callback owns and expires the in-memory draft."""

    def __call__(self):
        self.clear()


async def _run(hass, connection, msg, operation) -> None:
    # The panel sends its user's HA language. Older clients and unsupported
    # languages use English, as with the native integration translations.
    # Never store a user's locale in the model or in shared manager state.
    language = msg.get("language", "en")
    if not connection.user or not connection.user.is_admin:
        connection.send_error(msg["id"], "permission_denied", localize_message("Solo los administradores pueden realizar esta operación.", language))
        return
    manager = hass.data.get(DOMAIN, {}).get("manager")
    if manager is None:
        connection.send_error(msg["id"], "not_loaded", localize_message("IR Pro no está cargado.", language))
        return
    try:
        result = await operation(manager)
    except IRProError as err:
        connection.send_error(msg["id"], err.code, err.localized_message(language))
    except Exception:
        _LOGGER.exception("Unexpected IR Pro WebSocket error")
        connection.send_error(msg["id"], "unknown_error", localize_message("No se ha podido completar la operación.", language))
    else:
        connection.send_result(msg["id"], localize_result(result, language))


@websocket_api.websocket_command({"type": "ir_pro/get", probatio.Optional("language"): str})
@websocket_api.async_response
async def ws_get(hass, connection, msg):
    async def get(manager):
        return manager.envelope()
    await _run(hass, connection, msg, get)


@websocket_api.websocket_command({
    "type": "ir_pro/state_entities", probatio.Optional("language"): str, probatio.Required("device_id"): str,
})
@websocket_api.async_response
async def ws_state_entities(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_state_entities(msg["device_id"]))


@websocket_api.websocket_command({"type": "ir_pro/subscribe", probatio.Optional("language"): str})
@websocket_api.async_response
async def ws_subscribe(hass, connection, msg):
    async def subscribe(manager):
        def send_update():
            if connection.user and connection.user.is_admin:
                connection.send_event(msg["id"], manager.envelope())

        connection.subscriptions[msg["id"]] = manager.async_add_listener(send_update)
        return {"subscribed": True}
    await _run(hass, connection, msg, subscribe)


@websocket_api.websocket_command({
    "type": "ir_pro/duplicate", probatio.Optional("language"): str,
    probatio.Required("device_id"): str, probatio.Required("emitter_id"): str,
    probatio.Required("name"): str, probatio.Required("expected_revision"): int,
})
@websocket_api.async_response
async def ws_duplicate(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_duplicate(
        msg["device_id"], msg["emitter_id"], msg["name"], msg["expected_revision"]))


@websocket_api.websocket_command({
    "type": "ir_pro/save", probatio.Optional("language"): str, probatio.Required("model"): dict,
    probatio.Required("expected_revision"): int,
    probatio.Optional("entity_renames"): dict,
})
@websocket_api.async_response
async def ws_save(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_save_model(msg["model"], msg["expected_revision"], **({"entity_renames": msg["entity_renames"]} if "entity_renames" in msg else {})))


@websocket_api.websocket_command({
    "type": "ir_pro/learn", probatio.Optional("language"): str, probatio.Required("source_id"): str,
    probatio.Required("device_id"): str, probatio.Required("function_key"): str,
    probatio.Required("signal"): probatio.In(["press", "on", "off"]),
    probatio.Optional("capture_id"): str, probatio.Optional("setup"): bool,
})
@websocket_api.async_response
async def ws_learn(hass, connection, msg):
    async def learn(manager):
        args = msg["source_id"], msg["device_id"], msg["function_key"], msg["signal"]
        draft = {}
        if msg.get("setup"):
            cleanup = connection.subscriptions.get((DOMAIN, "setup"))
            if not cleanup or "capture_id" not in msg:
                raise IRProError("invalid_model", "El estado del mando no es válido.")
            draft = {"draft": cleanup}
        if "capture_id" not in msg:  # Older panels
            return await manager.async_learn(*args)
        key = (DOMAIN, "learn", msg["capture_id"])
        if key in connection.subscriptions:
            raise IRProError("busy", "El emisor está ocupado. Espera a que termine la operación.")
        session = LearnSession()
        # HA also invokes this callback if the client disconnects.
        connection.subscriptions[key] = session.cancel
        try:
            return await manager.async_learn(*args, session=session, **draft)
        finally:
            connection.subscriptions.pop(key, None)

    await _run(hass, connection, msg, learn)


@websocket_api.websocket_command({
    "type": "ir_pro/cancel_learn", probatio.Optional("language"): str,
    probatio.Required("capture_id"): str,
})
@websocket_api.async_response
async def ws_cancel_learn(hass, connection, msg):
    async def cancel(_manager):
        stop = connection.subscriptions.get((DOMAIN, "learn", msg["capture_id"]))
        task = stop() if stop else None
        if task is not None:
            await asyncio.wait({task})
        return {"cancelled": task is not None}

    await _run(hass, connection, msg, cancel)


@websocket_api.websocket_command({
    "type": "ir_pro/test_signal", probatio.Optional("language"): str, probatio.Required("signal_ref"): str,
})
@websocket_api.async_response
async def ws_test_signal(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_test_signal(msg["signal_ref"]))


@websocket_api.websocket_command({
    "type": "ir_pro/confirm_signal", probatio.Optional("language"): str, probatio.Required("signal_ref"): str,
})
@websocket_api.async_response
async def ws_confirm_signal(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_confirm_signal(msg["signal_ref"]))


@websocket_api.websocket_command({
    "type": "ir_pro/press", probatio.Optional("language"): str, probatio.Required("function_key"): str,
    probatio.Optional("on"): bool,
})
@websocket_api.async_response
async def ws_press(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_press(msg["function_key"], desired=msg.get("on")))


@websocket_api.websocket_command({
    "type": "ir_pro/send_state", probatio.Optional("language"): str, probatio.Required("device_id"): str,
    probatio.Required("state"): dict,
    probatio.Optional("controlled_fields"): list,
    probatio.Optional("action"): str, probatio.Optional("expected_revision"): int,
})
@websocket_api.async_response
async def ws_send_state(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_send_state(msg["device_id"], msg["state"], **{
        key: msg[key] for key in ("controlled_fields", "action", "expected_revision") if key in msg
    }))


@websocket_api.websocket_command({
    "type": "ir_pro/guided", probatio.Optional("language"): str,
    probatio.Required("device_id"): str, probatio.Required("expected_revision"): int,
    probatio.Required("operation"): probatio.In(("plan", "review", "apply", "disable", "enable", "limits")),
    probatio.Optional("config"): dict, probatio.Optional("refs"): list,
    probatio.Optional("protocol"): str,
})
@websocket_api.async_response
async def ws_guided(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_guided(
        msg["device_id"], msg["expected_revision"], msg["operation"],
        msg.get("config"), msg.get("refs"), msg.get("protocol"), msg.get("language", "en")
    ))


@websocket_api.websocket_command({
    "type": "ir_pro/delete_saved_states", probatio.Optional("language"): str, probatio.Required("device_id"): str,
    probatio.Required("expected_revision"): int,
})
@websocket_api.async_response
async def ws_delete_saved_states(hass, connection, msg):
    await _run(hass, connection, msg, lambda m: m.async_delete_saved_states(msg["device_id"], msg["expected_revision"]))


@websocket_api.websocket_command({
    "type": "ir_pro/setup", probatio.Optional("language"): str,
    probatio.Required("device_id"): str, probatio.Required("expected_revision"): int,
    probatio.Required("operation"): probatio.In(("plan", "review", "apply", "cancel", "status")),
    probatio.Optional("name"): str, probatio.Optional("icon"): str, probatio.Optional("emitter_id"): str,
    probatio.Optional("config"): dict, probatio.Optional("refs"): list, probatio.Optional("protocol"): str,
})
@websocket_api.async_response
async def ws_setup(hass, connection, msg):
    async def setup(manager):
        if msg["operation"] == "status":
            return await manager.async_setup_status(msg["device_id"])
        # One bounded, private draft per authenticated WebSocket. HA invokes
        # the same cleanup when the client closes or disconnects.
        key = (DOMAIN, "setup")
        cleanup = connection.subscriptions.get(key)
        draft = cleanup if cleanup is not None else _SetupDraft()
        if msg["operation"] == "cancel":
            if draft.get("id") == msg["device_id"]:
                connection.subscriptions.pop(key)()
            return {"cancelled": True}
        result = await manager.async_setup_remote(draft, msg)
        if msg["operation"] == "plan":
            connection.subscriptions[key] = draft
        if msg["operation"] == "apply":
            connection.subscriptions.pop(key, None)
        return result

    await _run(hass, connection, msg, setup)


def async_register(hass) -> None:
    for command in (ws_get, ws_setup, ws_state_entities, ws_subscribe, ws_duplicate, ws_save, ws_learn, ws_cancel_learn, ws_test_signal, ws_confirm_signal, ws_press, ws_send_state, ws_guided, ws_delete_saved_states):
        websocket_api.async_register_command(hass, command)
