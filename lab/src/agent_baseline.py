from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from config import LabConfig, load_config
from memory_store import estimate_tokens, extract_profile_updates, is_recall_request, merge_profile, render_recall
from model_provider import build_chat_model


@dataclass
class SessionState:
    messages: list[dict[str, str]] = field(default_factory=list)
    token_usage: int = 0
    prompt_tokens_processed: int = 0


class BaselineAgent:
    """TODO CP2: implement Agent A.

    Requirements:
    - Within-session memory only
    - No persistent `User.md`
    - Should forget long-term facts across new threads
    """

    def __init__(self, config: LabConfig | None = None, force_offline: bool = False) -> None:
        self.config = config or load_config()
        self.force_offline = force_offline
        self.sessions: dict[str, SessionState] = {}

        # (Tuỳ chọn, bonus) bật live mode khi config cho phép, ví dụ:
        # if not force_offline and self.config.live_mode:
        #     self.langchain_agent = self._maybe_build_langchain_agent()
        self.langchain_agent = None

    def reply(self, user_id: str, thread_id: str, message: str) -> dict[str, Any]:
        """Trả dict `{"response", "prompt_tokens", "mode"}`.

        Baseline chỉ có within-session memory: lịch sử được khoá theo `thread_id`, không có
        `User.md`, nên cùng user nhưng sang thread mới sẽ không còn fact cũ.
        """

        if self.langchain_agent is not None:  # live mode (bonus) chưa triển khai
            raise NotImplementedError("Live mode is not implemented in this submission.")
        return self._reply_offline(thread_id, message)

    def token_usage(self, thread_id: str) -> int:
        session = self.sessions.get(thread_id)
        return session.token_usage if session else 0

    def prompt_token_usage(self, thread_id: str) -> int:
        session = self.sessions.get(thread_id)
        return session.prompt_tokens_processed if session else 0

    def compaction_count(self, thread_id: str) -> int:
        # Baseline has no compact memory.
        return 0

    def memory_file_size(self, user_id: str) -> int:
        # Baseline has no persistent memory file, so memory growth is always 0.
        return 0

    def _reply_offline(self, thread_id: str, message: str) -> dict[str, Any]:
        """Đường offline xác định.

        1. Append user message vào session của thread.
        2. Prompt lượt này = toàn bộ lịch sử thread (đã gồm message hiện tại đúng một lần).
        3. Nếu là câu hỏi recall: dựng fact tạm từ các message user *trong thread này* rồi trả lời;
           ngược lại chỉ xác nhận ngắn.
        4. Append assistant, cộng token hội thoại (user + assistant) và token prompt.
        """

        session = self.sessions.setdefault(thread_id, SessionState())
        session.messages.append({"role": "user", "content": message})
        prompt_tokens = sum(estimate_tokens(m["content"]) for m in session.messages)

        if is_recall_request(message):
            facts: dict[str, str] = {}
            for item in session.messages:
                if item["role"] == "user":
                    facts = merge_profile(facts, extract_profile_updates(item["content"]))
            response = render_recall(facts, message, scope="lịch sử phiên này")
        else:
            response = "Đã ghi nhận trong phiên này."

        session.messages.append({"role": "assistant", "content": response})
        session.token_usage += estimate_tokens(message) + estimate_tokens(response)
        session.prompt_tokens_processed += prompt_tokens
        return {"response": response, "prompt_tokens": prompt_tokens, "mode": "offline"}

    def _maybe_build_langchain_agent(self):
        """TUỲ CHỌN (bonus live mode) — bỏ qua được nếu chỉ làm offline.

        Optionally wire `create_agent` + `InMemorySaver` here.

        Use `build_chat_model(self.config.model)` so the baseline can run with any supported provider.
        """

        raise NotImplementedError
