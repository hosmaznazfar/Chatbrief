"""Tests for summarizer module."""

# pylint: disable=too-many-lines,import-outside-toplevel,unused-argument,too-few-public-methods

from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

import chatbrief.ai_providers
from chatbrief.ai_providers import TokenBudgetExhaustedError

# SYSTEM_PROMPT_TEMPLATE is exposed through the module-level __getattr__.
# pylint: disable=no-name-in-module
from chatbrief.summarizer import (
    _DEFAULT_TEMPLATE_PATH,
    ERROR_SUMMARY_PREFIX,
    SYSTEM_PROMPT_TEMPLATE,
    Summarizer,
    _load_base_template,
)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarizer_initialization(sample_config, mock_logger):
    """Test summarizer initialization."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        assert summarizer.config == sample_config
        assert summarizer.logger == mock_logger
        assert summarizer._provider_settings.model == "gpt-5-nano"
        assert summarizer._provider_settings.temperature == 0.7
        assert summarizer.output_language == "Russian"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_all_empty(sample_config, mock_logger):
    """Test summarization with empty messages."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        messages_by_channel = {}
        result = await summarizer.summarize_all(messages_by_channel)

        assert result["channel_summaries"] == {}
        assert result["overview"] == ""


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_all_success(sample_config, mock_logger, sample_messages):
    """Test successful summarization."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        messages_by_channel = {"Test Channel": sample_messages}

        # Mock the provider's chat_completion method
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            return_value="Test summary"
        )

        result = await summarizer.summarize_all(messages_by_channel)

        assert "channel_summaries" in result
        assert "overview" in result
        assert "Test Channel" in result["channel_summaries"]
        assert result["channel_summaries"]["Test Channel"] == "Test summary"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_error(sample_config, mock_logger, sample_messages):
    """Test error handling in channel summarization."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        # Mock the provider to raise an exception
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=Exception("API Error")
        )

        with pytest.raises(Exception, match="API Error"):
            await summarizer._summarize_channel("Test Channel", sample_messages)


@pytest.mark.unit
def test_format_messages_for_prompt(sample_config, mock_logger, sample_messages):
    """Test message formatting for prompts."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        formatted = summarizer._format_messages_for_prompt(sample_messages)

        assert "User1" in formatted
        assert "Test message 1" in formatted
        assert "10:00" in formatted


@pytest.mark.unit
def test_format_messages_truncate_long(sample_config, mock_logger):
    """Test message truncation in formatting."""
    from chatbrief.message import Message

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        long_message = Message(
            text="A" * 600,  # Longer than 500 char limit
            sender="User",
            timestamp=datetime(2025, 12, 14, 10, 0, 0),
            link="https://t.me/test/1",
            channel_name="Test",
            has_media=False,
            media_type="",
        )

        formatted = summarizer._format_messages_for_prompt([long_message])

        # Text portion is truncated to 500 chars; link is appended after
        assert "A" * 500 in formatted
        assert "A" * 501 not in formatted


@pytest.mark.unit
def _make_messages(count: int, text_len: int = 20):
    """Helper: build `count` messages with fixed-length text, ordered oldest-first."""
    from chatbrief.message import Message

    return [
        Message(
            text="X" * text_len,
            sender="S",
            timestamp=datetime(2026, 1, 1, i, 0),
            link=f"https://t.me/test/{i}",
            channel_name="Test",
            has_media=False,
            media_type="",
        )
        for i in range(count)
    ]


@pytest.mark.unit
def test_format_messages_prompt_truncation_keeps_recent(sample_config, mock_logger):
    """When total chars exceed max_chars, only the most recent messages that fit are kept."""
    # Each formatted line has a 14-character prefix, 20 X's, and a 22-character URL (56 total).
    # 2 messages + 1 newline = 56 + 1 + 56 = 113 chars → max_chars=120 keeps exactly 2
    # 3 messages = 56*3 + 2 = 170 chars → exceeds 120
    messages = _make_messages(5, text_len=20)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        result = summarizer._format_messages_for_prompt(messages, max_chars=120)

    lines = result.split("\n")
    assert len(lines) == 2
    # Most recent timestamps should be present
    assert "04:00" in result
    assert "03:00" in result
    # Oldest timestamps must be absent
    assert "00:00" not in result
    assert "01:00" not in result


@pytest.mark.unit
def test_format_messages_prompt_no_truncation_within_budget(sample_config, mock_logger):
    """When total chars are within budget, all messages are included unchanged."""
    # 5 messages × 56 chars + 4 newlines = 284 chars → max_chars=300 fits all
    messages = _make_messages(5, text_len=20)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        result = summarizer._format_messages_for_prompt(messages, max_chars=300)

    lines = result.split("\n")
    assert len(lines) == 5
    assert "00:00" in result
    assert "04:00" in result


@pytest.mark.unit
def test_format_messages_prompt_always_includes_at_least_one(sample_config, mock_logger):
    """Even with max_chars=1, the single most recent message is always included."""
    messages = _make_messages(5, text_len=20)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        result = summarizer._format_messages_for_prompt(messages, max_chars=1)

    lines = [line for line in result.split("\n") if line]
    assert len(lines) == 1
    assert "04:00" in result  # most recent


@pytest.mark.unit
def test_format_messages_prompt_warns_on_truncation(sample_config, mock_logger):
    """A WARNING is logged when messages are dropped due to the budget."""
    messages = _make_messages(5, text_len=20)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._format_messages_for_prompt(messages, max_chars=120)

    mock_logger.warning.assert_called()
    warning_text = str(mock_logger.warning.call_args)
    assert "truncat" in warning_text.lower() or "kept" in warning_text.lower()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_passes_max_prompt_chars_to_formatter(
    sample_config, mock_logger, sample_messages
):
    """_summarize_channel passes config.settings.max_prompt_chars to _format_messages_for_prompt."""
    sample_config.settings.max_prompt_chars = 1234

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(return_value="summary")

        captured_max_chars = []
        original_format = summarizer._format_messages_for_prompt

        def patched_format(messages, max_chars=8000):
            captured_max_chars.append(max_chars)
            return original_format(messages, max_chars)

        summarizer._format_messages_for_prompt = patched_format
        await summarizer._summarize_channel("Test", sample_messages)

    assert captured_max_chars == [1234]


@pytest.mark.unit
def test_system_prompt_template_language():
    """Test system prompt template accepts language parameter."""
    prompt = SYSTEM_PROMPT_TEMPLATE.replace("{language}", "English")
    assert "English" in prompt
    assert "{language}" not in prompt

    prompt_ru = SYSTEM_PROMPT_TEMPLATE.replace("{language}", "Russian")
    assert "Russian" in prompt_ru


@pytest.mark.unit
def test_format_messages_includes_link(sample_config, mock_logger, sample_messages):
    """Formatted messages include each message's link so AI can embed them in one-liners."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        formatted = summarizer._format_messages_for_prompt(sample_messages)

    assert "https://t.me/test/1" in formatted
    assert "https://t.me/test/2" in formatted
    assert "https://t.me/test/3" in formatted


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_prompt_instructs_two_tier_format(
    sample_config, mock_logger, sample_messages
):
    """Check full summaries for top posts and one-liners for the rest."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        captured: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured.append(messages)
            return "summary"

        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test", sample_messages)

    user_prompt = captured[0][1]["content"]
    # Must instruct two-tier format: full summaries in section 1, one-liners with links in section 2
    prompt_lower = user_prompt.lower()
    assert "section 2" in prompt_lower or "📎 also:" in user_prompt
    assert any(word in prompt_lower for word in ["one-line", "one line", "one line per post"])


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_all_partial_failure(sample_config, mock_logger, sample_messages):
    """Test that summarize_all catches per-channel errors and continues."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)

        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=Exception("API timeout")
        )

        result = await summarizer.summarize_all({"Failing Channel": sample_messages})

        assert "Failing Channel" in result["channel_summaries"]
        assert ERROR_SUMMARY_PREFIX in result["channel_summaries"]["Failing Channel"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarizer_custom_output_language(sample_config, mock_logger, sample_messages):
    """Test summarizer uses configured output language in prompts."""
    sample_config.settings.output_language = "Spanish"

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        assert summarizer.output_language == "Spanish"

        # Mock the provider's chat_completion to capture the messages
        captured_messages = []

        async def capture_chat(*args, **kwargs):
            captured_messages.append(kwargs.get("messages", args[0] if args else []))
            return "Test summary in Spanish"

        summarizer._provider_settings.provider.chat_completion = capture_chat

        result = await summarizer.summarize_all({"Test Channel": sample_messages})

        assert result["channel_summaries"]["Test Channel"] == "Test summary in Spanish"
        # Verify the system prompt contains "Spanish"
        assert len(captured_messages) == 1
        system_msg = captured_messages[0][0]["content"]
        user_msg = captured_messages[0][1]["content"]
        assert "Spanish" in system_msg
        assert "Spanish" not in user_msg  # language instruction only in system prompt


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_retries_on_token_budget_exhausted(
    sample_config, mock_logger, sample_messages
):
    """_summarize_channel retries with max_tokens*3 when TokenBudgetExhaustedError is raised."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[TokenBudgetExhaustedError("budget exhausted"), "Retry summary"]
        )
        result = await summarizer._summarize_channel("Test Channel", sample_messages)

        assert result == "Retry summary"
        assert summarizer._provider_settings.provider.chat_completion.call_count == 2
        first_max = summarizer._provider_settings.provider.chat_completion.call_args_list[0].kwargs[
            "max_tokens"
        ]
        second_max = summarizer._provider_settings.provider.chat_completion.call_args_list[
            1
        ].kwargs["max_tokens"]
        assert second_max == first_max * 3
        # retry must include reasoning_effort="low"
        second_kwargs = summarizer._provider_settings.provider.chat_completion.call_args_list[
            1
        ].kwargs
        assert second_kwargs.get("reasoning_effort") == "low"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_retry_failure_propagates(
    sample_config, mock_logger, sample_messages
):
    """_summarize_channel lets the retry exception propagate when the second call also fails."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[
                TokenBudgetExhaustedError("budget exhausted"),
                RuntimeError("network error"),
            ]
        )
        with pytest.raises(RuntimeError, match="network error"):
            await summarizer._summarize_channel("Test Channel", sample_messages)

        assert summarizer._provider_settings.provider.chat_completion.call_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_no_retry_on_success(sample_config, mock_logger, sample_messages):
    """_summarize_channel calls chat_completion exactly once when the first call succeeds."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            return_value="Success summary"
        )

        result = await summarizer._summarize_channel("Test Channel", sample_messages)

        assert result == "Success summary"
        assert summarizer._provider_settings.provider.chat_completion.call_count == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_double_budget_exhaustion_propagates(
    sample_config, mock_logger, sample_messages
):
    """If the retry also raises TokenBudgetExhaustedError it propagates without further retry."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[
                TokenBudgetExhaustedError("first exhaustion"),
                TokenBudgetExhaustedError("second exhaustion"),
            ]
        )
        with pytest.raises(TokenBudgetExhaustedError, match="second exhaustion"):
            await summarizer._summarize_channel("Test Channel", sample_messages)

        assert summarizer._provider_settings.provider.chat_completion.call_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_retry_passes_reasoning_effort_low(
    sample_config, mock_logger, sample_messages
):
    """On retry after TokenBudgetExhaustedError, reasoning_effort='low' is passed."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[TokenBudgetExhaustedError("budget"), "Retry summary"]
        )

        result = await summarizer._summarize_channel("Test Channel", sample_messages)

        assert result == "Retry summary"
        retry_kwargs = summarizer._provider_settings.provider.chat_completion.call_args_list[
            1
        ].kwargs
        assert retry_kwargs.get("reasoning_effort") == "low"


# --- Task 1: Prompt injection mitigation tests ---


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_wraps_messages_in_xml_delimiters(
    sample_config, mock_logger, sample_messages
):
    """User prompt wraps message content in <channel_messages> XML delimiters."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        captured: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured.append(messages)
            return "summary"

        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test", sample_messages)

    user_prompt = captured[0][1]["content"]
    assert "<channel_messages>" in user_prompt
    assert "</channel_messages>" in user_prompt
    # Messages text must be inside the delimiters
    assert user_prompt.index("<channel_messages>") < user_prompt.index("User1")
    assert user_prompt.index("User1") < user_prompt.index("</channel_messages>")


@pytest.mark.unit
def test_system_prompt_contains_data_isolation_instruction():
    """System prompt instructs AI to treat XML-delimited content as DATA only."""
    prompt = SYSTEM_PROMPT_TEMPLATE.replace("{language}", "English")
    assert "DATA" in prompt or "data only" in prompt.lower()
    assert "XML" in prompt or "xml" in prompt.lower() or "tags" in prompt.lower()


# --- Task 2: Prompt quality fixes ---


@pytest.mark.unit
def test_system_prompt_no_word_count_range():
    """System prompt must not contain word count ranges like 120-250 or 250-500."""
    prompt = SYSTEM_PROMPT_TEMPLATE.replace("{language}", "English")
    assert "120-250" not in prompt
    assert "250-500" not in prompt
    assert "120" not in prompt
    assert "500 words" not in prompt


@pytest.mark.unit
@pytest.mark.asyncio
async def test_language_instruction_only_in_system_prompt(
    sample_config, mock_logger, sample_messages
):
    """Language instruction appears only in system prompt, not duplicated in user prompt."""
    sample_config.settings.output_language = "English"

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        captured: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured.append(messages)
            return "summary"

        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test", sample_messages)

    system_prompt = captured[0][0]["content"]
    user_prompt = captured[0][1]["content"]
    # System prompt must contain language instruction
    assert "English" in system_prompt
    # User prompt must NOT contain "Respond ONLY in" directive
    assert "Respond ONLY in" not in user_prompt
    assert "respond only in" not in user_prompt.lower()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_verify_instruction_removed_from_user_prompt(
    sample_config, mock_logger, sample_messages
):
    """User prompt must not contain 'VERIFY' character counting instruction."""

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        captured: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured.append(messages)
            return "summary"

        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test", sample_messages)

    user_prompt = captured[0][1]["content"]
    assert "VERIFY" not in user_prompt


@pytest.mark.unit
def test_system_prompt_contains_never_invent_urls():
    """System prompt must instruct AI to never invent URLs."""
    prompt = SYSTEM_PROMPT_TEMPLATE.replace("{language}", "English")
    prompt_lower = prompt.lower()
    assert "never invent" in prompt_lower or "do not invent" in prompt_lower
    assert "url" in prompt_lower or "link" in prompt_lower


# --- Task 3: Output validation layer tests ---


MAX_SUMMARY_CHARS = 3500


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_detects_output_over_3500_chars(
    sample_config, mock_logger, sample_messages
):
    """Summarizer detects when AI output exceeds 3500 characters and retries."""
    long_output = "A" * 4000  # Over 3500
    short_output = "B" * 3000  # Under 3500

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[long_output, short_output]
        )

        result = await summarizer._summarize_channel("Test", sample_messages)

        # Should have retried and returned the shorter output
        assert result == short_output
        assert summarizer._provider_settings.provider.chat_completion.call_count == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_retry_includes_shorten_instruction(
    sample_config, mock_logger, sample_messages
):
    """Retry prompt includes instruction to shorten with the actual character count."""
    long_output = "A" * 4000
    short_output = "B" * 3000

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        captured_calls: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured_calls.append(
                {
                    "messages": messages,
                    "model": model,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "reasoning_effort": reasoning_effort,
                }
            )
            if len(captured_calls) == 1:
                return long_output
            return short_output

        summarizer._provider_settings.provider.chat_completion = capture

        await summarizer._summarize_channel("Test", sample_messages)

        # Second call should have the shorten instruction in the user message
        retry_messages = captured_calls[1]["messages"]
        # There should be an additional message asking to shorten
        last_msg = retry_messages[-1]["content"]
        assert "4000" in last_msg  # mentions actual char count
        assert "3500" in last_msg  # mentions the limit


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_truncates_at_sentence_boundary_as_fallback(
    sample_config, mock_logger, sample_messages
):
    """When retry still exceeds limit, truncate at last complete sentence."""
    long_output = "A" * 4000
    still_long = "First sentence. Second sentence. " + "C" * 3500

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[long_output, still_long]
        )

        result = await summarizer._summarize_channel("Test", sample_messages)

        # Result must be within limit
        assert len(result) <= MAX_SUMMARY_CHARS
        # Should end at a sentence boundary (period, exclamation, or question mark)
        assert result.rstrip().endswith((".", "!", "?"))
        # Warning should be logged
        mock_logger.warning.assert_called()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_length_retry_exception_falls_through_to_truncation(
    sample_config, mock_logger, sample_messages
):
    """When length-reduction retry raises, fall through to sentence-boundary truncation."""
    long_output = "First sentence. Second sentence. " + "C" * 4000

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            side_effect=[long_output, RuntimeError("transient AI error")]
        )

        result = await summarizer._summarize_channel("Test", sample_messages)

        # Should fall back to truncation, not raise
        assert len(result) <= MAX_SUMMARY_CHARS
        assert result.rstrip().endswith((".", "!", "?"))
        mock_logger.error.assert_called()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_no_retry_when_under_limit(
    sample_config, mock_logger, sample_messages
):
    """No retry or truncation when output is within 3500 chars."""
    short_output = "Short summary. Only 30 chars."

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            return_value=short_output
        )

        result = await summarizer._summarize_channel("Test", sample_messages)

        assert result == short_output
        assert summarizer._provider_settings.provider.chat_completion.call_count == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_channel_applies_prompt_extra(sample_config, mock_logger, sample_messages):
    """prompt_extra is appended to system prompt for the matching channel only."""
    sample_config.channels[0].prompt_extra = "Focus on backend roles only."
    # second channel ("Private Group") has no prompt_extra

    captured: list[list[dict]] = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return "ok"

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = capture

        await summarizer._summarize_channel("Test Channel", sample_messages)
        await summarizer._summarize_channel("Private Group", sample_messages)

    assert len(captured) == 2
    test_system = captured[0][0]["content"]
    private_system = captured[1][0]["content"]

    assert "Focus on backend roles only." in test_system
    assert "Focus on backend roles only." not in private_system


# --- Task 6: Base template extraction tests ---


@pytest.mark.unit
def test_load_base_template_default_path_returns_nonempty():
    """`_load_base_template` with the default path returns a non-empty string."""
    content = _load_base_template(_DEFAULT_TEMPLATE_PATH)
    assert isinstance(content, str)
    assert len(content) > 0


@pytest.mark.unit
def test_load_base_template_contains_language_placeholder():
    """Template loaded from file retains the {language} placeholder."""
    content = _load_base_template(_DEFAULT_TEMPLATE_PATH)
    assert "{language}" in content


@pytest.mark.unit
def test_load_base_template_custom_path(tmp_path: Path):
    """`_load_base_template` reads content from an arbitrary path."""
    custom = tmp_path / "custom.txt"
    custom.write_text("Hello {language}!", encoding="utf-8")
    assert _load_base_template(str(custom)) == "Hello {language}!"


@pytest.mark.unit
def test_load_base_template_missing_file_raises(tmp_path: Path):
    """Missing template file raises FileNotFoundError (fail-fast, no silent fallback)."""
    missing = tmp_path / "nonexistent.txt"
    with pytest.raises(FileNotFoundError):
        _load_base_template(str(missing))


@pytest.mark.unit
def test_system_prompt_template_loaded_from_file():
    """Module-level SYSTEM_PROMPT_TEMPLATE equals explicit file load — not a hardcoded literal."""
    fresh = _load_base_template(_DEFAULT_TEMPLATE_PATH)
    assert SYSTEM_PROMPT_TEMPLATE == fresh


@pytest.mark.unit
def test_default_template_path_points_to_existing_file():
    """_DEFAULT_TEMPLATE_PATH resolves to a file that exists on disk."""
    assert Path(_DEFAULT_TEMPLATE_PATH).is_file()


# --- Task 9: Composer wiring tests ---


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarizer_uses_composer_output(sample_config, mock_logger, sample_messages):
    """Summarizer passes composer output as system prompt, not the raw template."""
    from unittest.mock import MagicMock

    from chatbrief.extensions.prompts import PromptComposer

    sentinel_value = "COMPOSER_OUTPUT_SENTINEL_XYZ"
    mock_composer = MagicMock(spec=PromptComposer)
    mock_composer.compose.return_value = sentinel_value

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._composer = mock_composer

        captured: list = []

        async def capture(
            messages: list[dict[str, str]],
            model: str,
            temperature: float,
            max_tokens: int,
            reasoning_effort: str | None = None,
        ) -> str:
            captured.append(messages)
            return "ok"

        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test Channel", sample_messages)

    assert len(captured) == 1
    assert captured[0][0]["content"] == sentinel_value
    mock_composer.compose.assert_called_once()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_channel_without_group_uses_base_and_channel_prompt_extra(
    sample_config, mock_logger, sample_messages
):
    """Channel with no group: composer returns base + channel.prompt_extra only."""
    sample_config.channels[0].prompt_extra = "Only backend."
    sample_config.channels[0].group = None

    captured: list = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return "ok"

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test Channel", sample_messages)

    system_prompt = captured[0][0]["content"]
    assert "Only backend." in system_prompt
    assert SYSTEM_PROMPT_TEMPLATE.replace("{language}", "Russian") in system_prompt
    assert "{language}" not in system_prompt


@pytest.mark.unit
@pytest.mark.asyncio
async def test_channel_with_group_uses_base_group_and_channel_prompt_extra(
    sample_config, mock_logger, sample_messages
):
    """Channel with group: composer returns base + group.prompt_extra + channel.prompt_extra."""
    from chatbrief.config.models import DigestGroupConfig

    group = DigestGroupConfig(name="Jobs", description="Job listings", prompt_extra="Group hint.")
    sample_config.settings.digest_groups = [group]
    sample_config.channels[0].group = "Jobs"
    sample_config.channels[0].prompt_extra = "Channel hint."

    captured: list = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return "ok"

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = capture
        await summarizer._summarize_channel("Test Channel", sample_messages)

    system_prompt = captured[0][0]["content"]
    assert "Group hint." in system_prompt
    assert "Channel hint." in system_prompt
    # group before channel in composition order
    assert system_prompt.index("Group hint.") < system_prompt.index("Channel hint.")


@pytest.mark.unit
def test_summarizer_custom_composer_constructor_type_error(sample_config, mock_logger, monkeypatch):
    """Custom composer with an incompatible constructor raises a helpful TypeError."""
    sample_config.prompts.composer = "tests.test_summarizer.BadComposer"

    class BadComposer:
        def __init__(self, _base_template):
            pass

    monkeypatch.setattr("chatbrief.summarizer.load_class", lambda _path: BadComposer)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        with pytest.raises(TypeError, match="must accept"):
            Summarizer(sample_config, mock_logger)


@pytest.mark.unit
def test_summarizer_custom_composer_invalid_interface(sample_config, mock_logger, monkeypatch):
    """Custom composer that does not implement PromptComposer is rejected."""
    sample_config.prompts.composer = "tests.test_summarizer.BadComposer"

    class BadComposer:
        def __init__(self, _base_template, _language):
            pass

    monkeypatch.setattr("chatbrief.summarizer.load_class", lambda _path: BadComposer)

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        with pytest.raises(TypeError, match="does not implement"):
            Summarizer(sample_config, mock_logger)


@pytest.mark.unit
async def test_summarize_channel_includes_truncation_note(
    sample_config, mock_logger, sample_messages, monkeypatch
):
    """A truncated input includes a note telling the AI older messages were excluded."""
    summarizer = Summarizer(sample_config, mock_logger)

    captured = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return "summary"

    monkeypatch.setattr(summarizer._provider_settings.provider, "chat_completion", capture)

    summarizer.config.settings.max_prompt_chars = 100

    result = await summarizer._summarize_channel("Test Channel", sample_messages)

    assert result == "summary"
    assert len(captured) == 1

    user_prompt = captured[0][1]["content"]

    assert "older message(s) were excluded" in user_prompt
    assert "are NOT part of this digest" in user_prompt


@pytest.mark.unit
async def test_enforce_length_limit_minor_overage_truncates_at_sentence_boundary(
    sample_config, mock_logger
):
    """A small overage is truncated locally without an AI retry."""
    summarizer = Summarizer(sample_config, mock_logger)

    summary = "A" * 3400 + ". " + "B" * 150

    result = await summarizer._enforce_length_limit(
        "Test Channel",
        summary,
        [{"role": "user", "content": "prompt"}],
    )

    assert len(result) <= MAX_SUMMARY_CHARS
    assert result.endswith(".")


@pytest.mark.unit
def test_truncate_at_sentence_boundary_returns_short_text(sample_config, mock_logger):
    """Text already within the limit is returned unchanged."""
    summarizer = Summarizer(sample_config, mock_logger)

    text = "Short summary."

    result = summarizer._truncate_at_sentence_boundary(text, 100)

    assert result == text


@pytest.mark.unit
def test_truncate_at_sentence_boundary_hard_truncates_without_punctuation(
    sample_config, mock_logger
):
    """Text without sentence-ending punctuation is hard-truncated."""
    summarizer = Summarizer(sample_config, mock_logger)

    text = "A" * 100

    result = summarizer._truncate_at_sentence_boundary(text, 50)

    assert result == "A" * 50
    assert len(result) == 50


@pytest.mark.unit
def test_truncate_at_sentence_boundary_uses_last_sentence(sample_config, mock_logger):
    """Text is truncated at the last sentence boundary within the limit."""
    summarizer = Summarizer(sample_config, mock_logger)

    text = "First sentence. Second sentence. " + ("A" * 100)

    result = summarizer._truncate_at_sentence_boundary(text, 40)

    assert result == "First sentence. Second sentence."


@pytest.mark.unit
async def test_summarize_channel_unknown_channel_uses_default_prompt(
    sample_config, mock_logger, sample_messages, monkeypatch
):
    """An unknown channel uses a default ChannelConfig for prompt composition."""
    summarizer = Summarizer(sample_config, mock_logger)

    captured = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return "summary"

    monkeypatch.setattr(summarizer._provider_settings.provider, "chat_completion", capture)

    result = await summarizer._summarize_channel(
        "Unknown Channel",
        sample_messages,
    )

    assert result == "summary"
    assert len(captured) == 1
    mock_logger.warning.assert_called_once_with(
        "Channel 'Unknown Channel' not in config; using default prompt"
    )


@pytest.mark.unit
async def test_enforce_length_limit_retry_failure_keeps_original_summary(
    sample_config, mock_logger, monkeypatch
):
    """If the shortening retry fails, the original over-limit summary is truncated."""
    summarizer = Summarizer(sample_config, mock_logger)

    summary = "A" * (MAX_SUMMARY_CHARS + 201)

    async def fail_retry(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        raise RuntimeError("retry failed")

    monkeypatch.setattr(summarizer._provider_settings.provider, "chat_completion", fail_retry)

    result = await summarizer._enforce_length_limit(
        "Test Channel",
        summary,
        [{"role": "user", "content": "prompt"}],
    )

    assert len(result) <= MAX_SUMMARY_CHARS
    assert result == "A" * MAX_SUMMARY_CHARS


@pytest.mark.unit
async def test_enforce_length_limit_retry_returns_short_summary(
    sample_config, mock_logger, monkeypatch
):
    """A successful shortening retry returns the shorter result."""
    summarizer = Summarizer(sample_config, mock_logger)

    summary = "A" * (MAX_SUMMARY_CHARS + 201)
    shortened = "Shortened summary."

    captured = []

    async def capture(
        messages: list[dict[str, str]],
        model: str,
        temperature: float,
        max_tokens: int,
        reasoning_effort: str | None = None,
    ) -> str:
        captured.append(messages)
        return shortened

    monkeypatch.setattr(summarizer._provider_settings.provider, "chat_completion", capture)

    result = await summarizer._enforce_length_limit(
        "Test Channel",
        summary,
        [{"role": "user", "content": "prompt"}],
    )

    assert result == shortened
    assert len(captured) == 1

    retry_messages = captured[0]

    assert retry_messages[-2] == {
        "role": "assistant",
        "content": summary,
    }
    assert "Shorten to under 3500 characters" in retry_messages[-1]["content"]


@pytest.mark.unit
def test_complete_batch_chunks_preserve_all_long_post_text(sample_config, mock_logger):
    """Complete subject batching fragments long posts without dropping content."""
    from chatbrief.message import Message

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        sample_config.settings.max_prompt_chars = 1200
        summarizer = Summarizer(sample_config, mock_logger)
        original = "A complete post body. " * 180
        message = Message(
            text=original,
            sender="Author",
            timestamp=datetime(2026, 12, 3, 8, 0),
            link="https://t.me/example/1",
            channel_name="Technology",
            has_media=False,
            media_type=None,
        )
        chunks = summarizer._complete_batch_chunks([message])
        fragments = [item for chunk in chunks for item in chunk]
        assert "".join(item.text for item in fragments) == original
        assert all(len(item.text) <= 450 for item in fragments)
        assert fragments[-1].link == message.link
        assert all(item.link is None for item in fragments[:-1])


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_all_complete_merges_every_chunk(sample_config, mock_logger):
    """Oversized complete batches use chunk summaries and a final merge."""
    from chatbrief.message import Message

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        sample_config.settings.max_prompt_chars = 1200
        summarizer = Summarizer(sample_config, mock_logger)
        message = Message(
            text="Full source text. " * 180,
            sender="Author",
            timestamp=datetime(2026, 12, 3, 8, 0),
            link="https://t.me/example/1",
            channel_name="Technology",
            has_media=False,
            media_type=None,
        )
        chunks = summarizer._complete_batch_chunks([message])
        chunk_summarizer = AsyncMock(side_effect=[f"part {i}" for i in range(len(chunks))])
        summarizer._summarize_channel = chunk_summarizer
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            return_value="merged complete summary"
        )
        result = await summarizer.summarize_all_complete(
            {"Technology": [message]}, preserve_source_language=True
        )
        assert chunk_summarizer.await_count == len(chunks)
        assert all(
            call.kwargs["preserve_source_language"] is True
            for call in chunk_summarizer.await_args_list
        )
        if len(chunks) > 1:
            merge_prompt = summarizer._provider_settings.provider.chat_completion.await_args_list[
                0
            ].kwargs["messages"][0]["content"]
            assert "dominant original language" in merge_prompt
        assert result["channel_summaries"]["Technology"] == "merged complete summary"
        assert summarizer._provider_settings.provider.chat_completion.await_count == len(chunks) - 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_subject_digest_prompt_preserves_persian_source_language(sample_config, mock_logger):
    """Subject digests override global English output and request native source script."""
    from chatbrief.message import Message

    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        sample_config.settings.output_language = "English"
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._provider_settings.provider.chat_completion = AsyncMock(
            return_value="خلاصه خبرها"
        )
        message = Message(
            text="امروز تورم مهمی برگزار شد.",
            sender="منبع فارسی",
            timestamp=datetime(2026, 12, 3, 8, 0),
            link="https://t.me/example/1",
            channel_name="Persian source",
            has_media=False,
            media_type=None,
        )
        result = await summarizer.summarize_all_complete(
            {"Persian source": [message]}, preserve_source_language=True
        )
        call = summarizer._provider_settings.provider.chat_completion.await_args
        system_prompt = call.kwargs["messages"][0]["content"]
        user_prompt = call.kwargs["messages"][1]["content"]
        assert "SUBJECT DIGEST LANGUAGE OVERRIDE" in system_prompt
        assert "Persian/Farsi text in Persian script" in system_prompt
        assert "Always respond ONLY in English, regardless" not in system_prompt
        assert "summary in English for Telegram" not in system_prompt
        assert "dominant language" in user_prompt
        assert result["channel_summaries"]["Persian source"] == "خلاصه خبرها"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_summarize_all_can_preserve_each_channel_source_language(
    sample_config, mock_logger, sample_messages
):
    """Regular channel digests can request source-language output."""
    with patch.object(chatbrief.ai_providers, "AsyncOpenAI"):
        summarizer = Summarizer(sample_config, mock_logger)
        summarizer._summarize_channel = AsyncMock(return_value="source-language summary")

        result = await summarizer.summarize_all(
            {"Test Channel": sample_messages}, preserve_source_language=True
        )

        assert result["channel_summaries"]["Test Channel"] == "source-language summary"
        summarizer._summarize_channel.assert_awaited_once_with(
            "Test Channel", sample_messages, preserve_source_language=True
        )
