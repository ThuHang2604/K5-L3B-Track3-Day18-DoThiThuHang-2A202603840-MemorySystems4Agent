from __future__ import annotations

import json
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import estimate_tokens

COLUMNS = (
    "Agent",
    "Agent tokens only",
    "Prompt tokens processed",
    "Cross-session recall",
    "Response quality",
    "Memory growth (bytes)",
    "Compactions",
)
_HEDGES = ("chưa có thông tin", "không biết", "chưa biết", "không nhớ")
_CONCISE_TOKENS = 120


@dataclass
class BenchmarkRow:
    agent_name: str
    agent_tokens_only: int
    prompt_tokens_processed: int
    recall_score: float
    response_quality: float
    memory_growth_bytes: int
    compactions: int


def load_conversations(path: Path) -> list[dict[str, Any]]:
    """Đọc dataset JSON (list conversation có `id`, `user_id`, `turns`, `recall_questions`)."""

    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a JSON list of conversations")
    for conv in data:
        missing = {"id", "user_id", "turns", "recall_questions"} - set(conv)
        if missing:
            raise ValueError(f"conversation {conv.get('id')!r} is missing {sorted(missing)}")
    return data


def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "").casefold()


def recall_points(answer: str, expected: list[str]) -> float:
    """1 nếu chứa đủ mọi chuỗi kỳ vọng, 0.5 nếu chứa một phần, 0 nếu không có / expected rỗng.

    So khớp sau khi chuẩn hoá Unicode NFC + casefold ở cả hai phía.
    """

    if not expected:
        return 0
    text = _norm(answer)
    hits = sum(1 for item in expected if _norm(item) in text)
    if hits == len(expected):
        return 1
    return 0.5 if hits else 0


def heuristic_quality(answer: str, expected: list[str]) -> float:
    """Điểm chất lượng offline 0–5 (heuristic, KHÔNG phải đánh giá ngữ nghĩa của LLM):

    - 3.0 × recall_points  : nhớ đúng fact (0 / 1.5 / 3)
    - +1.0 nếu ngắn gọn    : 0 < estimate_tokens(answer) ≤ 120 (người dùng dataset yêu cầu trả lời gọn)
    - +1.0 nếu dứt khoát   : không chứa câu né kiểu "chưa có thông tin", "không biết"
    Chuỗi rỗng → 0. Kết quả làm tròn 2 chữ số và kẹp trong [0, 5].
    """

    if not (answer or "").strip():
        return 0.0
    score = 3.0 * recall_points(answer, expected)
    tokens = estimate_tokens(answer)
    if 0 < tokens <= _CONCISE_TOKENS:
        score += 1.0
    if not any(h in _norm(answer) for h in _HEDGES):
        score += 1.0
    return round(min(5.0, max(0.0, score)), 2)


def run_agent_benchmark(agent_name: str, agent, conversations: list[dict[str, Any]], config) -> BenchmarkRow:
    """Chạy một agent qua toàn bộ conversation của một suite.

    - Mỗi conversation dùng một training thread riêng; ngay sau đó mỗi câu recall dùng một
      thread mới chưa có message (`<conv>::recall-<i>`).
    - Agent chỉ nhận `question`; `expected_contains` chỉ dùng trong hàm chấm.
    - Token/prompt/compaction cộng trên MỌI thread đã dùng (training + recall).
    - Memory growth = tổng kích thước hồ sơ các user sau trừ trước khi chạy suite.
    """

    users = sorted({conv["user_id"] for conv in conversations})
    size_before = {user: agent.memory_file_size(user) for user in users}
    threads: list[str] = []
    recall_scores: list[float] = []
    quality_scores: list[float] = []
    details: list[dict[str, Any]] = []

    for conv in conversations:
        user_id = conv["user_id"]
        train_thread = f"{conv['id']}::train"
        threads.append(train_thread)
        for turn in conv["turns"]:
            agent.reply(user_id, train_thread, turn)
        for index, item in enumerate(conv["recall_questions"], start=1):
            recall_thread = f"{conv['id']}::recall-{index}"
            threads.append(recall_thread)
            result = agent.reply(user_id, recall_thread, item["question"])
            answer = result.get("response", "") if isinstance(result, dict) else ""
            expected = list(item.get("expected_contains", []))
            recall_scores.append(recall_points(answer, expected))
            quality_scores.append(heuristic_quality(answer, expected))
            details.append({"conversation": conv["id"], "question": item["question"], "answer": answer,
                            "recall": recall_scores[-1], "quality": quality_scores[-1]})

    count = len(recall_scores)
    row = BenchmarkRow(
        agent_name=agent_name,
        agent_tokens_only=sum(agent.token_usage(t) for t in threads),
        prompt_tokens_processed=sum(agent.prompt_token_usage(t) for t in threads),
        recall_score=round(sum(recall_scores) / count, 4) if count else 0.0,
        response_quality=round(sum(quality_scores) / count, 4) if count else 0.0,
        memory_growth_bytes=sum(agent.memory_file_size(u) - size_before[u] for u in users),
        compactions=sum(agent.compaction_count(t) for t in threads),
    )
    row.details = details  # type: ignore[attr-defined]  # dùng cho in chi tiết, không thuộc bảng
    return row


def format_rows(rows: list[BenchmarkRow]) -> str:
    """Bảng markdown với đúng 6 chỉ số + cột tên agent."""

    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "|".join(["---"] + ["---:"] * (len(COLUMNS) - 1)) + "|"]
    for row in rows:
        values = [
            row.agent_name,
            f"{row.agent_tokens_only:,}",
            f"{row.prompt_tokens_processed:,}",
            f"{row.recall_score:.3f}",
            f"{row.response_quality:.2f}",
            f"{row.memory_growth_bytes:,}",
            f"{row.compactions:,}",
        ]
        lines.append("| " + " | ".join(values) + " |")
    return "\n".join(lines)


def run_suite(title: str, dataset: Path, config, show_details: bool = True) -> list[BenchmarkRow]:
    conversations = load_conversations(dataset)
    turns = sum(len(c["turns"]) for c in conversations)
    questions = sum(len(c["recall_questions"]) for c in conversations)
    rows: list[BenchmarkRow] = []
    with tempfile.TemporaryDirectory(prefix="day18-bench-") as tmp:
        for name, cls in (("Baseline", BaselineAgent), ("Advanced", AdvancedAgent)):
            state_dir = Path(tmp) / name.lower()
            state_dir.mkdir(parents=True)
            agent = cls(replace(config, state_dir=state_dir, live_mode=False), force_offline=True)
            rows.append(run_agent_benchmark(name, agent, conversations, config))
            if name == "Advanced":
                users = sorted({c["user_id"] for c in conversations})
                profiles = {u: agent.profile_store.read_text(u) for u in users}

    print(f"## {title}")
    print(f"Dataset: {dataset.relative_to(config.base_dir).as_posix()} | conversations={len(conversations)} "
          f"| turns={turns} | recall_questions={questions} | threshold={config.compact_threshold_tokens} "
          f"| keep={config.compact_keep_messages}")
    print()
    print(format_rows(rows))
    print()
    if show_details:
        print("Recall chi tiết (B = Baseline, A = Advanced):")
        base_details = rows[0].details  # type: ignore[attr-defined]
        adv_details = rows[1].details  # type: ignore[attr-defined]
        for b, a in zip(base_details, adv_details):
            print(f"- [{a['conversation']}] {a['question']}  → B recall={b['recall']} q={b['quality']} | "
                  f"A recall={a['recall']} q={a['quality']}")
        print()
        for user, text in profiles.items():
            print(f"User.md cuối suite của `{user}` (Advanced):")
            print("```markdown")
            print(text.rstrip())
            print("```")
        print()
    return rows


def main() -> None:
    """Chạy hai suite Standard và Long-Context Stress, mỗi suite có state tạm riêng."""

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    config = load_config(Path(__file__).resolve().parents[2])
    data_dir = config.base_dir / "lab/raw-data"
    run_suite("Standard benchmark", data_dir / "conversations.json", config)
    run_suite("Long-context stress benchmark", data_dir / "advanced_long_context.json", config)
    print("Ghi chú: token là ước lượng ceil(ký tự/4) offline, không phải hoá đơn API; "
          "quality là heuristic 3×recall + 1 (≤120 token) + 1 (không né), thang 0–5.")


if __name__ == "__main__":
    main()
