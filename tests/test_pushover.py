"""Tests for the Pushover platform plugin adapter.

Ported from hermes-agent tests/gateway/test_pushover.py with these changes:
- Import path: gateway.platforms.pushover → pushover_hermes_plugin.adapter
- check_pushover_requirements() → check_requirements() (aiohttp-only check)
- is_connected() tests added (env-var credential check moved here)
- Platform.PUSHOVER → adapter.platform.value == "pushover" (stable across enum changes)
- get_chat_info() is now async — tests use @pytest.mark.asyncio
- test_send_http_error: fixed to raise aiohttp.ClientError (adapter catches ClientError,
  not bare Exception — original test was using the wrong exception type)
- aiohttp.ClientSession patch target scoped to adapter module
"""

import pytest
import aiohttp
from unittest.mock import AsyncMock, MagicMock, patch

from gateway.config import PlatformConfig
from pushover_hermes_plugin.adapter import (
    PushoverAdapter,
    check_requirements,
    is_connected,
    validate_config,
    MAX_MESSAGE_LENGTH,
)


# ---------------------------------------------------------------------------
# check_requirements() — aiohttp availability only, NOT credentials
# ---------------------------------------------------------------------------

class TestCheckRequirements:
    """check_requirements() only verifies aiohttp is importable."""

    def test_returns_true_when_aiohttp_available(self):
        # aiohttp is a declared dependency — always present when plugin is installed.
        assert check_requirements() is True

    def test_returns_false_when_aiohttp_missing(self):
        import sys
        with patch.dict(sys.modules, {"aiohttp": None}):
            assert check_requirements() is False


# ---------------------------------------------------------------------------
# is_connected() — credential check (was check_pushover_requirements in core)
# ---------------------------------------------------------------------------

class TestIsConnected:
    """is_connected() checks env vars and config for credentials."""

    def test_false_when_both_env_vars_missing(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {}, clear=True):
            assert is_connected(config) is False

    def test_false_when_only_app_token(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok"}, clear=True):
            assert is_connected(config) is False

    def test_false_when_only_user_key(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_USER_KEY": "key"}, clear=True):
            assert is_connected(config) is False

    def test_true_when_both_env_vars_set(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "key"}, clear=True):
            assert is_connected(config) is True

    def test_true_when_config_has_both_fields(self):
        # api_key = PUSHOVER_APP_TOKEN, token = PUSHOVER_USER_KEY (hermes field convention)
        config = PlatformConfig(enabled=True, api_key="tok", token="key")
        with patch.dict("os.environ", {}, clear=True):
            assert is_connected(config) is True


# ---------------------------------------------------------------------------
# validate_config()
# ---------------------------------------------------------------------------

class TestValidateConfig:
    """validate_config() checks ONLY config.yaml fields, NOT env vars."""

    def test_false_when_empty(self):
        with patch.dict("os.environ", {}, clear=True):
            assert validate_config(PlatformConfig(enabled=True)) is False

    def test_false_when_only_api_key(self):
        with patch.dict("os.environ", {}, clear=True):
            assert validate_config(PlatformConfig(enabled=True, api_key="tok")) is False

    def test_false_when_only_token(self):
        with patch.dict("os.environ", {}, clear=True):
            assert validate_config(PlatformConfig(enabled=True, token="key")) is False

    def test_true_when_both_set(self):
        with patch.dict("os.environ", {}, clear=True):
            assert validate_config(PlatformConfig(enabled=True, api_key="tok", token="key")) is True


# ---------------------------------------------------------------------------
# PushoverAdapter init
# ---------------------------------------------------------------------------

class TestPushoverAdapterInit:
    """Test PushoverAdapter initialization."""

    def test_platform_value_is_pushover(self):
        # Use .value == "pushover" — stable whether PUSHOVER enum member exists or not.
        config = PlatformConfig(enabled=True)
        adapter = PushoverAdapter(config)
        assert adapter.platform.value == "pushover"

    def test_reads_tokens_from_env(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "my-app-token", "PUSHOVER_USER_KEY": "my-user-key"}, clear=True):
            adapter = PushoverAdapter(config)
        assert adapter._app_token == "my-app-token"
        assert adapter._user_key == "my-user-key"

    def test_env_takes_precedence_over_config(self):
        # api_key in config = app token; token in config = user key
        config = PlatformConfig(enabled=True, api_key="config-app", token="config-user")
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "env-app", "PUSHOVER_USER_KEY": "env-user"}, clear=True):
            adapter = PushoverAdapter(config)
        assert adapter._app_token == "env-app"
        assert adapter._user_key == "env-user"

    def test_falls_back_to_config_when_no_env(self):
        # api_key = app token, token = user key (hermes PlatformConfig convention)
        config = PlatformConfig(enabled=True, api_key="config-app", token="config-user")
        with patch.dict("os.environ", {}, clear=True):
            adapter = PushoverAdapter(config)
        assert adapter._app_token == "config-app"
        assert adapter._user_key == "config-user"

    def test_reads_device_from_config_extra(self):
        config = PlatformConfig(enabled=True, extra={"device": "my-phone"})
        adapter = PushoverAdapter(config)
        assert adapter._device == "my-phone"

    def test_empty_device_when_not_set(self):
        config = PlatformConfig(enabled=True)
        adapter = PushoverAdapter(config)
        assert adapter._device == ""


# ---------------------------------------------------------------------------
# PushoverAdapter.send()
# ---------------------------------------------------------------------------

class TestPushoverAdapterSend:
    """Test PushoverAdapter.send()."""

    @pytest.fixture
    def adapter(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            return PushoverAdapter(config)

    def _mock_session(self, json_data, status=200):
        mock_resp = AsyncMock()
        mock_resp.status = status
        mock_resp.json = AsyncMock(return_value=json_data)

        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(return_value=mock_cm)
        return mock_session

    @pytest.mark.asyncio
    async def test_send_success(self, adapter):
        mock_session = self._mock_session({"status": 1, "request": "req-abc123"})
        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await adapter.send("user", "Hello world")
        assert result.success is True
        assert result.message_id == "req-abc123"

    @pytest.mark.asyncio
    async def test_send_uses_chat_id_as_user(self, adapter):
        """chat_id is passed as the 'user' field to Pushover."""
        mock_session = self._mock_session({"status": 1, "request": "req-1"})
        with patch("aiohttp.ClientSession", return_value=mock_session):
            await adapter.send("target-user-key", "msg")
        call_data = mock_session.post.call_args[1]["data"]
        assert call_data["user"] == "target-user-key"

    @pytest.mark.asyncio
    async def test_send_falls_back_to_user_key_when_chat_id_empty(self, adapter):
        """Empty chat_id (home-channel cron) falls back to configured user key."""
        mock_session = self._mock_session({"status": 1, "request": "req-1"})
        with patch("aiohttp.ClientSession", return_value=mock_session):
            await adapter.send("", "msg")
        call_data = mock_session.post.call_args[1]["data"]
        assert call_data["user"] == "user"  # adapter._user_key

    @pytest.mark.asyncio
    async def test_send_api_error(self, adapter):
        mock_session = self._mock_session({"status": 0, "errors": ["invalid token"]})
        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await adapter.send("user", "Hello world")
        assert result.success is False
        assert "invalid token" in result.error

    @pytest.mark.asyncio
    async def test_send_http_error(self, adapter):
        """aiohttp.ClientError is caught and returned as a failed SendResult."""
        with patch("aiohttp.ClientSession") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(
                side_effect=aiohttp.ClientError("Connection refused")
            )
            mock_client.return_value.__aexit__ = AsyncMock(return_value=None)
            result = await adapter.send("user", "Hello world")
        assert result.success is False
        assert "Connection refused" in result.error

    @pytest.mark.asyncio
    async def test_send_missing_credentials(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {}, clear=True):
            adapter = PushoverAdapter(config)
            result = await adapter.send("user", "Hello")
        assert result.success is False
        assert "not configured" in result.error

    @pytest.mark.asyncio
    async def test_send_metadata_title(self, adapter):
        """metadata['title'] is passed to Pushover payload."""
        mock_session = self._mock_session({"status": 1, "request": "req-1"})
        with patch("aiohttp.ClientSession", return_value=mock_session):
            await adapter.send("user", "msg", metadata={"title": "Alert"})
        call_data = mock_session.post.call_args[1]["data"]
        assert call_data.get("title") == "Alert"


# ---------------------------------------------------------------------------
# Message priority
# ---------------------------------------------------------------------------

class TestPushoverPriority:
    """Default priority setting and the per-message [priority:NAME] tag."""

    async def _send(self, content, env=None, extra=None):
        """Send through a mocked session and return the posted payload."""
        environ = {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user", **(env or {})}
        response = MagicMock(status=200)
        response.json = AsyncMock(return_value={"status": 1, "request": "req-1"})
        response.__aenter__ = AsyncMock(return_value=response)
        response.__aexit__ = AsyncMock(return_value=None)
        session = MagicMock()
        session.post = MagicMock(return_value=response)
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)
        with patch.dict("os.environ", environ, clear=True):
            adapter = PushoverAdapter(PlatformConfig(enabled=True, extra=extra or {}))
        with patch("aiohttp.ClientSession", return_value=session):
            result = await adapter.send("user", content)
        assert result.success is True
        return session.post.call_args[1]["data"]

    async def test_no_priority_sent_by_default(self):
        data = await self._send("hello")
        assert "priority" not in data
        assert data["message"] == "hello"

    @pytest.mark.parametrize("name,value", [
        ("lowest", "-2"), ("low", "-1"), ("normal", "0"), ("high", "1"), ("HIGH", "1"),
    ])
    async def test_tag_sets_priority_and_is_removed(self, name, value):
        data = await self._send(f"[priority:{name}] Disk full")
        assert data["priority"] == value
        assert data["message"] == "Disk full"

    async def test_tag_below_a_header(self):
        """Cron delivery and ``hermes send --subject`` put lines above the message."""
        data = await self._send("Cronjob Response: backup\n-------------\n\n[priority:low]\nAll good")
        assert data["priority"] == "-1"
        assert data["message"] == "Cronjob Response: backup\n-------------\n\nAll good"

    async def test_first_tag_wins(self):
        data = await self._send("[priority:low] one\n[priority:high] two")
        assert data["priority"] == "-1"
        assert data["message"] == "one\n[priority:high] two"

    @pytest.mark.parametrize("content", [
        "Use [priority:high] for alerts", "[priority:emergency] x", "[priority:2] x", "[priority:high]",
    ])
    async def test_other_text_is_unchanged(self, content):
        data = await self._send(content)
        assert "priority" not in data
        assert data["message"] == content

    async def test_default_from_env(self):
        assert (await self._send("x", env={"PUSHOVER_PRIORITY": "low"}))["priority"] == "-1"

    async def test_default_from_config(self):
        assert (await self._send("x", extra={"priority": "high"}))["priority"] == "1"

    async def test_env_default_beats_config(self):
        data = await self._send("x", env={"PUSHOVER_PRIORITY": "low"}, extra={"priority": "high"})
        assert data["priority"] == "-1"

    async def test_tag_beats_default(self):
        data = await self._send("[priority:normal] x", env={"PUSHOVER_PRIORITY": "low"})
        assert data["priority"] == "0"

    async def test_unknown_default_is_ignored(self):
        assert "priority" not in await self._send("x", env={"PUSHOVER_PRIORITY": "urgent"})

    async def test_tag_is_removed_before_truncation(self):
        body = "A" * MAX_MESSAGE_LENGTH
        data = await self._send(f"[priority:high] {body}")
        assert data["priority"] == "1"
        assert data["message"] == body


# ---------------------------------------------------------------------------
# Message truncation
# ---------------------------------------------------------------------------

class TestPushoverMessageTruncation:
    """Test message truncation at MAX_MESSAGE_LENGTH."""

    @pytest.fixture
    def adapter(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            return PushoverAdapter(config)

    def test_max_message_length_constant(self):
        assert MAX_MESSAGE_LENGTH == 1024

    @pytest.mark.asyncio
    async def test_truncates_long_message(self, adapter):
        long_text = "x" * 1100

        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value={"status": 1, "request": "req-abc"})

        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(return_value=mock_cm)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await adapter.send("user", long_text)

        assert result.success is True
        call_data = mock_session.post.call_args[1]["data"]
        assert len(call_data["message"]) <= 1024
        assert call_data["message"].endswith("...")

    @pytest.mark.asyncio
    async def test_short_message_not_truncated(self, adapter):
        short_text = "Hello, world!"
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value={"status": 1, "request": "req-1"})
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(return_value=mock_cm)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            await adapter.send("user", short_text)

        call_data = mock_session.post.call_args[1]["data"]
        assert call_data["message"] == short_text


# ---------------------------------------------------------------------------
# connect() — must accept is_reconnect kwarg (gateway reconnect contract)
# ---------------------------------------------------------------------------

class TestPushoverConnect:
    """connect() must accept the is_reconnect kwarg from the gateway's
    reconnect watcher (BasePlatformAdapter.connect contract).

    Regression: the gateway calls ``connect(is_reconnect=True)`` on every
    reconnect. The original signature ``connect(self)`` raised TypeError,
    preventing reconnection for the full 240s retry cycle.
    """

    @pytest.mark.asyncio
    async def test_connect_accepts_is_reconnect_false(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            adapter = PushoverAdapter(config)
        result = await adapter.connect(is_reconnect=False)
        assert result is True

    @pytest.mark.asyncio
    async def test_connect_accepts_is_reconnect_true(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            adapter = PushoverAdapter(config)
        result = await adapter.connect(is_reconnect=True)
        assert result is True

    @pytest.mark.asyncio
    async def test_connect_default_no_kwarg(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            adapter = PushoverAdapter(config)
        result = await adapter.connect()
        assert result is True


# ---------------------------------------------------------------------------
# get_chat_info() — now async
# ---------------------------------------------------------------------------

class TestPushoverGetChatInfo:
    """Test get_chat_info() — async in the plugin (matches base class signature)."""

    @pytest.mark.asyncio
    async def test_returns_pushover_info(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "my-user"}, clear=True):
            adapter = PushoverAdapter(config)
            info = await adapter.get_chat_info("any-chat-id")
        assert info["name"] == "Pushover"
        assert info["type"] == "user"
        assert info["chat_id"] == "my-user"


# ---------------------------------------------------------------------------
# send_image()
# ---------------------------------------------------------------------------

class TestPushoverSendImage:
    """Test send_image() — falls back to caption + URL as text."""

    @pytest.fixture
    def adapter(self):
        config = PlatformConfig(enabled=True)
        with patch.dict("os.environ", {"PUSHOVER_APP_TOKEN": "tok", "PUSHOVER_USER_KEY": "user"}, clear=True):
            return PushoverAdapter(config)

    @pytest.mark.asyncio
    async def test_send_image_with_caption(self, adapter):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value={"status": 1, "request": "req-abc"})
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(return_value=mock_cm)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await adapter.send_image("user", "https://example.com/img.jpg", "Look at this")

        assert result.success is True
        call_data = mock_session.post.call_args[1]["data"]
        assert "Look at this" in call_data["message"]
        assert "https://example.com/img.jpg" in call_data["message"]

    @pytest.mark.asyncio
    async def test_send_image_without_caption(self, adapter):
        mock_resp = AsyncMock()
        mock_resp.status = 200
        mock_resp.json = AsyncMock(return_value={"status": 1, "request": "req-abc"})
        mock_session = AsyncMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_cm = MagicMock()
        mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
        mock_cm.__aexit__ = AsyncMock(return_value=None)
        mock_session.post = MagicMock(return_value=mock_cm)

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await adapter.send_image("user", "https://example.com/img.jpg")

        assert result.success is True
        call_data = mock_session.post.call_args[1]["data"]
        assert call_data["message"] == "https://example.com/img.jpg"


class TestNotificationHelpers:
    """Tests for agent lifecycle notification detection functions."""

    def test_is_question_with_question_mark(self):
        from pushover_hermes_plugin.adapter import _is_question
        assert _is_question("What should I do?") is True
        assert _is_question("Could you clarify?") is True

    def test_is_question_without_question_mark(self):
        from pushover_hermes_plugin.adapter import _is_question
        assert _is_question("Task completed.") is False
        assert _is_question("I have a question about the approach") is True

    def test_is_question_empty(self):
        from pushover_hermes_plugin.adapter import _is_question
        assert _is_question("") is False
        assert _is_question("   ") is False

    def test_has_error_with_error_keyword(self):
        from pushover_hermes_plugin.adapter import _has_error
        assert _has_error("Error: something failed") is True
        assert _has_error("Failed to complete task") is True

    def test_has_error_without_error_keyword(self):
        from pushover_hermes_plugin.adapter import _has_error
        assert _has_error("Task completed successfully") is False
        assert _has_error("All done!") is False

    def test_has_error_with_warning_emoji(self):
        from pushover_hermes_plugin.adapter import _has_error
        assert _has_error("⚠️ Something went wrong") is True

    def test_extract_question_single_line(self):
        from pushover_hermes_plugin.adapter import _extract_question
        result = _extract_question("What should I do next?")
        assert result == "What should I do next?"

    def test_extract_question_multi_line(self):
        from pushover_hermes_plugin.adapter import _extract_question
        response = "I'm not sure about this.\nWhich option do you prefer?\nLet me know."
        result = _extract_question(response)
        assert "Which option" in result

    def test_extract_error_single_line(self):
        from pushover_hermes_plugin.adapter import _extract_error
        result = _extract_error("Error: something failed")
        assert result == "Error: something failed"

    def test_extract_error_multi_line(self):
        from pushover_hermes_plugin.adapter import _extract_error
        response = "Starting task...\nError: connection refused\nRetrying..."
        result = _extract_error(response)
        assert "Error: connection refused" == result


class TestNotificationStateFiltering:
    """Tests for PUSHOVER_NOTIFY_STATES per-state filtering."""

    def _call_with_states(self, states: str, kwargs: dict) -> bool:
        """Helper: set states env, call hook, return whether notification was sent."""
        import pushover_hermes_plugin.adapter as mod
        orig_states = mod._notify_states
        orig_set = mod._notify_state_set
        sent = []

        def capture(title, msg):
            sent.append((title, msg))

        mod._notify_states = states.lower()
        mod._notify_state_set = set(states.split()) if states.lower() != "all" else {"finished", "questions", "errors", "pre-approval", "post-approval", "blockers"}
        mod._pushover_notify_enabled = True

        try:
            with patch.object(mod, "_send_pushover_notification", capture):
                mod._on_post_llm_call(**kwargs)
            return len(sent) > 0
        finally:
            mod._notify_states = orig_states
            mod._notify_state_set = orig_set

    def test_finished_allowed(self):
        sent = self._call_with_states("finished", {"assistant_response": "Task done."})
        assert sent is True

    def test_finished_blocked(self):
        sent = self._call_with_states("errors", {"assistant_response": "Task done."})
        assert sent is False

    def test_questions_allowed(self):
        sent = self._call_with_states("questions", {"assistant_response": "Which option?"})
        assert sent is True

    def test_questions_blocked(self):
        sent = self._call_with_states("finished", {"assistant_response": "Which option?"})
        assert sent is False

    def test_errors_allowed(self):
        sent = self._call_with_states("errors", {"assistant_response": "Error: failed"})
        assert sent is True

    def test_errors_blocked(self):
        sent = self._call_with_states("finished", {"assistant_response": "Error: failed"})
        assert sent is False

    def test_all_states_allowed(self):
        # "all" means everything is allowed
        assert self._call_with_states("all", {"assistant_response": "Done."}) is True
        assert self._call_with_states("all", {"assistant_response": "Question?"}) is True
        assert self._call_with_states("all", {"assistant_response": "Error: x"}) is True

    def test_multiple_states(self):
        sent_err = self._call_with_states("errors questions", {"assistant_response": "Error: x"})
        sent_q = self._call_with_states("errors questions", {"assistant_response": "Which?"})
        sent_fin = self._call_with_states("errors questions", {"assistant_response": "Done."})
        assert sent_err is True
        assert sent_q is True
        assert sent_fin is False


class TestHumanInputHook:
    """Tests for the on_human_input_request sudo alert."""

    def _fire(self, states: set, **kwargs) -> list:
        """Helper: call the hook with a state set, wait for the send thread, return sends."""
        import pushover_hermes_plugin.adapter as mod
        sent = []
        with patch.object(mod, "_pushover_notify_enabled", True), \
             patch.object(mod, "_notify_state_set", states), \
             patch.object(mod, "_notify_question", "full"), \
             patch.object(mod, "_dispatch_notification", lambda t, m: sent.append((t, m))), \
             patch.object(mod.threading, "Thread") as thread_cls:
            thread_cls.side_effect = lambda target, args, **kw: MagicMock(start=lambda: target(*args))
            mod._on_human_input_request(**kwargs)
        return sent

    def test_sudo_sends_with_command(self):
        sent = self._fire({"blockers"}, kind="sudo", prompt="sudo env TOKEN=*** whoami")
        assert sent == [("Hermes — Password Needed", "Password prompt waiting: sudo env TOKEN=*** whoami")]

    def test_sudo_blocked_without_blockers_state(self):
        assert self._fire({"finished"}, kind="sudo", prompt="sudo ls") == []

    def test_other_kinds_ignored(self):
        assert self._fire({"blockers"}, kind="clarify", prompt="Which color?") == []
        assert self._fire({"blockers"}, kind="approval", prompt="rm -rf /tmp/x") == []

    def test_send_runs_on_daemon_thread(self):
        import pushover_hermes_plugin.adapter as mod
        with patch.object(mod, "_pushover_notify_enabled", True), \
             patch.object(mod, "_notify_state_set", {"blockers"}), \
             patch.object(mod.threading, "Thread") as thread_cls:
            mod._on_human_input_request(kind="sudo", prompt="sudo ls")
        assert thread_cls.call_args.kwargs["daemon"] is True
        thread_cls.return_value.start.assert_called_once()


class TestPreApprovalHook:
    """pre_approval_request only notifies when a human is actually being prompted."""

    def _fire(self, states: set = frozenset({"pre-approval"}), **kwargs) -> list:
        import pushover_hermes_plugin.adapter as mod
        sent = []
        with patch.object(mod, "_pushover_notify_enabled", True), \
             patch.object(mod, "_notify_state_set", states), \
             patch.object(mod, "_notify_question", "full"), \
             patch.object(mod, "_dispatch_notification", lambda t, m: sent.append((t, m))):
            mod._on_pre_approval_request(command="rm -rf /tmp/x", pattern_key="rm", **kwargs)
        return sent

    def test_prompting_surfaces_notify(self):
        for surface in ("gateway", "cli", "transport:foo", "mcp-trust/srv", "vault-payment"):
            sent = self._fire(surface=surface)
            assert [title for title, _ in sent] == ["Hermes — Approval Needed"], surface

    def test_missing_surface_notifies(self):
        assert len(self._fire()) == 1

    def test_smart_review_does_not_notify(self):
        assert self._fire(surface="smart") == []

    def test_coalesced_follower_does_not_notify(self):
        assert self._fire(surface="gateway", coalesced=True) == []

    def test_blocked_without_pre_approval_state(self):
        assert self._fire(states={"finished"}, surface="gateway") == []


class TestRegistryHooks:
    """env_enablement_fn / parse_target_ref_fn / standalone_sender_fn."""

    KEY = "u" * 30

    def test_env_enablement_seeds_home_channel(self, monkeypatch):
        from pushover_hermes_plugin.adapter import _env_enablement
        monkeypatch.setenv("PUSHOVER_APP_TOKEN", "app")
        monkeypatch.setenv("PUSHOVER_HOME_CHANNEL", self.KEY)
        assert _env_enablement()["home_channel"]["chat_id"] == self.KEY

    def test_env_enablement_falls_back_to_user_key(self, monkeypatch):
        from pushover_hermes_plugin.adapter import _env_enablement
        monkeypatch.setenv("PUSHOVER_APP_TOKEN", "app")
        monkeypatch.delenv("PUSHOVER_HOME_CHANNEL", raising=False)
        monkeypatch.setenv("PUSHOVER_USER_KEY", self.KEY)
        assert _env_enablement()["home_channel"]["chat_id"] == self.KEY

    def test_env_enablement_none_without_token(self, monkeypatch):
        from pushover_hermes_plugin.adapter import _env_enablement
        monkeypatch.delenv("PUSHOVER_APP_TOKEN", raising=False)
        assert _env_enablement() is None

    def test_parse_target_ref(self):
        from pushover_hermes_plugin.adapter import _parse_target_ref
        assert _parse_target_ref(self.KEY) == (self.KEY, None)
        assert _parse_target_ref("#general") is None
        assert _parse_target_ref("short") is None

    @pytest.mark.asyncio
    async def test_standalone_send_maps_result(self, monkeypatch):
        from pushover_hermes_plugin import adapter as mod
        ok = MagicMock(success=True, message_id="req1", error=None)
        bad = MagicMock(success=False, message_id=None, error="invalid user")
        with patch.object(mod.PushoverAdapter, "send", AsyncMock(side_effect=[ok, bad])):
            assert await mod._standalone_send(PlatformConfig(enabled=True), self.KEY, "hi") == {"success": True, "message_id": "req1"}
            assert await mod._standalone_send(PlatformConfig(enabled=True), self.KEY, "hi") == {"error": "invalid user"}

    def test_optional_hooks_filtered_by_platform_entry(self):
        from pushover_hermes_plugin.adapter import _optional_platform_hooks
        from gateway.platform_registry import PlatformEntry
        known = set(getattr(PlatformEntry, "__dataclass_fields__", {}))
        assert set(_optional_platform_hooks()) <= known
