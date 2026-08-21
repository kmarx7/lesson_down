"""Parse a lesson selection typed at the prompt.

Accepts `2-4`, `2,3,4`, `1,3-5`, and `all`. Out-of-range and inaccessible
entries are reported rather than silently dropped, because a listing whose
numbers do not mean what the user typed is worse than an error.
"""

from __future__ import annotations

from dataclasses import dataclass

ALL_KEYWORDS = ("all", "a", "전체", "*")


@dataclass(frozen=True)
class Selection:
    indexes: tuple[int, ...] = ()
    problems: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return bool(self.indexes) and not self.problems


def parse_selection(raw: str, count: int) -> Selection:
    """Turn typed input into 1-based lesson numbers, in ascending order."""
    text = (raw or "").strip().lower()
    if not text:
        return Selection(problems=("선택이 비어 있습니다.",))
    if text in ALL_KEYWORDS:
        return Selection(indexes=tuple(range(1, count + 1)))

    chosen: set[int] = set()
    problems: list[str] = []

    for piece in (part.strip() for part in text.split(",")):
        if not piece:
            continue
        if "-" in piece:
            problem = _add_range(piece, count, chosen)
        else:
            problem = _add_single(piece, count, chosen)
        if problem:
            problems.append(problem)

    if not chosen and not problems:
        problems.append("선택이 비어 있습니다.")
    return Selection(tuple(sorted(chosen)), tuple(problems))


def _add_single(piece: str, count: int, chosen: set[int]) -> str | None:
    if not piece.isdigit():
        return f"'{piece}'는 번호가 아닙니다."
    number = int(piece)
    if not 1 <= number <= count:
        return f"{number}번은 목록에 없습니다 (1~{count})."
    chosen.add(number)
    return None


def _add_range(piece: str, count: int, chosen: set[int]) -> str | None:
    first, _, last = piece.partition("-")
    first, last = first.strip(), last.strip()
    if not (first.isdigit() and last.isdigit()):
        return f"'{piece}'는 범위가 아닙니다."

    start, end = int(first), int(last)
    if start > end:
        return f"'{piece}'의 시작이 끝보다 큽니다."
    if start < 1 or end > count:
        return f"'{piece}'가 목록 범위를 벗어납니다 (1~{count})."

    chosen.update(range(start, end + 1))
    return None
