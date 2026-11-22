"""Đọc và kiểm tra kho `concept_questions.json` và `project_probing_patterns.json`.

Thuộc vùng Agent 1 (được import `src.schemas.sealed`). Báo cáo chỉ nêu id và thông điệp,
tuyệt đối không in nội dung key/trap/truth.
"""

import json
import logging
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from src.core.errors import BankValidationError
from src.knowledge.notes_markdown import NotePage, load_source_pages, question_headings
from src.knowledge.sources import NoteSource, get_source_by_pdf
from src.schemas.public import ProbingPattern, ProbingPatternBank
from src.schemas.sealed import ConceptQuestion, ConceptQuestionBank

logger = logging.getLogger(__name__)

CONCEPT_FILE_NAME = "concept_questions.json"
PATTERNS_FILE_NAME = "project_probing_patterns.json"

_KEY_TRAP_OVERLAP_RATIO = 0.85
_LEAK_RATIO = 0.75
_LEAK_MIN_CONTAINED_CHARS = 12
_LEAK_LONGEST_MATCH_CHARS = 30
_COPYRIGHT_MIN_CHARS = 80
_PROBING_CATEGORIES = ("data_leakage", "model_baseline", "loss_metric", "failure_practicality")
# Từ cấm (đã ở dạng chuẩn hóa: chữ thường, '_' và '-' thành dấu cách) trong pattern công khai
_BANNED_TERMS = (
    "đáp án",
    "bẫy",
    "must have key",
    "red flag",
    "trap",
    "rubric",
    "key point",
    "correct answer",
    "core technical truth",
    "truth",
)
_BANNED_RE = re.compile("|".join(rf"(?<!\w){re.escape(term)}s?(?!\w)" for term in _BANNED_TERMS))
_SEPARATOR_RE = re.compile(r"[_\-\s]+")


class BankIssue(BaseModel):
    """Một phát hiện khi kiểm tra kho."""

    level: Literal["error", "warning"]
    file: str
    item_id: str | None = None
    message: str


class BankReport(BaseModel):
    """Kết quả kiểm tra cả hai file kho."""

    issues: list[BankIssue] = Field(default_factory=list)
    counts_by_topic: dict[str, int] = Field(default_factory=dict)
    counts_by_tier: dict[str, int] = Field(default_factory=dict)
    counts_by_status: dict[str, int] = Field(default_factory=dict)
    pattern_counts_by_category: dict[str, int] = Field(default_factory=dict)

    @property
    def has_errors(self) -> bool:
        """Có ít nhất một issue mức error."""
        return any(issue.level == "error" for issue in self.issues)


# --------------------------------------------------------------------------------------
# Tiện ích
# --------------------------------------------------------------------------------------


def _normalize(text: str) -> str:
    """NFC, casefold, bỏ dấu câu và gộp khoảng trắng để so sánh."""
    folded = unicodedata.normalize("NFC", text).casefold()
    return re.sub(r"\W+", " ", folded).strip()


def _normalize_for_banned(text: str) -> str:
    """NFC, chữ thường, gộp '_', '-' và khoảng trắng thành một dấu cách trước khi so từ cấm."""
    folded = unicodedata.normalize("NFC", text).casefold()
    return _SEPARATOR_RE.sub(" ", folded)


def _issue(
    level: Literal["error", "warning"], file: str, item_id: str | None, message: str
) -> BankIssue:
    return BankIssue(level=level, file=file, item_id=item_id, message=message)


def _read_json_object(path: Path) -> dict[str, Any]:
    """Đọc file JSON gốc là object; lỗi đọc/parse thành BankValidationError (không kèm nội dung)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise BankValidationError(f"File '{path.name}' không tồn tại.") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise BankValidationError(f"Không đọc được file '{path.name}'.") from exc
    except json.JSONDecodeError as exc:
        raise BankValidationError(
            f"File '{path.name}' không phải JSON hợp lệ (dòng {exc.lineno}, cột {exc.colno})."
        ) from exc
    if not isinstance(raw, dict):
        raise BankValidationError(f"File '{path.name}' phải có object ở gốc.")
    return raw


def _record_id(record: object) -> str | None:
    if isinstance(record, dict) and isinstance(record.get("id"), str):
        return record["id"]
    return None


def _format_errors(exc: ValidationError) -> list[str]:
    """Chuyển lỗi Pydantic thành 'trường: thông điệp', không kèm giá trị đầu vào."""
    messages: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        messages.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
    return messages


def _describe_error(error: Any, list_key: str, records: object) -> str:
    """Mô tả một lỗi Pydantic ở mức file theo id bản ghi."""
    loc = error["loc"]
    item = "-"
    if len(loc) >= 2 and loc[0] == list_key and isinstance(loc[1], int):
        if isinstance(records, list) and loc[1] < len(records):
            item = _record_id(records[loc[1]]) or f"#{loc[1]}"
        rest = ".".join(str(part) for part in loc[2:])
    else:
        rest = ".".join(str(part) for part in loc)
    return f"[{item}] {rest}: {error['msg']}"


def _load_bank[ModelT: BaseModel](path: Path, model: type[ModelT], list_key: str) -> ModelT:
    raw = _read_json_object(path)
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        records = raw.get(list_key)
        details = [
            _describe_error(error, list_key, records)
            for error in exc.errors(include_input=False, include_url=False)
        ]
        raise BankValidationError(
            f"File '{path.name}' không hợp lệ: " + "; ".join(details[:20])
        ) from exc


def load_concept_bank(path: Path) -> ConceptQuestionBank:
    """Nạp `concept_questions.json`; lỗi parse hoặc schema thì báo BankValidationError."""
    return _load_bank(path, ConceptQuestionBank, "questions")


def load_probing_bank(path: Path) -> ProbingPatternBank:
    """Nạp `project_probing_patterns.json`; lỗi parse hoặc schema thì báo BankValidationError."""
    return _load_bank(path, ProbingPatternBank, "patterns")


def _validate_records[ModelT: BaseModel](
    raw_records: object, model: type[ModelT], file_name: str
) -> tuple[list[ModelT], list[BankIssue]]:
    """Validate từng bản ghi riêng để gom lỗi theo id, không dừng ở lỗi đầu tiên."""
    valid: list[ModelT] = []
    issues: list[BankIssue] = []
    if not isinstance(raw_records, list):
        issues.append(
            _issue("error", file_name, None, "Trường danh sách bản ghi thiếu hoặc không hợp lệ.")
        )
        return valid, issues
    for index, record in enumerate(raw_records):
        item_id = _record_id(record) or f"#{index}"
        try:
            valid.append(model.model_validate(record))
        except ValidationError as exc:
            issues.extend(_issue("error", file_name, item_id, msg) for msg in _format_errors(exc))
    return valid, issues


# --------------------------------------------------------------------------------------
# concept_questions.json
# --------------------------------------------------------------------------------------


def _check_source_ref(question: ConceptQuestion) -> list[BankIssue]:
    ref = question.source
    if ref is None:
        return []
    source = get_source_by_pdf(ref.file)
    if source is None:
        return [
            _issue("error", CONCEPT_FILE_NAME, question.id, "source.file không có trong registry.")
        ]
    issues: list[BankIssue] = []
    if ref.page > source.page_count:
        issues.append(
            _issue(
                "error",
                CONCEPT_FILE_NAME,
                question.id,
                f"source.page {ref.page} vượt quá số trang của nguồn ({source.page_count}).",
            )
        )
    label = ref.question_label
    if label is not None and (label != "Q?") != source.numbered:
        issues.append(
            _issue(
                "error",
                CONCEPT_FILE_NAME,
                question.id,
                f"question_label không khớp kiểu đánh số của nguồn (numbered={source.numbered}).",
            )
        )
    return issues


def _check_trap_key_overlap(question: ConceptQuestion) -> list[BankIssue]:
    keys = [_normalize(item.key) for item in question.must_have_keys]
    for flag in question.red_flags:
        trap = _normalize(flag.trap)
        if any(
            SequenceMatcher(None, trap, key, autojunk=False).ratio() >= _KEY_TRAP_OVERLAP_RATIO
            for key in keys
        ):
            return [
                _issue(
                    "warning",
                    CONCEPT_FILE_NAME,
                    question.id,
                    "Có trap trùng hoặc gần trùng một key của chính câu hỏi (mâu thuẫn).",
                )
            ]
    return []


def _check_duplicates(questions: list[ConceptQuestion]) -> list[BankIssue]:
    issues: list[BankIssue] = []
    seen_ids: set[str] = set()
    seen_questions: dict[str, str] = {}
    for question in questions:
        if question.id in seen_ids:
            issues.append(_issue("error", CONCEPT_FILE_NAME, question.id, "Id bị trùng."))
        seen_ids.add(question.id)
        normalized = _normalize(question.question)
        if normalized in seen_questions:
            issues.append(
                _issue(
                    "error",
                    CONCEPT_FILE_NAME,
                    question.id,
                    f"Câu hỏi trùng (sau chuẩn hóa) với câu '{seen_questions[normalized]}'.",
                )
            )
        else:
            seen_questions[normalized] = question.id
    return issues


def _page_text(page: NotePage) -> str:
    return _normalize(" ".join(page.lines[1:] if page.header else page.lines))


def _verbatim_fields(question: ConceptQuestion, page_text: str) -> list[str]:
    """Tên các trường (không kèm nội dung) chép nguyên văn >= ngưỡng từ trang nguồn."""
    candidates: list[tuple[str, str]] = [("question", question.question)]
    candidates += [(f"key[{i}]", item.key) for i, item in enumerate(question.must_have_keys)]
    candidates += [(f"trap[{i}]", flag.trap) for i, flag in enumerate(question.red_flags)]
    if question.core_technical_truth:
        candidates.append(("core_technical_truth", question.core_technical_truth))
    matcher = SequenceMatcher(None, "", page_text, autojunk=False)
    copied: list[str] = []
    for name, text in candidates:
        normalized = _normalize(text)
        if len(normalized) < _COPYRIGHT_MIN_CHARS:
            continue
        matcher.set_seq1(normalized)
        match = matcher.find_longest_match(0, len(normalized), 0, len(page_text))
        if match.size >= _COPYRIGHT_MIN_CHARS:
            copied.append(name)
    return copied


def _check_against_ocr(questions: list[ConceptQuestion], ocr_dir: Path) -> list[BankIssue]:
    """Kiểm tra trang nguồn tồn tại, có heading Q, và cảnh báo bản quyền (chép nguyên văn)."""
    issues: list[BankIssue] = []
    cache: dict[str, dict[int, NotePage]] = {}

    def pages_of(source: NoteSource) -> dict[int, NotePage]:
        if source.slug not in cache:
            cache[source.slug] = {p.page: p for p in load_source_pages(ocr_dir, source)}
        return cache[source.slug]

    for question in questions:
        ref = question.source
        source = get_source_by_pdf(ref.file) if ref else None
        if ref is None or source is None or ref.page > source.page_count:
            continue
        page = pages_of(source).get(ref.page)
        if page is None:
            issues.append(
                _issue(
                    "warning",
                    CONCEPT_FILE_NAME,
                    question.id,
                    f"Không có file markdown trang nguồn {source.slug}/page_{ref.page:02d}.md.",
                )
            )
            continue
        if ref.question_label is not None and not question_headings(page):
            issues.append(
                _issue(
                    "warning",
                    CONCEPT_FILE_NAME,
                    question.id,
                    "Trang nguồn không có heading câu hỏi dù question_label không rỗng.",
                )
            )
        copied = _verbatim_fields(question, _page_text(page))
        if copied:
            issues.append(
                _issue(
                    "warning",
                    CONCEPT_FILE_NAME,
                    question.id,
                    f"Trùng nguyên văn >= {_COPYRIGHT_MIN_CHARS} ký tự với trang nguồn "
                    f"(bản quyền) ở: {', '.join(copied)}.",
                )
            )
    return issues


def validate_concept_bank(bank: ConceptQuestionBank, *, ocr_dir: Path | None) -> list[BankIssue]:
    """Kiểm tra mức bank cho `concept_questions.json` (không kiểm schema từng bản ghi)."""
    questions = bank.questions
    issues = _check_duplicates(questions)
    for question in questions:
        issues.extend(_check_source_ref(question))
        issues.extend(_check_trap_key_overlap(question))
    if ocr_dir is not None and ocr_dir.is_dir():
        issues.extend(_check_against_ocr(questions, ocr_dir))
    else:
        issues.append(
            _issue(
                "warning",
                CONCEPT_FILE_NAME,
                None,
                "Không có thư mục ocr_markdown: bỏ qua kiểm tra trang nguồn và bản quyền.",
            )
        )
    return issues


# --------------------------------------------------------------------------------------
# project_probing_patterns.json
# --------------------------------------------------------------------------------------


def _rubric_strings(concepts: ConceptQuestionBank | None) -> list[tuple[str, str]]:
    """Các chuỗi rubric đã chuẩn hóa (kèm id câu hỏi) để kiểm tra rò rỉ vào pattern."""
    if concepts is None:
        return []
    strings: list[tuple[str, str]] = []
    for question in concepts.questions:
        raw = [item.key for item in question.must_have_keys]
        raw += [flag.trap for flag in question.red_flags]
        if question.core_technical_truth:
            raw.append(question.core_technical_truth)
        strings.extend((question.id, _normalize(text)) for text in raw)
    return [(qid, text) for qid, text in strings if text]


def _leaks(text: str, rubric: str) -> bool:
    """`text` và `rubric` đã chuẩn hóa. Rò rỉ khi chứa, trùng đoạn dài hoặc gần giống rubric."""
    if len(rubric) >= _LEAK_MIN_CONTAINED_CHARS:
        if rubric in text:
            return True
    elif len(rubric.split()) >= 2 and re.search(rf"(?<!\w){re.escape(rubric)}(?!\w)", text):
        return True  # rubric ngắn nhưng >= 2 từ, khớp theo biên từ (rubric 1 từ không bắt)
    matcher = SequenceMatcher(None, text, rubric, autojunk=False)
    if matcher.find_longest_match(0, len(text), 0, len(rubric)).size >= _LEAK_LONGEST_MATCH_CHARS:
        return True
    return (
        matcher.real_quick_ratio() >= _LEAK_RATIO
        and matcher.quick_ratio() >= _LEAK_RATIO
        and matcher.ratio() >= _LEAK_RATIO
    )


def _check_pattern(pattern: ProbingPattern, rubric: list[tuple[str, str]]) -> list[BankIssue]:
    issues: list[BankIssue] = []
    texts = [pattern.intent, *(template.text for template in pattern.templates)]
    if any(_BANNED_RE.search(_normalize_for_banned(text)) for text in texts):
        issues.append(
            _issue("error", PATTERNS_FILE_NAME, pattern.id, "Pattern chứa từ cấm thuộc rubric.")
        )
    normalized = [_normalize(text) for text in texts]
    for qid, rubric_text in rubric:
        if any(_leaks(text, rubric_text) for text in normalized):
            issues.append(
                _issue(
                    "error",
                    PATTERNS_FILE_NAME,
                    pattern.id,
                    f"Pattern trùng hoặc gần trùng key/trap của rubric (câu '{qid}').",
                )
            )
            break
    return issues


def validate_probing_bank(
    patterns: ProbingPatternBank, concepts: ConceptQuestionBank | None
) -> list[BankIssue]:
    """Kiểm tra rò rỉ rubric và độ phủ category của `project_probing_patterns.json`."""
    issues: list[BankIssue] = []
    rubric = _rubric_strings(concepts)
    seen: set[str] = set()
    for pattern in patterns.patterns:
        if pattern.id in seen:
            issues.append(_issue("error", PATTERNS_FILE_NAME, pattern.id, "Id bị trùng."))
        seen.add(pattern.id)
        issues.extend(_check_pattern(pattern, rubric))
    present = {pattern.category for pattern in patterns.patterns}
    issues.extend(
        _issue("warning", PATTERNS_FILE_NAME, None, f"Category '{category}' chưa có pattern nào.")
        for category in _PROBING_CATEGORIES
        if category not in present
    )
    return issues


# --------------------------------------------------------------------------------------
# Điểm vào chung
# --------------------------------------------------------------------------------------


def _load_records[ModelT: BaseModel](
    path: Path, model: type[ModelT], list_key: str
) -> tuple[list[ModelT], list[BankIssue], bool]:
    """Trả về (bản ghi hợp lệ, issue, đọc được file hay không)."""
    file_name = path.name
    try:
        raw = _read_json_object(path)
    except BankValidationError as exc:
        return [], [_issue("error", file_name, None, exc.message)], False
    issues: list[BankIssue] = []
    version = raw.get("schema_version")
    if type(version) is not int or version != 1:
        issues.append(_issue("error", file_name, None, "schema_version phải là số nguyên 1."))
    extra = set(raw) - {"schema_version", list_key}
    if extra:
        issues.append(
            _issue("error", file_name, None, f"Trường lạ ở gốc file: {', '.join(sorted(extra))}.")
        )
    records, record_issues = _validate_records(raw.get(list_key), model, file_name)
    return records, issues + record_issues, True


def validate_bank_files(
    concept_path: Path, patterns_path: Path, *, ocr_dir: Path | None
) -> BankReport:
    """Kiểm tra cả hai file kho và trả báo cáo (issue theo id, bảng đếm).

    File không đọc/parse được thì chỉ báo lỗi đọc file, bỏ qua kiểm tra mức bank của file đó.
    """
    questions, issues, concept_ok = _load_records(concept_path, ConceptQuestion, "questions")
    probing, pattern_issues, patterns_ok = _load_records(patterns_path, ProbingPattern, "patterns")
    issues.extend(pattern_issues)

    concept_bank = ConceptQuestionBank.model_construct(schema_version=1, questions=questions)
    pattern_bank = ProbingPatternBank.model_construct(schema_version=1, patterns=probing)
    if concept_ok:
        issues.extend(validate_concept_bank(concept_bank, ocr_dir=ocr_dir))
    if patterns_ok:
        issues.extend(validate_probing_bank(pattern_bank, concept_bank if questions else None))

    report = BankReport(
        issues=issues,
        counts_by_topic=dict(Counter(q.topic for q in questions)),
        counts_by_tier=dict(Counter(q.difficulty_tier for q in questions)),
        counts_by_status=dict(Counter(q.review_status for q in questions)),
        pattern_counts_by_category=dict(Counter(p.category for p in probing)),
    )
    logger.info(
        "Đã kiểm tra kho: %d câu, %d pattern, %d issue", len(questions), len(probing), len(issues)
    )
    return report
