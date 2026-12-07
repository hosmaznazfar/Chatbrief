"""
AI-powered summarizer using pluggable providers with configurable output language.
"""

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from chatbrief.ai_providers import AIProvider, TokenBudgetExhaustedError, create_provider
from chatbrief.config.models import ChannelConfig, Config, DigestGroupConfig
from chatbrief.extensions.loader import load_class
from chatbrief.extensions.prompts import DefaultComposer, PromptComposer
from chatbrief.message import Message
from chatbrief.xml_escape import escape_xml_delimiters

ERROR_SUMMARY_PREFIX = "Error processing channel"
MAX_SUMMARY_CHARS = 3500
_MINOR_OVERAGE_CHARS = 200  # truncate directly without retry for small overages


def _load_base_template(path: str) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(
            f"Prompt template not found: {path!r}. "
            "Use an absolute path or a path relative to the working directory."
        )
    return p.read_text(encoding="utf-8")


_DEFAULT_TEMPLATE_PATH = str(Path(__file__).parent / "prompts" / "base_summary.txt")
_PACKAGE_DEFAULT_TEMPLATE_PATH = "src/chatbrief/prompts/base_summary.txt"
_LEGACY_DEFAULT_TEMPLATE_PATH = "src/prompts/base_summary.txt"


def __getattr__(name: str) -> str:
    # Lazy module attribute: read template only when accessed, keeping import side-effect free.
    if name == "SYSTEM_PROMPT_TEMPLATE":
        return _load_base_template(_DEFAULT_TEMPLATE_PATH)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@dataclass(slots=True)
class _ProviderSettings:
    """Runtime settings shared by all provider calls made by one summarizer."""

    provider: AIProvider
    model: str
    temperature: float
    max_tokens: int


class Summarizer:  # pylint: disable=too-few-public-methods
    """Generates AI-powered summaries using a pluggable AI provider."""

    def __init__(self, config: Config, logger: logging.Logger):
        """
        Initialize summarizer.

        Args:
            config: Application configuration
            logger: Logger instance
        """
        self.config = config
        self.logger = logger
        self._provider_settings = _ProviderSettings(
            provider=create_provider(
                provider_name=config.settings.ai_provider,
                logger=logger,
                openai_api_key=config.openai_api_key,
                anthropic_api_key=config.anthropic_api_key,
                gemini_api_key=config.gemini_api_key,
                groq_api_key=config.groq_api_key,
                ollama_base_url=config.settings.ollama_base_url,
                api_timeout=config.settings.api_timeout,
            ),
            model=config.settings.ai_model,
            temperature=config.settings.temperature,
            max_tokens=config.settings.max_tokens_per_summary,
        )
        self.output_language = config.settings.output_language
        self._channels_by_name = {ch.name: ch for ch in config.channels}

        # Resolve template path; use absolute bundled default when config holds the sentinel value
        is_default_template = config.prompts.base_template in {
            _DEFAULT_TEMPLATE_PATH,
            _PACKAGE_DEFAULT_TEMPLATE_PATH,
            _LEGACY_DEFAULT_TEMPLATE_PATH,
        }
        template_path = (
            _DEFAULT_TEMPLATE_PATH if is_default_template else config.prompts.base_template
        )
        base_template = _load_base_template(template_path)

        # Build channel-to-group lookup for prompt composition
        groups_by_name: dict[str, DigestGroupConfig] = {
            g.name: g for g in config.settings.digest_groups
        }
        self._channel_to_group: dict[str, DigestGroupConfig | None] = {
            ch.name: groups_by_name.get(ch.group) if ch.group else None for ch in config.channels
        }

        # Instantiate composer (custom dotted-path or built-in DefaultComposer)
        if config.prompts.composer:
            composer_cls = load_class(config.prompts.composer)
            try:
                self._composer: PromptComposer = composer_cls(base_template, self.output_language)
            except TypeError as exc:
                raise TypeError(
                    f"Custom PromptComposer {config.prompts.composer!r} must accept "
                    "(base_template: str, language: str) as constructor arguments. "
                    f"Original error: {exc}"
                ) from exc
            if not isinstance(self._composer, PromptComposer) or not callable(
                getattr(self._composer, "compose", None)
            ):
                raise TypeError(
                    f"Custom composer {config.prompts.composer!r} does not implement "
                    "PromptComposer (missing or non-callable .compose() method)"
                )
        else:
            self._composer = DefaultComposer(base_template, self.output_language)

    async def summarize_all(
        self,
        messages_by_channel: dict[str, list[Message]],
        *,
        preserve_source_language: bool = False,
    ) -> dict[str, Any]:
        """
        Generate complete digest with per-channel summaries.

        Args:
            messages_by_channel: Messages grouped by channel

        Returns:
            Dictionary with 'channel_summaries' and 'overview' (empty string)
        """
        self.logger.info("Starting summarization process")

        # Filter out empty channels
        non_empty_channels = {name: msgs for name, msgs in messages_by_channel.items() if msgs}

        if not non_empty_channels:
            self.logger.warning("No messages to summarize")
            return {"channel_summaries": {}, "overview": ""}

        # Generate per-channel summaries
        self.logger.info(f"Generating summaries for {len(non_empty_channels)} channels")
        channel_summaries = await self._summarize_per_channel(
            non_empty_channels, preserve_source_language=preserve_source_language
        )

        return {"channel_summaries": channel_summaries, "overview": ""}

    async def summarize_all_complete(
        self,
        messages_by_channel: dict[str, list[Message]],
        *,
        preserve_source_language: bool = False,
    ) -> dict[str, Any]:
        """Summarize every supplied message, chunking oversized subject batches safely.

        The ordinary `summarize_all` keeps its historical recent-message truncation
        policy. Scheduled subject digests use this complete-batch variant so no
        eligible post is silently omitted due to prompt-size limits.
        """
        results: dict[str, str] = {}
        for channel_name, messages in messages_by_channel.items():
            if not messages:
                continue
            chunks = self._complete_batch_chunks(messages)
            summaries = [
                await self._summarize_channel(
                    channel_name, chunk, preserve_source_language=preserve_source_language
                )
                for chunk in chunks
            ]
            while len(summaries) > 1:
                merged: list[str] = []
                for index in range(0, len(summaries), 2):
                    if index + 1 == len(summaries):
                        merged.append(summaries[index])
                        continue
                    pair = summaries[index : index + 2]
                    merge_messages = [
                        {
                            "role": "system",
                            "content": (
                                "You consolidate chronological partial digests into one "
                                "accurate final digest. Preserve all distinct factual items "
                                "and links, remove duplication, do not invent details, and "
                                + (
                                    "write in the dominant original language of the source posts. "
                                    "If source languages differ, use the language used by most "
                                    "substantive posts. Preserve original names and quotations."
                                    if preserve_source_language
                                    else "write in the configured output language."
                                )
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"Combine these consecutive parts of the {channel_name} digest. "
                                "Preserve the important information and every distinct post link.\n\n"
                                + "\n\n--- NEXT PART ---\n\n".join(pair)
                            ),
                        },
                    ]
                    merged_text = await self._call_ai_with_retry(channel_name, merge_messages)
                    merged_text = await self._enforce_length_limit(
                        channel_name, merged_text, merge_messages
                    )
                    merged.append(merged_text)
                summaries = merged
            results[channel_name] = summaries[0]
        return {"channel_summaries": results, "overview": ""}

    def _complete_batch_chunks(self, messages: list[Message]) -> list[list[Message]]:
        """Split long posts and pack every fragment under the configured prompt budget."""
        budget = self.config.settings.max_prompt_chars
        fragment_size = max(1, min(450, budget - 256))
        fragments: list[Message] = []
        for message in messages:
            text = message.text or ""
            pieces = [
                text[index : index + fragment_size] for index in range(0, len(text), fragment_size)
            ] or [""]
            for index, piece in enumerate(pieces, 1):
                sender = message.sender
                if len(pieces) > 1:
                    sender = f"{sender} (continued {index}/{len(pieces)})"
                fragments.append(
                    replace(
                        message,
                        text=piece,
                        sender=sender,
                        link=message.link if index == len(pieces) else None,
                    )
                )

        chunks: list[list[Message]] = []
        current: list[Message] = []
        for fragment in fragments:
            candidate = [*current, fragment]
            formatted = self._format_messages_for_prompt(candidate, max_chars=budget)
            if current and len(formatted.splitlines()) < len(candidate):
                chunks.append(current)
                current = [fragment]
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks

    async def _summarize_per_channel(
        self,
        messages_by_channel: dict[str, list[Message]],
        *,
        preserve_source_language: bool = False,
    ) -> dict[str, str]:
        """
        Generate summary for each channel.

        Args:
            messages_by_channel: Messages grouped by channel

        Returns:
            Dictionary mapping channel names to summaries
        """
        summaries = {}

        for channel_name, messages in messages_by_channel.items():
            try:
                summary = await self._summarize_channel(
                    channel_name, messages, preserve_source_language=preserve_source_language
                )
                summaries[channel_name] = summary
                self.logger.info(f"Summarized {channel_name}")
            except Exception as e:  # pylint: disable=broad-exception-caught
                self.logger.error(f"Failed to summarize {channel_name}: {e}")
                summaries[channel_name] = f"{ERROR_SUMMARY_PREFIX}: {str(e)}"

        return summaries

    async def _summarize_channel(
        self,
        channel_name: str,
        messages: list[Message],
        *,
        preserve_source_language: bool = False,
    ) -> str:
        """
        Generate summary for a single channel.

        Args:
            channel_name: Name of the channel
            messages: List of messages

        Returns:
            Summary in the configured output language, or source language when requested
        """
        # Format messages for prompt
        original_count = len(messages)
        messages_text = self._format_messages_for_prompt(
            messages, max_chars=self.config.settings.max_prompt_chars
        )
        actual_count = len(messages_text.splitlines()) if messages_text else 0

        truncation_note = ""
        if actual_count < original_count:
            dropped = original_count - actual_count
            truncation_note = (
                f"\nNOTE: Only the {actual_count} most recent messages are shown below; "
                f"{dropped} older message(s) were excluded due to input size limits "
                f"and are NOT part of this digest.\n"
            )

        prompt = f"""
Analyze the following messages from Telegram channel "{channel_name}" \
and create a concise summary.

CRITICAL - LENGTH CONSTRAINT:
- Telegram has a 4096 character limit per message
- Your summary MUST be NO MORE than 3500 characters (including emojis and formatting)
- This is a hard limit - if exceeded, the message will not be delivered
- Move lower-priority posts to the 📎 Also: section rather than dropping them
{truncation_note}
Apply the QUALITY GATE from the system prompt: drop low-signal posts (photo-only, meta-empty, expired invites, internal admin, author speculation). Quality > completeness.

Response format (TWO sections):

SECTION 1 — Full summaries (most important posts, HARD CAP 5 bullets):
- 1-2 sentences per bullet, max 150-200 characters each
- Emoji at the start of each bullet
- Be concise but informative

SECTION 2 — 📎 Also: (every remaining post that passes the QUALITY GATE)
- One line per post: • Brief subject [→ link] (omit [→ link] if no link in input for that message)
- Use the exact link provided in the input (after the last " | "); if no " | " present, omit the link bracket
- If there are no surviving posts, omit this section entirely

Messages (total: {actual_count}):
<channel_messages>
{escape_xml_delimiters(messages_text)}
</channel_messages>
"""

        channel_cfg = self._channels_by_name.get(channel_name)
        group_cfg = self._channel_to_group.get(channel_name)
        if channel_cfg is not None:
            system_prompt = self._composer.compose(channel_cfg, group_cfg)
        else:
            self.logger.warning(f"Channel {channel_name!r} not in config; using default prompt")
            system_prompt = self._composer.compose(
                ChannelConfig(id=channel_name, name=channel_name), None
            )
        if preserve_source_language:
            # Remove the default template's literal configured-language directives,
            # rather than merely appending a contradictory instruction afterward.
            system_prompt = system_prompt.replace(
                f"Always respond ONLY in {self.output_language}, regardless of the input message language.",
                "Always respond ONLY in the dominant original language of the source posts, using that language's native script.",
            ).replace(
                f"Provide a concise, clearly structured summary in {self.output_language} for Telegram.",
                "Provide a concise, clearly structured summary in the dominant original language of the source posts for Telegram.",
            )
            system_prompt += (
                "\n\nSUBJECT DIGEST LANGUAGE OVERRIDE: Ignore the globally configured "
                "output language for this digest. First identify the language used by the "
                "substantive source posts. Write the entire summary in the dominant original "
                "source language, using its native script (for example, Persian posts must "
                "produce Persian/Farsi text in Persian script, not English transliteration). "
                "If posts contain multiple languages, use the language used by the majority "
                "of substantive posts. Keep proper names, numbers, URLs, and quoted wording "
                "accurate; do not translate merely because the application UI is English."
            )
            prompt += (
                "\n\nLANGUAGE REQUIREMENT: Detect the dominant language of the original "
                "posts and write this digest in that same language and native script."
            )

        chat_messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]

        summary = await self._call_ai_with_retry(channel_name, chat_messages)
        summary = await self._enforce_length_limit(channel_name, summary, chat_messages)

        self.logger.debug(f"Summary for {channel_name}: {len(summary)} chars")
        return summary

    async def _call_ai_with_retry(self, channel_name: str, chat_messages: list) -> str:
        """Call AI provider, retrying with higher token budget on exhaustion."""
        try:
            return await self._provider_settings.provider.chat_completion(
                messages=chat_messages,
                model=self._provider_settings.model,
                temperature=self._provider_settings.temperature,
                max_tokens=self._provider_settings.max_tokens,
            )
        except TokenBudgetExhaustedError:
            retry_max_tokens = self._provider_settings.max_tokens * 3
            self.logger.warning(
                "Token budget exhausted for %s; retrying with max_tokens=%d",
                channel_name,
                retry_max_tokens,
            )
            try:
                return await self._provider_settings.provider.chat_completion(
                    messages=chat_messages,
                    model=self._provider_settings.model,
                    temperature=self._provider_settings.temperature,
                    max_tokens=retry_max_tokens,
                    reasoning_effort="low",
                )
            except Exception as retry_exc:  # pylint: disable=broad-exception-caught
                self.logger.error(
                    "Retry also failed for %s (max_tokens=%d): %s",
                    channel_name,
                    retry_max_tokens,
                    retry_exc,
                )
                raise

    async def _enforce_length_limit(
        self, channel_name: str, summary: str, chat_messages: list
    ) -> str:
        """Request shorter summary if over limit, truncate as last resort."""
        if len(summary) <= MAX_SUMMARY_CHARS:
            return summary

        overage = len(summary) - MAX_SUMMARY_CHARS
        if overage <= _MINOR_OVERAGE_CHARS:
            summary = self._truncate_at_sentence_boundary(summary, MAX_SUMMARY_CHARS)
            self.logger.warning(
                "Summary for %s is %d chars (limit %d, overage %d), truncated at sentence boundary",
                channel_name,
                len(summary),
                MAX_SUMMARY_CHARS,
                overage,
            )
            return summary

        self.logger.warning(
            "Summary for %s is %d chars (limit %d), requesting shorter version",
            channel_name,
            len(summary),
            MAX_SUMMARY_CHARS,
        )
        retry_messages = chat_messages + [
            {"role": "assistant", "content": summary},
            {
                "role": "user",
                "content": (
                    f"Your response was {len(summary)} characters. "
                    f"Shorten to under {MAX_SUMMARY_CHARS} characters."
                ),
            },
        ]
        try:
            summary = await self._provider_settings.provider.chat_completion(
                messages=retry_messages,
                model=self._provider_settings.model,
                temperature=self._provider_settings.temperature,
                max_tokens=self._provider_settings.max_tokens,
            )
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.logger.error("Length-reduction retry failed for %s: %s", channel_name, e)

        if len(summary) > MAX_SUMMARY_CHARS:
            summary = self._truncate_at_sentence_boundary(summary, MAX_SUMMARY_CHARS)
            self.logger.warning(
                "Summary for %s still over limit after retry, "
                "truncated to %d chars at sentence boundary",
                channel_name,
                len(summary),
            )
        return summary

    @staticmethod
    def _truncate_at_sentence_boundary(text: str, max_chars: int) -> str:
        """Truncate text at the last complete sentence within max_chars."""
        if len(text) <= max_chars:
            return text
        truncated = text[:max_chars]
        # Find the last sentence-ending punctuation
        last_period = -1
        for i in range(len(truncated) - 1, -1, -1):
            if truncated[i] in ".!?":
                last_period = i
                break
        if last_period > 0:
            return truncated[: last_period + 1]
        # No sentence boundary found — hard truncate
        return truncated

    def _format_messages_for_prompt(self, messages: list[Message], max_chars: int = 8000) -> str:
        """
        Format messages for inclusion in prompt, keeping the most recent ones within budget.

        Args:
            messages: List of messages (oldest-first)
            max_chars: Maximum total characters of the returned string

        Returns:
            Formatted string with the most recent messages that fit within max_chars
        """
        formatted = []
        for i, msg in enumerate(messages, 1):
            timestamp = msg.timestamp.strftime("%H:%M")
            text = (
                (msg.text[:500] if len(msg.text) > 500 else msg.text)
                .replace("\r", " ")
                .replace("\n", " ")
                .replace(" | ", " - ")
            )
            sender = msg.sender.replace("\r", " ").replace("\n", " ").replace(" | ", " - ")
            link = msg.link if msg.link and msg.link != "#" else ""
            link_part = f" | {link}" if link else ""
            formatted.append(f"{i}. [{timestamp}] {sender}: {text}{link_part}")

        # Select most recent messages that fit within the character budget.
        # Always include at least one message (the most recent).
        selected: list[str] = []
        total = 0
        for line in reversed(formatted):
            added_len = len(line) + (1 if selected else 0)  # +1 for the \n separator
            if total + added_len > max_chars and selected:
                break
            selected.append(line)
            total += added_len

        if len(selected) < len(formatted):
            self.logger.warning(
                "Prompt input truncated: kept %d/%d messages (%d chars) "
                "to fit max_prompt_chars=%d. Oldest messages were dropped.",
                len(selected),
                len(formatted),
                total,
                max_chars,
            )

        # Re-number from 1 so the AI sees a clean 1..N sequence regardless of truncation.
        ordered = list(reversed(selected))
        renumbered = []
        for new_i, line in enumerate(ordered, 1):
            dot_pos = line.find(". ")
            if dot_pos == -1:
                renumbered.append(f"{new_i}. {line}")
            else:
                renumbered.append(f"{new_i}{line[dot_pos:]}")
        return "\n".join(renumbered)
