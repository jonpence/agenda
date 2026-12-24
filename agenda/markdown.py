"""One parser for decision addresses and the optional reader's layout."""
from dataclasses import dataclass
import re
import unicodedata

from markdown_it import MarkdownIt
from markdown_it.rules_inline import image, link

from .query import CALLOUTS
from .references import fingerprint


_MARKER = re.compile(r"^\[!([A-Za-z]+)\](?:\s+|$)")


def _literal_link(state, silent):
    """Use the parser's balanced delimiters, keeping the exact spelling, even for images."""
    start = state.pos
    if not (link(state, True) or image(state, True)):
        return False
    if not silent:
        state.push("literal_link", "", 0).content = state.src[start:state.pos]
    return True


class _Parser(MarkdownIt):
    def normalizeLink(self, url):
        # Discard every URL. Even a file link must be one literal token, so
        # a card ID in its label cannot turn into a separate active link.
        return ""


# HTML tokens are useful for keeping markup intact. They only ever become plain text.
_PARSER = _Parser("commonmark").enable("table").disable(["image", "reference", "autolink", "entity", "text_join"])
_PARSER.inline.ruler.at("link", _literal_link)


def parse(text):
    if len(text) > 128 * 1024:
        return None
    tokens = _PARSER.parse(text)
    if sum(t.type in ("td_open", "th_open") for t in tokens) <= 2048:
        return tokens


@dataclass(frozen=True)
class Heading:
    key: str
    title: str
    span: tuple[int, int]
    parents: tuple[str, ...]


def callout(tokens, i):
    """Only a literal marker opening the first paragraph can style its quote."""
    token = tokens[i]
    if (i >= 2 and token.type == "inline" and tokens[i - 1].type == "paragraph_open"
            and tokens[i - 2].type == "blockquote_open" and token.children and token.children[0].type == "text"):
        match = _MARKER.match(token.content)
        if match and match[1].lower() in CALLOUTS:
            return match


def callouts(text):
    """Resolve the label on its own source line, even after an identical fenced example."""
    if "[!" not in text or not (tokens := parse(text)):
        return
    lines = [0, *(m.end() for m in re.finditer(r"\r\n?|\n", text)), len(text)]
    for i, token in enumerate(tokens):
        if match := callout(tokens, i):
            line = token.map[0]
            start = text.find(f"[!{match[1]}]", lines[line], lines[line + 1])
            if start >= 0:
                # Keep the first paragraph readable in a single result row.
                parts = (" " if child.type in ("softbreak", "hardbreak") else child.content
                         for child in token.children)
                caption = " ".join("".join(parts)[match.end(1) + 1:].split())
                yield match[1].lower(), start + match.start(1), caption[:160]


def headings(text, tokens):
    """Match exactly the numbered headings, including the parents of nested ones."""
    lines = [0, *(m.end() for m in re.finditer("\n", text)), len(text)]
    parents = []
    for i, opening in enumerate(tokens):
        if opening.type != "heading_open":
            continue
        level = int(opening.tag[1])
        title = tokens[i + 1].content
        while parents and parents[-1][0] >= level:
            parents.pop()
        parents.append((level, unicodedata.normalize("NFC", title)))
        if level > 1:
            first, last = opening.map
            a, b = lines[first], lines[last]
            start = text.find(title, a, b)
            span = (start, start + len(title)) if title and start >= 0 else (a, b)
            ancestors = tuple(name for depth, name in parents[:-1] if depth > 1)
            yield Heading(fingerprint(parents), title, span, ancestors)
