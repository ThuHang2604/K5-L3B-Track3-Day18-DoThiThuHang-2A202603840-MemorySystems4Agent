from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

from agent_advanced import AdvancedAgent
from agent_baseline import BaselineAgent
from config import load_config
from memory_store import CompactMemoryManager, UserProfileStore, estimate_tokens


def make_config(tmp_path: Path):
    """Config cô lập: state nằm trong tmp_path, ngưỡng compact nhỏ để compact xảy ra sớm."""

    base = load_config(tmp_path)
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return replace(base, state_dir=state_dir, compact_threshold_tokens=80, compact_keep_messages=2, live_mode=False)


def norm(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def ask(agent, user: str, thread: str, message: str) -> str:
    result = agent.reply(user, thread, message)
    assert isinstance(result, dict) and isinstance(result["response"], str)
    return norm(result["response"])


def test_user_markdown_read_write_edit(tmp_path: Path) -> None:
    """User.md: tạo, đọc lại từ instance mới, sửa đúng một lần, không lẫn user, không thoát root."""

    config = make_config(tmp_path)
    store = UserProfileStore(config.state_dir / "profiles")
    assert store.read_text("minh") == "" and store.file_size("minh") == 0

    path = store.write_text("minh", "- Nơi ở: Cần Thơ\n- Quê: Cần Thơ\n")
    store.write_text("thu", "- Nơi ở: Vinh\n")
    assert path == store.path_for("minh") and path.name == "User.md" and path.exists()
    assert store.path_for("minh") != store.path_for("thu")

    assert store.edit_text("minh", "Cần Thơ", "Đà Lạt") is True
    assert store.read_text("minh") == "- Nơi ở: Đà Lạt\n- Quê: Cần Thơ\n"  # chỉ lần xuất hiện đầu
    assert store.edit_text("minh", "Hải Phòng", "x") is False
    assert store.read_text("thu") == "- Nơi ở: Vinh\n"
    assert store.file_size("minh") == len("- Nơi ở: Đà Lạt\n- Quê: Cần Thơ\n".encode("utf-8"))
    assert UserProfileStore(config.state_dir / "profiles").read_text("minh").startswith("- Nơi ở: Đà Lạt")

    # ID nguy hiểm vẫn nằm trong root và không đụng file của user hợp lệ.
    root = store.root_dir.resolve()
    for bad in ("../../etc", "..\\x", "C:/x", "a/../../b"):
        assert store.path_for(bad).resolve().is_relative_to(root)
    assert store.path_for("a/b") != store.path_for("a_b")

    # Agent cập nhật hồ sơ có cấu trúc: correction sửa đúng dòng, giữ dòng khác.
    agent = AdvancedAgent(config, force_offline=True)
    ask(agent, "quang", "t1", "Mình tên là Quang Huy. Mình đang sống ở Hải Phòng.")
    ask(agent, "quang", "t1", "Mình không còn ở Hải Phòng nữa, giờ mình chuyển sang sống ở Cần Thơ.")
    profile = agent.profile_store.read_text("quang")
    assert "- Nơi ở hiện tại: Cần Thơ" in profile and "Hải Phòng" not in profile
    assert "- Tên: Quang Huy" in profile


def test_compact_trigger(tmp_path: Path) -> None:
    """Thread dài phải compact: giữ đúng recent, summary kế thừa fact cũ, counter theo thread."""

    config = make_config(tmp_path)
    manager = CompactMemoryManager(config.compact_threshold_tokens, config.compact_keep_messages)
    manager.append("long", "user", "Mình tên là Bảo Trâm. Mình đang sống ở Vũng Tàu.")
    long_history = []
    for index in range(15):
        text = f"Đoạn log vận hành số {index}: " + "pipeline chạy lại, kiểm tra drift, ghi metric. " * 8
        long_history.append(text)
        manager.append("long", "user", text)
    manager.append("long", "assistant", "gần nhất A")
    manager.append("long", "user", "gần nhất B")

    ctx = manager.context("long")
    assert ctx["messages"] == [{"role": "assistant", "content": "gần nhất A"}, {"role": "user", "content": "gần nhất B"}]
    assert manager.compaction_count("long") >= 3 and ctx["compactions"] == manager.compaction_count("long")
    summary = norm(ctx["summary"])
    assert "bảo trâm" in summary and "vũng tàu" in summary  # fact từ message đầu sống qua nhiều lần nén
    replaced_tokens = sum(estimate_tokens(t) for t in long_history)
    assert 0 < estimate_tokens(ctx["summary"]) < replaced_tokens

    # Thread ngắn không bị compact; thread khác không dùng chung state.
    manager.append("short", "user", "xin chào")
    assert manager.compaction_count("short") == 0
    assert manager.context("short") == {"messages": [{"role": "user", "content": "xin chào"}], "summary": "", "compactions": 0}
    assert manager.context("never") == {"messages": [], "summary": "", "compactions": 0}


def test_cross_session_recall(tmp_path: Path) -> None:
    """Advanced nhớ qua instance + thread mới; Baseline chỉ nhớ trong thread cũ. Kèm correction/nhiễu."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    teach = [
        "Chào bạn, mình tên là Hoàng Yến. Mình đang sống ở Quy Nhơn và làm data engineer.",
        "Mình không còn ở Quy Nhơn nữa, giờ mình chuyển sang sống ở Biên Hòa.",
        "Singapore chỉ là nơi mình đi họp tuần trước, mình không sống ở đó.",
        "Mình đang sống ở Biên Hòa chứ không còn ở Quy Nhơn.",  # giá trị cũ đứng SAU giá trị mới
        "Tuần trước mình ở Singapore nhưng chỉ là đi công tác thôi.",  # "ở" trơn trong câu chuyến đi
        "Security analyst chỉ là câu đùa của team, nghề của mình vẫn là data engineer.",
    ]
    for line in teach:
        baseline.reply("yen", "s1", line)
        advanced.reply("yen", "s1", line)
    advanced.reply("yen", "s1", "Mình có sống ở Quy Nhơn không?")  # câu hỏi không được ghi đè hồ sơ

    question = "Mình tên gì, đang ở đâu và làm nghề gì?"
    same_thread = ask(baseline, "yen", "s1", question)
    assert "hoàng yến" in same_thread and "biên hòa" in same_thread
    fresh_baseline = ask(baseline, "yen", "s2", question)
    assert "hoàng yến" not in fresh_baseline and "biên hòa" not in fresh_baseline
    assert baseline.memory_file_size("yen") == 0 and not hasattr(baseline, "profile_store")

    restarted = AdvancedAgent(config, force_offline=True)
    answer = ask(restarted, "yen", "s3", question)
    assert "hoàng yến" in answer and "biên hòa" in answer and "data engineer" in answer
    for stale in ("quy nhơn", "singapore", "security analyst"):
        assert stale not in answer

    # User khác không thấy hồ sơ của Yến.
    ask(restarted, "khoa", "k1", "Mình tên là Đăng Khoa. Mình ở Hạ Long.")
    other = ask(restarted, "khoa", "k2", question)
    assert "đăng khoa" in other and "hạ long" in other and "hoàng yến" not in other


def test_compact_reduces_prompt_load_on_long_thread(tmp_path: Path) -> None:
    """Thread dài: Advanced compact nên tổng prompt thấp hơn Baseline, và vẫn trả lời được fact đầu thread."""

    config = make_config(tmp_path)
    baseline = BaselineAgent(config, force_offline=True)
    advanced = AdvancedAgent(config, force_offline=True)
    first = "Mình tên là Thanh Tâm."
    baseline.reply("tam", "long", first)
    advanced.reply("tam", "long", first)
    per_turn_base, per_turn_adv = [], []
    for index in range(30):
        text = f"Bản tin kỹ thuật {index}: " + "hệ thống phân tán cần quan sát độ trễ và chi phí. " * 9
        per_turn_base.append(baseline.reply("tam", "long", text)["prompt_tokens"])
        per_turn_adv.append(advanced.reply("tam", "long", text)["prompt_tokens"])

    assert advanced.compaction_count("long") > 0 and baseline.compaction_count("long") == 0
    assert 0 < advanced.prompt_token_usage("long") < baseline.prompt_token_usage("long")
    # Baseline tăng tuyến tính theo lịch sử; Advanced bị chặn quanh profile + summary + recent.
    assert per_turn_base[-1] > per_turn_base[0] * 10
    assert max(per_turn_adv[10:]) < per_turn_base[-1] / 3
    # Token hội thoại là như nhau về thứ tự lớn: compact không làm giảm phần user/assistant.
    assert advanced.token_usage("long") > 0 and baseline.token_usage("long") > 0
    assert "thanh tâm" in ask(advanced, "tam", "long", "Mình tên gì?")
