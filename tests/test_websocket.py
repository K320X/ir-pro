"""Authentication/authorization boundary tests, independent of HA schema parsing."""

import asyncio
from copy import deepcopy
from types import ModuleType, SimpleNamespace
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

from tests.ha_fakes import FakeHass, fake_ha_modules
from tests.helpers import DEVICE, FUNCTION, REF, SOURCE, backend_module, get_function, model_fixture, signal_fixture


class WebSocketTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        probatio = ModuleType("probatio")
        probatio.Required = lambda name: name
        probatio.Optional = lambda name: name
        probatio.In = lambda values: values
        with fake_ha_modules():
            api = ModuleType("homeassistant.components.websocket_api")
            api.websocket_command = lambda schema: lambda function: function
            api.async_response = lambda function: function
            with patch.dict(sys.modules, {"probatio": probatio, "homeassistant.components.websocket_api": api}):
                sys.modules["homeassistant.components"].websocket_api = api
                cls.websocket = backend_module("websocket")
                cls.manager_class = backend_module("manager").IRProManager

    def setUp(self):
        self.manager = SimpleNamespace(
            envelope=Mock(return_value={"revision": 1}),
            async_state_entities=AsyncMock(return_value={"rows": []}),
            async_duplicate=AsyncMock(return_value={"revision": 2}),
            async_save_model=AsyncMock(return_value={"revision": 2}),
            async_learn=AsyncMock(return_value={"signal_ref": "reference", "learned": True, "needs_test": False}),
            async_test_signal=AsyncMock(return_value={"status": "sent_unconfirmed"}),
            async_confirm_signal=AsyncMock(return_value={"verified": True}),
            async_press=AsyncMock(return_value={"status": "sent_unconfirmed"}),
            async_send_state=AsyncMock(return_value={"status": "sent_unconfirmed"}),
            async_delete_saved_states=AsyncMock(return_value={"revision": 2}),
            async_add_listener=Mock(return_value=Mock()),
        )
        self.hass = SimpleNamespace(data={"ir_pro": {"manager": self.manager}})

    @staticmethod
    def connection(*, authenticated=True, admin=False):
        return SimpleNamespace(
            user=SimpleNamespace(is_admin=admin) if authenticated else None,
            send_error=Mock(), send_result=Mock(), send_event=Mock(), subscriptions={},
        )

    async def test_setup_draft_is_admin_only_and_isolated_between_connections(self):
        owner, other = self.connection(admin=True), self.connection(admin=True)
        request = dict(id=1, device_id=DEVICE, operation="plan", expected_revision=1)
        unauthorized = self.connection()
        self.manager.async_setup_remote = AsyncMock(return_value={"plan": []})
        await self.websocket.ws_setup(self.hass, unauthorized, request)
        unauthorized.send_error.assert_called_once()
        self.manager.async_setup_remote.assert_not_called()
        await self.websocket.ws_setup(self.hass, owner, request)
        draft = self.manager.async_setup_remote.await_args.args[0]
        draft.update(id=DEVICE, records={})
        learning = dict(id=2, device_id=DEVICE, source_id=SOURCE, signal="press", capture_id="draft",
                        setup=True, function_key=FUNCTION)
        await self.websocket.ws_learn(self.hass, other, learning)
        other.send_error.assert_called_once()
        self.manager.async_learn.assert_not_called()
        await self.websocket.ws_learn(self.hass, owner, learning)
        self.assertIs(self.manager.async_learn.await_args.kwargs["draft"], draft)
        await self.websocket.ws_setup(self.hass, owner, dict(request, id=3, operation="cancel"))
        self.assertFalse(draft)
        self.assertFalse(owner.subscriptions)

    def commands(self):
        return [
            (self.websocket.ws_duplicate, {"device_id": "remote", "emitter_id": "emitter", "name": "Room", "expected_revision": 1}, "async_duplicate"),
            (self.websocket.ws_save, {"model": {}, "expected_revision": 0}, "async_save_model"),
            (self.websocket.ws_learn, {"source_id": "source", "device_id": "device", "function_key": "function", "signal": "press"}, "async_learn"),
            (self.websocket.ws_test_signal, {"signal_ref": "reference"}, "async_test_signal"),
            (self.websocket.ws_confirm_signal, {"signal_ref": "reference"}, "async_confirm_signal"),
            (self.websocket.ws_press, {"function_key": "function"}, "async_press"),
            (self.websocket.ws_send_state, {"device_id": "device", "state": {"power": False}}, "async_send_state"),
            (self.websocket.ws_delete_saved_states, {"device_id": "device", "expected_revision": 1}, "async_delete_saved_states"),
        ]

    async def test_no_operation_is_available_without_authenticated_user(self):
        connection = self.connection(authenticated=False)
        await self.websocket.ws_get(self.hass, connection, {"id": 1})
        self.manager.envelope.assert_not_called()
        connection.send_error.assert_called_once()
        self.assertEqual(connection.send_error.call_args.args[1], "permission_denied")

    async def test_generated_entity_ids_require_authentication_and_device_scope(self):
        msg = {"id": 4, "device_id": "remote"}
        await self.websocket.ws_state_entities(self.hass, self.connection(authenticated=False), msg)
        self.manager.async_state_entities.assert_not_awaited()
        connection = self.connection(admin=True)
        await self.websocket.ws_state_entities(self.hass, connection, msg)
        self.manager.async_state_entities.assert_awaited_once_with("remote")
        connection.send_result.assert_called_once_with(4, {"rows": []})

    async def test_nonadmin_cannot_mutate_learn_confirm_or_send(self):
        for command, payload, manager_method in self.commands():
            with self.subTest(command=command.__name__):
                connection = self.connection(admin=False)
                await command(self.hass, connection, {"id": 5, **payload})
                getattr(self.manager, manager_method).assert_not_awaited()
                connection.send_result.assert_not_called()
                self.assertEqual(connection.send_error.call_args.args[1], "permission_denied")

    async def test_nonadmin_cannot_read_the_model_entity_list_or_subscribe(self):
        for command in (self.websocket.ws_get, self.websocket.ws_state_entities, self.websocket.ws_subscribe):
            with self.subTest(command=command.__name__):
                connection = self.connection()
                await command(self.hass, connection, {"id": 9, "device_id": "remote"})
                self.assertEqual(connection.send_error.call_args.args[1], "permission_denied")
                self.assertFalse(connection.subscriptions)
                connection.send_result.assert_not_called()
        self.manager.envelope.assert_not_called()
        self.manager.async_state_entities.assert_not_awaited()
        self.manager.async_add_listener.assert_not_called()

    async def test_admin_can_read_without_hardware_calls(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_get(self.hass, connection, {"id": 9})
        self.manager.envelope.assert_called_once_with()
        connection.send_result.assert_called_once_with(9, {"revision": 1})
        for _, _, manager_method in self.commands():
            getattr(self.manager, manager_method).assert_not_awaited()

    async def test_authorized_commands_dispatch_once(self):
        for command, payload, manager_method in self.commands():
            with self.subTest(command=command.__name__):
                connection = self.connection(admin=True)
                await command(self.hass, connection, {"id": 4, **payload})
                getattr(self.manager, manager_method).assert_awaited_once()
                connection.send_error.assert_not_called()
                connection.send_result.assert_called_once()

    async def test_entity_rename_save_is_not_dispatched_without_admin(self):
        for authenticated, admin in ((False, False), (True, False)):
            with self.subTest(authenticated=authenticated, admin=admin):
                connection = self.connection(authenticated=authenticated, admin=admin)
                await self.websocket.ws_save(self.hass, connection, {
                    "id": 16, "model": {}, "expected_revision": 5,
                    "entity_renames": {"function-key": "button.new_identifier"},
                })
                self.manager.async_save_model.assert_not_awaited()
                connection.send_result.assert_not_called()
                connection.send_error.assert_called_once_with(
                    16, "permission_denied", "Only administrators can perform this operation."
                )

    async def test_authorized_save_forwards_exact_entity_renames_and_revision(self):
        connection = self.connection(admin=True)
        model = {"version": 2, "emitters": []}
        renames = {"first-function": "button.luz_salon", "second-function": "switch.televisor"}
        await self.websocket.ws_save(self.hass, connection, {
            "id": 17, "model": model, "expected_revision": 6, "entity_renames": renames,
        })
        self.manager.async_save_model.assert_awaited_once_with(model, 6, entity_renames=renames)
        self.assertIs(self.manager.async_save_model.call_args.kwargs["entity_renames"], renames)
        connection.send_error.assert_not_called()
        connection.send_result.assert_called_once_with(17, {"revision": 2})
        self.manager.async_press.assert_not_awaited()
        self.manager.async_learn.assert_not_awaited()

    async def test_save_without_entity_renames_retains_legacy_manager_call(self):
        connection = self.connection(admin=True)
        model = {"version": 2, "emitters": []}
        await self.websocket.ws_save(self.hass, connection, {
            "id": 18, "model": model, "expected_revision": 7,
        })
        self.manager.async_save_model.assert_awaited_once_with(model, 7)
        self.assertEqual(self.manager.async_save_model.call_args.kwargs, {})
        connection.send_error.assert_not_called()

    async def test_learn_returns_ready_capture_without_testing_or_confirming(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_learn(self.hass, connection, {
            "id": 11, "source_id": "source", "device_id": "device",
            "function_key": "function", "signal": "press",
        })
        self.manager.async_learn.assert_awaited_once_with("source", "device", "function", "press")
        connection.send_result.assert_called_once_with(11, {
            "signal_ref": "reference", "learned": True, "needs_test": False,
        })
        self.manager.async_test_signal.assert_not_awaited()
        self.manager.async_confirm_signal.assert_not_awaited()
        self.manager.async_press.assert_not_awaited()

    async def test_cancel_is_scoped_and_retry_can_use_the_same_remote_immediately(self):
        hass = FakeHass()
        manager = self.manager_class(hass, SimpleNamespace(entry_id="entry"))
        hass.data = {"ir_pro": {"manager": manager}}
        model = model_fixture()
        get_function(model)["signal_refs"] = {"press": REF}
        hass.storage["ir_pro"] = {"model": model, "revision": 2, "signals": {REF: signal_fixture()}}
        await manager.async_load()
        original = deepcopy(hass.storage)
        owner = self.connection(admin=True)
        request = {"id": 1, "source_id": SOURCE, "device_id": DEVICE, "function_key": FUNCTION,
                   "signal": "press", "capture_id": "test-capture"}
        cancel = {"id": 2, "capture_id": "test-capture"}
        listening, stopped = asyncio.Event(), asyncio.Event()

        async def wait_for_remote(_domain, service, _data):
            self.assertEqual(service, "learn_command")
            listening.set()
            try:
                await asyncio.Event().wait()
            finally:
                # The native integration needs a chance to release its lock.
                await asyncio.sleep(0)
                stopped.set()

        hass.services.hook = wait_for_remote
        operation = asyncio.create_task(self.websocket.ws_learn(hass, owner, request))
        await asyncio.wait_for(listening.wait(), 1)
        other = self.connection(admin=True)
        await self.websocket.ws_cancel_learn(hass, other, cancel)
        other.send_result.assert_called_once_with(2, {"cancelled": False})
        await self.websocket.ws_cancel_learn(hass, owner, {**cancel, "capture_id": "stale"})
        owner.user.is_admin = False
        await self.websocket.ws_cancel_learn(hass, owner, cancel)
        self.assertEqual(owner.send_error.call_args.args[1], "permission_denied")
        owner.user.is_admin = True
        owner.send_error.reset_mock()
        self.assertFalse(stopped.is_set())
        await self.websocket.ws_cancel_learn(hass, owner, cancel)
        self.assertTrue(stopped.is_set())
        self.assertTrue(operation.done())
        await operation
        owner.send_result.assert_any_call(1, {"cancelled": True})
        owner.send_result.assert_any_call(2, {"cancelled": True})
        self.assertFalse(owner.subscriptions)
        self.assertEqual(hass.storage, original)
        self.assertEqual([call[1] for call in hass.services.calls], ["learn_command"])
        self.assertFalse(manager._operations)
        hass.services.hook = None
        await self.websocket.ws_learn(hass, owner, {**request, "id": 3, "capture_id": "new-capture"})
        self.assertTrue(owner.send_result.call_args.args[1]["learned"])
        owner.send_error.assert_not_called()
        self.assertEqual(get_function(manager.model)["signal_refs"]["press"], REF)
        self.assertFalse(owner.subscriptions)
        self.assertEqual(hass.services.calls[-1][2]["num_repeats"], 0)
        await self.websocket.ws_cancel_learn(hass, owner, cancel)
        owner.send_result.assert_called_with(2, {"cancelled": False})

    async def test_connection_close_stops_only_its_listener(self):
        hass = FakeHass()
        manager = self.manager_class(hass, SimpleNamespace(entry_id="entry"))
        hass.data["ir_pro"] = {"manager": manager}
        await manager.async_save_model(model_fixture(), 0)
        owner = self.connection(admin=True)
        listening = asyncio.Event()

        async def wait(*args):
            listening.set()
            await asyncio.Event().wait()

        hass.services.hook = wait
        request = {"id": 5, "source_id": SOURCE, "device_id": DEVICE, "function_key": FUNCTION,
                   "signal": "press", "capture_id": "test-disconnect"}
        operation = asyncio.create_task(self.websocket.ws_learn(hass, owner, request))
        await asyncio.wait_for(listening.wait(), 1)
        # A duplicate request must not replace the first cancellation callback.
        await self.websocket.ws_learn(hass, owner, {**request, "id": 6})
        self.assertEqual(owner.send_error.call_args.args[1], "busy")
        for key, stop in list(owner.subscriptions.items()):
            stop()
            del owner.subscriptions[key]
        await asyncio.wait_for(operation, 1)
        self.assertFalse(manager._operations)
        self.assertFalse(manager.signals)
        self.assertEqual([call[1] for call in hass.services.calls], ["learn_command"])

    async def test_explicit_double_action_passes_desired_state(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_press(self.hass, connection, {"id": 12, "function_key": "function", "on": False})
        self.manager.async_press.assert_awaited_once_with("function", desired=False)

    async def test_bulk_state_deletion_passes_device_and_revision_without_hardware(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_delete_saved_states(self.hass, connection, {"id": 14, "device_id": "device", "expected_revision": 7})
        self.manager.async_delete_saved_states.assert_awaited_once_with("device", 7)
        connection.send_result.assert_called_once_with(14, {"revision": 2})
        self.manager.async_press.assert_not_awaited()
        self.manager.async_send_state.assert_not_awaited()
        self.manager.async_learn.assert_not_awaited()

    async def test_full_state_send_forwards_optional_capture_scope(self):
        connection = self.connection(admin=True)
        fields = ["power", "mode", "temperature", "fan"]
        await self.websocket.ws_send_state(self.hass, connection, {
            "id": 15, "device_id": "device", "state": {"power": True}, "controlled_fields": fields,
        })
        self.manager.async_send_state.assert_awaited_once_with("device", {"power": True}, controlled_fields=fields)

    async def test_admin_subscription_stops_disclosing_data_after_revocation(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_subscribe(self.hass, connection, {"id": 13})
        self.manager.async_add_listener.assert_called_once()
        connection.send_result.assert_called_once_with(13, {"subscribed": True})
        listener = self.manager.async_add_listener.call_args.args[0]
        listener()
        connection.send_event.assert_called_once_with(13, {"revision": 1})
        connection.user.is_admin = False
        listener()
        connection.user = None
        listener()
        self.manager.envelope.assert_called_once_with()
        connection.send_event.assert_called_once_with(13, {"revision": 1})
        connection.subscriptions[13]()
        self.manager.async_add_listener.return_value.assert_called_once()
        self.manager.async_press.assert_not_awaited()
        self.manager.async_send_state.assert_not_awaited()

    async def test_anonymous_cannot_subscribe(self):
        connection = self.connection(authenticated=False)
        await self.websocket.ws_subscribe(self.hass, connection, {"id": 13})
        self.manager.async_add_listener.assert_not_called()
        connection.send_error.assert_called_once()

    async def test_not_loaded_has_explicit_error_and_does_not_call_manager(self):
        connection = self.connection(admin=True)
        await self.websocket.ws_save(SimpleNamespace(data={}), connection, {"id": 1, "model": {}, "expected_revision": 0})
        self.manager.async_save_model.assert_not_awaited()
        self.assertEqual(connection.send_error.call_args.args[1], "not_loaded")

    async def test_domain_error_preserves_safe_code_and_message(self):
        self.manager.async_save_model.side_effect = self.websocket.IRProError("revision_conflict", "Recarga antes de guardar.")
        connection = self.connection(admin=True)
        await self.websocket.ws_save(self.hass, connection, {"id": 2, "model": {}, "expected_revision": 0, "language": "es"})
        connection.send_error.assert_called_once_with(2, "revision_conflict", "Recarga antes de guardar.")
        connection.send_result.assert_not_called()


if __name__ == "__main__":
    unittest.main()
