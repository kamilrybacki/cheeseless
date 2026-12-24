"""Pages that live elsewhere in the repository, and links that leave the site."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from mkdocs.structure.files import File, Files

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
SOURCE = "https://github.com/kamilrybacki/cheeseless/blob/main/"
# On GitHub two code blocks stand here. The site can show the same file with the eyes of two agents.
VIEWS = re.compile(r"<!-- the site shows views.html here -->.*?<!-- until here -->", re.DOTALL)


def _front(text: str) -> str:
    """The README. Its logo, name and claim are in ``hero.html``, so it begins after them."""
    _, _, rest = text.partition("cannot see, edit or game.**\n")
    if not rest:
        raise ValueError("README.md does not begin the way docs/_site/hooks.py expects")
    rest = re.sub(r"\]\(docs/", "](", rest).replace("](AGENTS.md)", f"]({SOURCE}AGENTS.md)")
    hero = (HERE / "hero.html").read_text(encoding="utf-8")
    return f"---\ntitle: cheeseless\nhide: [toc]\n---\n\n{hero}\n{rest}"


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
