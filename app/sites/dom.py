"""Collecting link candidates from a page.

Two sources, one shape. A live page is read through JavaScript so that
JS-rendered lesson lists are visible; an HTML fixture is read with the
standard library. Both produce Anchor records, so every adapter and every
test works on the same input.

Only links already present in the DOM the logged-in user can see are
collected. No URL is guessed, incremented, or constructed.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser

# Class name fragments that mark an item the user cannot open.
LOCKED_MARKERS = ("lock", "disabled", "unavailable", "restricted", "is-locked")


@dataclass(frozen=True)
class Anchor:
    """One link candidate, as found in the page."""

    href: str
    text: str
    classes: str = ""
    aria_disabled: str = ""
    has_href: bool = True

    @property
    def looks_locked(self) -> bool:
        """Whether the page presents this item as not openable.

        A lesson the user has no access to is reported as inaccessible, never
        opened anyway.
        """
        if self.aria_disabled.lower() == "true" or not self.has_href:
            return True
        haystack = self.classes.lower()
        return any(marker in haystack for marker in LOCKED_MARKERS)


# Runs in the page. Reads the rendered DOM and returns plain records; it
# clicks nothing, opens nothing, and plays nothing.
ANCHOR_COLLECTOR_SCRIPT = """
() => {
  const seen = [];
  document.querySelectorAll('a, [role="link"], li[data-lesson-id], [data-testid*="lesson"]')
    .forEach((node) => {
      const href = node.getAttribute('href') || '';
      seen.push({
        href,
        text: (node.innerText || node.textContent || '').trim().replace(/\\s+/g, ' '),
        classes: node.className && node.className.toString ? node.className.toString() : '',
        aria_disabled: node.getAttribute('aria-disabled') || '',
        has_href: Boolean(href),
      });
    });
  return { title: document.title, anchors: seen };
}
"""


def anchors_from_records(records: list[dict]) -> tuple[Anchor, ...]:
    """Convert the collector script's output into Anchor records."""
    anchors = []
    for record in records or []:
        if not isinstance(record, dict):
            continue
        anchors.append(
            Anchor(
                href=str(record.get("href") or ""),
                text=str(record.get("text") or "").strip(),
                classes=str(record.get("classes") or ""),
                aria_disabled=str(record.get("aria_disabled") or ""),
                has_href=bool(record.get("has_href", bool(record.get("href")))),
            )
        )
    return tuple(anchors)


class _AnchorParser(HTMLParser):
    """Pulls anchors and the <title> out of static HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[Anchor] = []
        self.title = ""
        self._open: dict | None = None
        self._depth = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "title":
            self._in_title = True
            return
        if tag != "a":
            if self._open is not None:
                self._depth += 1
            return
        if self._open is not None:
            # Nested anchor: close the outer one rather than lose it.
            self._finish()
        self._open = {
            "href": attributes.get("href") or "",
            "classes": attributes.get("class") or "",
            "aria_disabled": attributes.get("aria-disabled") or "",
            "has_href": "href" in attributes,
            "text": [],
        }
        self._depth = 0

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
            return
        if self._open is None:
            return
        if tag != "a":
            self._depth = max(self._depth - 1, 0)
            return
        self._finish()

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._open is not None:
            self._open["text"].append(data)

    def _finish(self) -> None:
        pending = self._open
        self._open = None
        if pending is None:
            return
        text = " ".join("".join(pending["text"]).split())
        self.anchors.append(
            Anchor(
                href=pending["href"],
                text=text,
                classes=pending["classes"],
                aria_disabled=pending["aria_disabled"],
                has_href=pending["has_href"],
            )
        )

    def close(self):  # noqa: D102
        super().close()
        self._finish()


def parse_html(markup: str) -> tuple[str, tuple[Anchor, ...]]:
    """Return (document title, anchors) from static HTML."""
    parser = _AnchorParser()
    parser.feed(markup or "")
    parser.close()
    return " ".join(parser.title.split()), tuple(parser.anchors)


def anchors_from_html(markup: str) -> tuple[Anchor, ...]:
    return parse_html(markup)[1]
