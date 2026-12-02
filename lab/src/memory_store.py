from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from vi_text import find_known_locations, normalize_text, split_sentences

# Schema gợi ý (CHO SẴN): các field mà câu hỏi recall trong `lab/raw-data/` cần tới.
# Không bắt buộc lưu đúng dạng key-value này (lưu câu khẳng định nguyên văn rồi truy xuất
# theo từ khoá cũng được); tách fact thành field có cấu trúc là hướng bonus "Entity extraction".
PROFILE_FIELDS = {
    "name": "Tên",
    "location": "Nơi ở hiện tại",
    "profession": "Nghề nghiệp hiện tại",
    "response_style": "Style trả lời mong muốn",
    "interests": "Mối quan tâm kỹ thuật",
    "favorite_drink": "Đồ uống yêu thích",
    "favorite_food": "Món ăn yêu thích",
    "pet": "Thú cưng",
}

# Field dạng danh sách: nhiều câu nói khác nhau cùng mô tả một preference, nên giữ vài ghi chú
# gần nhất (đã khử trùng lặp) thay vì để câu sau ghi đè hoàn toàn câu trước.
LIST_FIELDS = {"response_style": 3, "interests": 4}
LIST_SEPARATOR = " | "

PROFILE_HEADER = "# User Profile"


# ---------------------------------------------------------------------------
# Estimator
# ---------------------------------------------------------------------------

def estimate_tokens(text: str) -> int:
    """Ước lượng token xác định, dùng chung cho mọi agent và benchmark.

    Quy tắc: bỏ khoảng trắng hai đầu; chuỗi rỗng → 0; ngược lại ceil(số ký tự / 4).
    Đây là xấp xỉ thô (tiếng Việt có dấu thường tốn token hơn tiếng Anh với tokenizer thật),
    nhưng ổn định và đủ để so sánh tương đối giữa hai agent trên cùng input.
    """

    stripped = (text or "").strip()
    if not stripped:
        return 0
    return max(1, math.ceil(len(stripped) / 4))


# ---------------------------------------------------------------------------
# Persistent profile store (User.md)
# ---------------------------------------------------------------------------

_SAFE_ID = re.compile(r"[^0-9A-Za-z_-]+")


@dataclass
class UserProfileStore:
    """Persistent storage for `User.md`: mỗi user một file `<root>/<slug>/User.md`."""

    root_dir: Path

    def path_for(self, user_id: str) -> Path:
        raw = str(user_id or "").strip()
        if not raw:
            raise ValueError("user_id must not be empty")
        slug = _SAFE_ID.sub("_", raw).strip("_")
        if not slug or slug != raw:
            # ID có ký tự lạ (../, \\, :, dấu tiếng Việt...): thêm hash của ID gốc để hai ID
            # khác nhau không bao giờ bị chuẩn hoá về cùng một thư mục.
            digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
            slug = f"{slug or 'user'}-{digest}"
        root = Path(self.root_dir).resolve()
        path = (root / slug / "User.md").resolve()
        if not path.is_relative_to(root):  # phòng thủ thêm một lớp
            raise ValueError(f"unsafe user_id: {user_id!r}")
        return path

    def read_text(self, user_id: str) -> str:
        path = self.path_for(user_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def write_text(self, user_id: str, content: str) -> Path:
        path = self.path_for(user_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        # newline="" để byte trên đĩa đúng bằng nội dung (không đổi \n thành \r\n trên Windows).
        with path.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return path

    def edit_text(self, user_id: str, search_text: str, replacement: str) -> bool:
        if not search_text:
            return False
        current = self.read_text(user_id)
        if search_text not in current:
            return False
        self.write_text(user_id, current.replace(search_text, replacement, 1))
        return True

    def file_size(self, user_id: str) -> int:
        path = self.path_for(user_id)
        return path.stat().st_size if path.exists() else 0

    # ---- helper có cấu trúc (không thuộc interface bắt buộc) ----

    def facts(self, user_id: str) -> dict[str, str]:
        return parse_profile(self.read_text(user_id))

    def apply_updates(self, user_id: str, updates: dict[str, str]) -> dict[str, str]:
        """Gộp fact mới vào User.md. Trả về các field thực sự thay đổi.

        - Field đơn (tên, nơi ở, nghề...): giá trị mới thay giá trị cũ (correction).
          Nếu dòng đã có, dùng `edit_text` để sửa đúng dòng đó.
        - Field danh sách (style, interests): thêm ghi chú mới, giữ N ghi chú gần nhất.
        """

        if not updates:
            return {}
        text = self.read_text(user_id)
        current = parse_profile(text)
        merged = merge_profile(current, updates)
        changed = {k: v for k, v in merged.items() if current.get(k) != v}
        if not changed:
            return {}
        if text.startswith(PROFILE_HEADER):
            for key, value in changed.items():
                label = PROFILE_FIELDS[key]
                if key in current:
                    old_line = f"- {label}: {current[key]}\n"
                    new_line = f"- {label}: {value}\n"
                    if self.edit_text(user_id, old_line, new_line):
                        continue
                # Field mới hoặc edit không khớp: dựng lại file từ dict đã gộp.
                self.write_text(user_id, render_profile(merged))
                break
        else:
            self.write_text(user_id, render_profile(merged))
        return changed


def render_profile(facts: dict[str, str]) -> str:
    lines = [PROFILE_HEADER, ""]
    for key, label in PROFILE_FIELDS.items():
        if facts.get(key):
            lines.append(f"- {label}: {facts[key]}")
    return "\n".join(lines) + "\n"


def parse_profile(text: str) -> dict[str, str]:
    """Đọc ngược `User.md` do `render_profile` tạo. Dòng lạ được bỏ qua."""

    label_to_key = {label: key for key, label in PROFILE_FIELDS.items()}
    facts: dict[str, str] = {}
    for line in (text or "").splitlines():
        match = re.match(r"^- (.+?): (.+)$", line.strip())
        if match and match.group(1) in label_to_key:
            facts[label_to_key[match.group(1)]] = match.group(2).strip()
    return facts


def merge_profile(current: dict[str, str], updates: dict[str, str]) -> dict[str, str]:
    merged = dict(current)
    for key, value in updates.items():
        value = normalize_text(value)
        if not value or key not in PROFILE_FIELDS:
            continue
        if key in LIST_FIELDS:
            items = [x for x in merged.get(key, "").split(LIST_SEPARATOR) if x]
            for item in value.split(LIST_SEPARATOR):
                folded = item.casefold()
                items = [x for x in items if x.casefold() != folded]
                items.append(item)
            merged[key] = LIST_SEPARATOR.join(items[-LIST_FIELDS[key]:])
        else:
            merged[key] = value
    return merged


# ---------------------------------------------------------------------------
# Fact extraction
# ---------------------------------------------------------------------------

_QUESTION_END = re.compile(r"(?:\b|\s)(gì|nào|đâu|ai|chưa|không|bao nhiêu|sao)\s*[.!?…]*$")
# Cue phủ định / nhiễu trong một mệnh đề: địa danh hoặc nghề nằm trong mệnh đề có cue này
# không được coi là fact hiện tại.
_NEGATIVE_CUES = (
    "không còn", "không phải", "không sống", "chỉ là", "đùa", "đừng", "nếu", "họp",
    "lúc đầu", "trước đó", "ví dụ cũ", "thông tin cũ", "đã từng", "từng ở", "hồi trước",
)
_RESIDENCE_CUES = ("ở", "sống", "chuyển", "nơi ở")
_CLAUSE_SPLIT = re.compile(r",|;|:|\s+(?:chứ|nhưng|dù)\s+", re.IGNORECASE)
_PROFESSION = re.compile(
    r"(?<!\w)([A-Za-z][A-Za-z0-9/+\-]*\s+(?:engineer|developer|manager|scientist|designer|analyst|architect))(?!\w)",
    re.IGNORECASE,
)
_STYLE_KEYWORDS = ("ngắn", "gọn", "bullet", "ví dụ", "cấu trúc", "chi tiết", "trade-off", "so sánh")
_INTEREST_STOP = ("không thích", "thích kiểu", "thích cách")


def is_question(sentence: str) -> bool:
    sentence = normalize_text(sentence)
    if not sentence:
        return False
    return sentence.endswith("?") or bool(_QUESTION_END.search(sentence))


def _clauses(sentence: str) -> list[str]:
    return [c.strip() for c in _CLAUSE_SPLIT.split(sentence) if c and c.strip()]


def _has_negative(clause: str) -> bool:
    folded = clause.casefold()
    return any(cue in folded for cue in _NEGATIVE_CUES)


def _extract_name(sentence: str) -> str | None:
    match = re.search(r"(?:tên (?:mình |tôi |em |của mình )?là|mình tên|tôi tên|em tên)\s+(?:là\s+)?(.+)", sentence, re.IGNORECASE)
    if not match:
        return None
    words = []
    for word in match.group(1).split():
        token = word.strip(".,!?;:")
        if not token or not token[0].isupper():
            break
        words.append(token)
        if word != token or len(words) == 4:
            break
    return " ".join(words) or None


_TRIP_CUES = ("họp", "chỉ là", "đùa", "công tác", "du lịch", "ghé")
_STRONG_RESIDENCE_CUES = ("sống", "nơi ở", "chuyển", "đang ở", "hiện ở")


def _extract_location(sentence: str) -> str | None:
    # Câu có dấu hiệu chuyến đi/nhiễu ("chỉ là đi họp", "công tác"...): mệnh đề chỉ có "ở" trơn
    # như "tuần trước mình ở Singapore" không đủ để coi là nơi ở; cần cue mạnh ("sống", "đang ở").
    trip_sentence = any(cue in sentence.casefold() for cue in _TRIP_CUES)
    found = None
    for clause in _clauses(sentence):
        folded = clause.casefold()
        if _has_negative(clause) or not any(cue in folded for cue in _RESIDENCE_CUES):
            continue
        if trip_sentence and not any(cue in folded for cue in _STRONG_RESIDENCE_CUES):
            continue
        for location, start in find_known_locations(clause):
            prefix = normalize_text(clause)[:start].casefold().rstrip()
            if prefix.endswith("từ"):  # "từ Huế sang Đà Nẵng" → Huế là giá trị cũ
                continue
            found = location
    return found


def _extract_profession(sentence: str) -> str | None:
    found = None
    for clause in _clauses(sentence):
        if _has_negative(clause):
            continue
        folded = clause.casefold()
        if not any(cue in folded for cue in ("làm", "nghề", "chuyển sang", "là ")):
            continue
        for match in _PROFESSION.finditer(clause):
            words = match.group(1).split()
            found = " ".join([words[0]] + [w.lower() for w in words[1:]])
    return found


def _extract_after(pattern: str, sentence: str) -> str | None:
    match = re.search(pattern, sentence, re.IGNORECASE)
    if not match:
        return None
    value = re.split(r"[,.!?;]| nhưng | như cũ| để | vì ", match.group(1))[0].strip()
    if not value or value.casefold() in {"gì", "nào", "ai"}:
        return None
    return value


def _extract_style(sentence: str) -> str | None:
    folded = sentence.casefold()
    index = folded.rfind("trả lời")
    if index < 0:
        return None
    phrase = sentence[index + len("trả lời"):].strip(" :,.")
    phrase = re.sub(r"^(?:mình thích|cũng vẫn giữ nguyên)\s*:?\s*", "", phrase, flags=re.IGNORECASE)
    if not any(k in phrase.casefold() for k in _STYLE_KEYWORDS):
        return None
    return phrase.rstrip(" .!") or None


def _extract_interest(sentence: str) -> str | None:
    folded = sentence.casefold()
    if any(stop in folded for stop in _INTEREST_STOP) or "trả lời" in folded:
        return None
    # Chỉ nhận khi chủ ngữ là người dùng ("mình thích", "mình vẫn thích", "mình đang quan tâm"),
    # tránh khớp nhầm "yêu thích", "giải thích".
    match = re.search(
        r"(?<!\w)(?:mình|tôi|em)\s+(?:\w+\s+)?(?:thích|quan tâm(?:\s+(?:nhiều|nhất))?(?:\s+(?:đến|tới))?)\s+(.+)",
        sentence,
        re.IGNORECASE,
    )
    if not match:
        return None
    value = re.split(r"[.!?;:]| vì | để | hơn là ", match.group(1))[0].strip(" ,")
    if not value or value.casefold().startswith(("không", "hơn", "tin này", "kiểu")):
        return None
    return value


def extract_profile_updates(message: str) -> dict[str, str]:
    """Chuyển lời user thành fact ổn định theo `PROFILE_FIELDS`.

    - Bỏ câu hỏi (kết thúc bằng "?" hoặc bằng từ hỏi như "gì", "đâu", "không").
    - Tách câu → mệnh đề (dấu phẩy, "chứ", "nhưng", "dù"...). Địa danh/nghề nằm trong mệnh đề
      có cue phủ định hoặc nhiễu ("không còn", "chỉ là", "đùa", "đi họp", "nếu", "trước đó"...)
      bị bỏ qua; giá trị khẳng định xuất hiện sau cùng thắng → xử lý correction.
    - Field danh sách (style, interests) trả về ghi chú nguyên văn ngắn.
    """

    updates: dict[str, str] = {}
    styles: list[str] = []
    interests: list[str] = []
    for sentence in split_sentences(message):
        if is_question(sentence):
            continue
        if name := _extract_name(sentence):
            updates["name"] = name
        if location := _extract_location(sentence):
            updates["location"] = location
        if profession := _extract_profession(sentence):
            updates["profession"] = profession
        if drink := (_extract_after(r"đồ uống yêu thích(?: của mình)? là\s+(.+)", sentence)
                     or _extract_after(r"(?:vẫn|hay|thường) uống\s+(.+)", sentence)):
            updates["favorite_drink"] = drink
        if food := _extract_after(r"món(?: ăn)? yêu thích(?: của mình)? là\s+(.+)", sentence):
            updates["favorite_food"] = food
        if pet := _extract_after(r"(?<!\w)nuôi\s+(?:một\s+)?(?:bé\s+|con\s+)?(.+)", sentence):
            updates["pet"] = pet
        if style := _extract_style(sentence):
            styles.append(style)
        if interest := _extract_interest(sentence):
            interests.append(interest)
    if styles:
        updates["response_style"] = LIST_SEPARATOR.join(styles)
    if interests:
        updates["interests"] = LIST_SEPARATOR.join(interests)
    return updates


# ---------------------------------------------------------------------------
# Recall rendering (dùng chung cho hai agent offline)
# ---------------------------------------------------------------------------

_FIELD_TRIGGERS = {
    "name": ("tên", "là ai"),
    "location": ("ở đâu", "nơi ở", "sống", "còn ở", "đang ở"),
    "profession": ("nghề", "làm gì"),
    "response_style": ("style", "kiểu trả lời", "trả lời"),
    "interests": ("quan tâm", "là ai", "tóm tắt"),
    "favorite_drink": ("đồ uống", "uống"),
    "favorite_food": ("món",),
    "pet": ("nuôi", "thú cưng", "con gì"),
}
_RECALL_CUES = ("nhắc lại", "tóm tắt", "nhớ lại", "là ai", "biết")


def is_recall_request(message: str) -> bool:
    folded = normalize_text(message).casefold()
    return any(is_question(s) for s in split_sentences(message)) or any(c in folded for c in _RECALL_CUES)


def requested_fields(message: str) -> list[str]:
    folded = normalize_text(message).casefold()
    return [key for key, triggers in _FIELD_TRIGGERS.items() if any(t in folded for t in triggers)]


def render_recall(facts: dict[str, str], message: str, scope: str) -> str:
    """Trả lời câu hỏi recall chỉ bằng giá trị *hiện tại* trong `facts` (không nêu giá trị cũ)."""

    fields = requested_fields(message) or list(PROFILE_FIELDS)
    known = [(k, facts[k]) for k in fields if facts.get(k)]
    missing = [PROFILE_FIELDS[k].lower() for k in fields if not facts.get(k)]
    if not known:
        return f"Mình chưa có thông tin này trong {scope}."
    lines = [f"Theo {scope}:"]
    lines += [f"- {PROFILE_FIELDS[k]}: {v}" for k, v in known]
    if missing and requested_fields(message):
        lines.append(f"- Chưa có: {', '.join(missing)}")
    return "\n".join(lines)


def render_ack(changed: dict[str, str]) -> str:
    if not changed:
        return "Đã ghi nhận."
    parts = [f"{PROFILE_FIELDS[k].lower()} = {v.split(LIST_SEPARATOR)[-1]}" for k, v in changed.items()]
    return "Đã ghi nhận. Cập nhật: " + "; ".join(parts) + "."


# ---------------------------------------------------------------------------
# Compact memory
# ---------------------------------------------------------------------------

_SUMMARY_FACTS = "Facts:"
_SUMMARY_NOTES = "Notes:"
_GIST_WORDS = 14


def _gist(content: str) -> str:
    words = normalize_text(content).split()
    text = " ".join(words[:_GIST_WORDS])
    return text + ("…" if len(words) > _GIST_WORDS else "")


def _parse_summary(summary: str) -> tuple[dict[str, str], list[str]]:
    facts: dict[str, str] = {}
    notes: list[str] = []
    label_to_key = {label: key for key, label in PROFILE_FIELDS.items()}
    for line in (summary or "").splitlines():
        line = line.strip()
        if line.startswith(_SUMMARY_FACTS):
            for part in line[len(_SUMMARY_FACTS):].split(" ; "):
                if "=" in part:
                    label, value = part.split("=", 1)
                    if label.strip() in label_to_key:
                        facts[label_to_key[label.strip()]] = value.strip()
        elif line.startswith("- "):
            notes.append(line[2:])
        elif line and not line.startswith(_SUMMARY_NOTES):
            notes.append(line)  # summary lạ (không do hàm này tạo): giữ như một ghi chú
    return facts, notes


def summary_facts(summary: str) -> dict[str, str]:
    """Lấy phần fact có cấu trúc từ summary do `summarize_messages` tạo."""

    return _parse_summary(summary)[0]


def summarize_messages(messages: list[dict[str, str]], max_items: int = 6) -> str:
    """Tóm tắt heuristic các message cũ.

    - Message có role `summary` là summary trước đó: fact và ghi chú của nó được kế thừa.
    - Message của user: chạy `extract_profile_updates` để giữ fact ổn định (fact mới đè fact cũ).
    - Mỗi message còn lại thành một ghi chú ngắn (≤14 từ); chỉ giữ `max_items` ghi chú gần nhất,
      nên summary có kích thước bị chặn dù thread dài bao nhiêu.
    """

    facts: dict[str, str] = {}
    notes: list[str] = []
    for message in messages:
        role = message.get("role", "")
        content = message.get("content", "")
        if role == "summary":
            prev_facts, prev_notes = _parse_summary(content)
            facts = merge_profile(facts, prev_facts)
            notes.extend(prev_notes)
            continue
        if role == "user":
            facts = merge_profile(facts, extract_profile_updates(content))
        if content.strip():
            notes.append(f"{role}: {_gist(content)}")
    lines = []
    if facts:
        lines.append(_SUMMARY_FACTS + " " + " ; ".join(f"{PROFILE_FIELDS[k]}={v}" for k, v in facts.items()))
    kept = notes[-max_items:] if max_items > 0 else []
    if kept:
        lines.append(_SUMMARY_NOTES)
        lines += [f"- {note}" for note in kept]
    return "\n".join(lines)


@dataclass
class CompactMemoryManager:
    """Compact memory cho thread dài: giữ nguyên `keep_messages` message gần nhất, phần cũ hơn
    được gộp vào summary khi tổng token (summary + messages) vượt `threshold_tokens`."""

    threshold_tokens: int
    keep_messages: int
    state: dict[str, dict[str, object]] = field(default_factory=dict)

    def _thread(self, thread_id: str) -> dict[str, object]:
        if thread_id not in self.state:
            self.state[thread_id] = {"messages": [], "summary": "", "compactions": 0}
        return self.state[thread_id]

    def context_tokens(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        if not thread:
            return 0
        return estimate_tokens(str(thread["summary"])) + sum(
            estimate_tokens(m["content"]) for m in thread["messages"]  # type: ignore[index]
        )

    def append(self, thread_id: str, role: str, content: str) -> None:
        thread = self._thread(thread_id)
        messages: list[dict[str, str]] = thread["messages"]  # type: ignore[assignment]
        messages.append({"role": role, "content": content})
        keep = max(0, int(self.keep_messages))
        if self.context_tokens(thread_id) <= self.threshold_tokens or len(messages) <= keep:
            return
        old, recent = messages[: len(messages) - keep], messages[len(messages) - keep:]
        source = ([{"role": "summary", "content": str(thread["summary"])}] if thread["summary"] else []) + old
        thread["summary"] = summarize_messages(source)
        thread["messages"] = recent
        thread["compactions"] = int(thread["compactions"]) + 1

    def context(self, thread_id: str) -> dict[str, object]:
        thread = self.state.get(thread_id)
        if not thread:
            return {"messages": [], "summary": "", "compactions": 0}
        return {
            "messages": [dict(m) for m in thread["messages"]],  # type: ignore[union-attr]
            "summary": str(thread["summary"]),
            "compactions": int(thread["compactions"]),
        }

    def compaction_count(self, thread_id: str) -> int:
        thread = self.state.get(thread_id)
        return int(thread["compactions"]) if thread else 0
