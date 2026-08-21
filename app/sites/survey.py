"""Report what a real course page contains.

The Goorm adapter is deliberately shape-based because its logged-in DOM has
not been inspected. This is how to inspect it: run it against a real course
page and read what the link structure actually looks like, then narrow the
adapter to match.

Reports only. It opens no lesson, plays nothing, and downloads nothing.
"""

from __future__ import annotations

from collections import defaultdict

from app.sites.base import canonical_lesson_url, path_shape
from app.sites.dom import Anchor

TOP_GROUPS = 6
SAMPLES_PER_GROUP = 3


def survey_report(url: str, document_title: str, anchors: tuple[Anchor, ...]) -> str:
    """A human-readable description of the page's link structure."""
    lines = [
        "Page survey",
        f"  document.title : {document_title or '(없음)'}",
        f"  anchors found  : {len(anchors)}",
    ]

    groups: dict[str, list[Anchor]] = defaultdict(list)
    locked = 0
    for anchor in anchors:
        resolved = canonical_lesson_url(url, anchor.href)
        if resolved is None:
            continue
        groups[path_shape(resolved)].append(anchor)
        locked += 1 if anchor.looks_locked else 0

    if not groups:
        lines.append("  링크 후보 없음 — 로그인 상태이고 목록이 렌더링됐는지 확인하세요.")
        return "\n".join(lines)

    lines.append(f"  usable links   : {sum(len(g) for g in groups.values())} (locked {locked})")
    lines.append("")
    lines.append("URL 모양별 그룹 (많은 순):")

    ranked = sorted(groups.items(), key=lambda item: len(item[1]), reverse=True)
    for shape, members in ranked[:TOP_GROUPS]:
        lines.append(f"  {len(members):>3}개  {shape}")
        for anchor in members[:SAMPLES_PER_GROUP]:
            text = " ".join(anchor.text.split())[:60] or "(텍스트 없음)"
            mark = "  [locked]" if anchor.looks_locked else ""
            lines.append(f"         · {text}{mark}")

    lines.extend([
        "",
        "가장 큰 그룹이 강의 목록이 아니면 알려주세요 — 그 정보로 goorm.py를 좁힙니다.",
    ])
    return "\n".join(lines)
