"""Pages from elsewhere in the repository, links that leave the site, and what a phone needs."""

from __future__ import annotations

import html
import re
from itertools import cycle
from pathlib import Path
from typing import Any

from mkdocs.structure.files import File, Files

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
SOURCE = "https://github.com/kamilrybacki/cheeseless/blob/main/"
# On GitHub two code blocks stand here. The site can show the same file with the eyes of two agents.
VIEWS = re.compile(r"<!-- the site shows views.html here -->.*?<!-- until here -->", re.DOTALL)
LINE = re.compile(r'<span id="(__span-[\d-]+)">(.*?\n)</span>')
WORDS = re.compile(r"<code>[^<]+</code>")
TABLE = re.compile(r"<table>.*?</table>", re.DOTALL)


def _front(text: str) -> str:
    """The README. Its logo, name and claim are in ``hero.html``, so it begins after them."""
    _, _, rest = text.partition("cannot see, edit or game.**\n")
    if not rest:
        raise ValueError("README.md does not begin the way docs/_site/hooks.py expects")
    rest = re.sub(r"\]\(docs/", "](", rest).replace("](AGENTS.md)", f"]({SOURCE}AGENTS.md)")
    hero = (HERE / "hero.html").read_text(encoding="utf-8")
    return f"---\ntitle: cheeseless\nhide: [toc]\n---\n\n{hero}\n{rest}"


def _plain(shown: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", shown))


def _breaks(shown: str) -> str:
    """Code that may go on in the next line behind a slash, but not in the middle of an option."""

    def put(found: re.Match[str]) -> str:
        tag, option = found.groups()
        return tag or (f'<span class="cl-option">{option}</span>' if option else "/<wbr>")

    return re.sub(r"(<[^>]+>)|(?<=[\w;.-])/(?=\w|&lt;)|(?<![\w-])(--?\w[\w-]*)", put, shown)


def _line(found: re.Match[str]) -> str:
    """A line of code that knows how far in it begins, so that the rest of a long one can hang."""
    name, shown = found.groups()
    text = _plain(shown)
    inner = len(text) - len(text.lstrip(" "))
    return f'<span id="{name}" class="cl-line" style="--in:{inner}">{_breaks(shown)}</span>'


def _table(found: re.Match[str]) -> str:
    """On a phone each row stands alone. If it has many cells, they have to say what they are."""
    table = found[0]
    heads = [html.escape(_plain(head)) for head in re.findall(r"<th[^>]*>(.*?)</th>", table)]
    if len(heads) < 3:
        return table
    labels = cycle(heads)
    return re.sub(r"<td", lambda _match: f'<td data-label="{next(labels)}"', table)


def on_files(files: Files, config: Any) -> Files:
    guide = (ROOT / "src" / "cheeseless" / "guide.md").read_text(encoding="utf-8")
    front = _front((ROOT / "README.md").read_text(encoding="utf-8"))
    files.append(File.generated(config, "index.md", content=front))
    files.append(File.generated(config, "guide.md", content=guide))
    return files


def on_page_markdown(markdown: str, page: Any, **_: Any) -> str:
    if page.file.src_uri != "how-it-works.md":
        return markdown
    views = (HERE / "views.html").read_text(encoding="utf-8")
    shown, count = VIEWS.subn(lambda _match: views, markdown)
    if count != 1:
        raise ValueError("docs/how-it-works.md has no place for docs/_site/views.html")
    return shown


def on_page_content(shown: str, **_: Any) -> str:
    shown = WORDS.sub(lambda found: _breaks(found[0]), LINE.sub(_line, shown))
    return TABLE.sub(_table, shown)
