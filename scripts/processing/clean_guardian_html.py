import re
from html.parser import HTMLParser


CLEANER_VERSION = "guardian-html-text-v1"
BLOCK_TAGS = {
    "article",
    "blockquote",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "li",
    "ol",
    "p",
    "section",
    "ul",
}
IGNORED_TAGS = {"script", "style"}


class GuardianHTMLTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.ignored_tags: list[str] = []

    def _newline(self, count: int) -> None:
        if not self.parts:
            return
        current = "".join(self.parts)
        existing = len(current) - len(current.rstrip("\n"))
        current = current.rstrip(" \t\r")
        self.parts = [current]
        self.parts.append("\n" * max(0, count - existing))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.ignored_tags:
            if tag in IGNORED_TAGS:
                self.ignored_tags.append(tag)
            return
        if tag in IGNORED_TAGS:
            self.ignored_tags.append(tag)
        elif tag == "br":
            self._newline(1)
        elif tag in BLOCK_TAGS:
            self._newline(2 if tag in {"p", "li", "blockquote"} else 1)

    def handle_endtag(self, tag: str) -> None:
        if self.ignored_tags:
            if tag == self.ignored_tags[-1]:
                self.ignored_tags.pop()
            return
        if tag in BLOCK_TAGS:
            self._newline(2 if tag in {"p", "li", "blockquote"} else 1)

    def handle_data(self, data: str) -> None:
        if not self.ignored_tags:
            self.parts.append(re.sub(r"\s+", " ", data))


def clean_guardian_html(body_html: str) -> str:
    if not isinstance(body_html, str):
        raise TypeError("Article body must be a string.")

    parser = GuardianHTMLTextParser()
    parser.feed(body_html)
    parser.close()

    text = "".join(parser.parts).replace("\xa0", " ").replace("\u00ad", "")
    lines = [re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n")]
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not cleaned:
        raise ValueError("Article body contains no readable text.")
    return cleaned
