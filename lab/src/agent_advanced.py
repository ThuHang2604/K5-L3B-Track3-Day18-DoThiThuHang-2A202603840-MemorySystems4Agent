from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from config import LabConfig, load_config
from memory_store import (
    CompactMemoryManager,
    UserProfileStore,
    estimate_tokens,
    extract_profile_updates,
    is_recall_request,
    merge_profile,
    summary_facts,
    render_ack,
    render_recall,
)
from model_provider import build_chat_model


@dataclass
class AgentContext:
    user_id: str
    memory_path: str


class AdvancedAgent:
    """TODO CP3: implement Agent B / Advanced Agent.

    Required memory layers:
    1. within-session memory
    2. persistent `User.md`
    3. compact memory for long threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.profile_store = UserProfileStore(self.config.state_dir / "profiles")
        self.compact_memory = CompactMemoryManager(
            threshold_tokens=self.config.compact_threshold_tokens,
            keep_messages=self.config.compact_keep_messages,
        )
        self.thread_tokens: dict[str, int] = {}
        self.thread_prompt_tokens: dict[str, int] = {}
        self._current_message = ""

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Trả dict `{"response", "prompt_tokens", "profile_updates", "mode"}`."""

        if self.langchain_agent is not None:  # live mode (bonus) chưa triển khai
            raise NotImplementedError("Live mode is not implemented in this submission.")
        return self._reply_offline(user_id, thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        return self.thread_tokens.get(thread_id, 0)

    def prompt_token_usage(self, thread_id: str) -> int:
        return self.thread_prompt_tokens.get(thread_id, 0)

    def memory_file_size(self, user_id: str) -> int:
        return self.profile_store.file_size(user_id)

    def compaction_count(self, thread_id: str) -> int:
        return self.compact_memory.compaction_count(thread_id)

    def _reply_offline(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Đường offline xác định, đúng thứ tự của CP3:

        1. Trích fact ổn định từ message (bỏ câu hỏi, xử lý correction/nhiễu).
        2. Ghi fact vào `User.md` (persistent, đọc lại được sau khi tạo instance mới).
        3. Append message user vào compact memory của thread.
        4. Ước lượng prompt = User.md + summary + recent messages (đã gồm message hiện tại).
        5. Sinh response từ hồ sơ bền vững (+ fact còn trong summary/recent của thread).
        6. Append assistant và cộng counter.
        """

        self._current_message = message
        updates = extract_profile_updates(message)
        changed = self.profile_store.apply_updates(user_id, updates)
        self.compact_memory.append(thread_id, "user", message)
        prompt_tokens = self._estimate_prompt_context_tokens(user_id, thread_id)
        response = self._offline_response(user_id, thread_id, message) if is_recall_request(message) else render_ack(changed)
        self.compact_memory.append(thread_id, "assistant", response)
        self.thread_tokens[thread_id] = self.thread_tokens.get(thread_id, 0) + estimate_tokens(message) + estimate_tokens(response)
        self.thread_prompt_tokens[thread_id] = self.thread_prompt_tokens.get(thread_id, 0) + prompt_tokens
        return {"response": response, "prompt_tokens": prompt_tokens, "profile_updates": changed, "mode": "offline"}

    def _estimate_prompt_context_tokens(self, user_id: str, thread_id: str) -> int:
        """Context mang vào một lượt: User.md + compact summary + recent messages.

        Message user hiện tại đã nằm trong `recent` sau bước append nên chỉ được tính một lần;
        nếu `keep_messages=0` khiến nó bị nén mất, cộng bù đúng một lần.
        """

        ctx = self.compact_memory.context(thread_id)
        messages = ctx["messages"]
        total = estimate_tokens(self.profile_store.read_text(user_id)) + estimate_tokens(str(ctx["summary"]))
        total += sum(estimate_tokens(m["content"]) for m in messages)
        if not messages or messages[-1] != {"role": "user", "content": self._current_message}:
            total += estimate_tokens(self._current_message)
        return total

    def _offline_response(self, user_id: str, thread_id: str, message: str) -> str:
        """Trả lời recall từ hồ sơ bền vững; fact trong summary/recent của thread chỉ dùng để
        lấp field hồ sơ chưa có (hồ sơ là nguồn ưu tiên vì nó đã xử lý correction)."""

        ctx = self.compact_memory.context(thread_id)
        thread_facts = summary_facts(str(ctx["summary"]))
        for item in ctx["messages"]:
            if item["role"] == "user":
                thread_facts = merge_profile(thread_facts, extract_profile_updates(item["content"]))
        profile = self.profile_store.facts(user_id)
        facts = {**thread_facts, **profile}
        return render_recall(facts, message, scope="hồ sơ đã lưu")

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Wire a live agent with tools and compact middleware.

        High-level design:
        - `build_chat_model(self.config.model)` for the selected provider
        - `InMemorySaver` for short-term thread state
        - tool to read `User.md`
        - tool to write/edit `User.md`
        - dynamic prompt that injects profile memory
        - summarization middleware for long threads
        """

        raise NotImplementedError
