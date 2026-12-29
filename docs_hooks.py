"""MkDocs hooks of this site (listed under ``hooks`` in ``mkdocs.yml``)."""

import logging
import posixpath
import re
from pathlib import Path, PurePath
from typing import Any

#: Pages whose text is included from a file outside ``docs/``, with that file.
_INCLUDED_PAGES = {"contributing.md": ".github/CONTRIBUTING.md"}


#: Target of an inline Markdown link that is a relative path: no scheme, no anchor of the same page, no absolute path.
_RELATIVE_LINK = re.compile(r"(?<=\]\()(?![a-z]+:|[#/])([^)#\s]+)")

# a child of the `mkdocs` logger, so that a warning fails the strict build
_log = logging.getLogger("mkdocs.docs_hooks")


def on_page_markdown(markdown: str, page: Any, config: Any, **_: Any) -> str:
    """Fill an included page with its source file, whose relative links lead to the files on GitHub.

    The source lies outside ``docs/``, so MkDocs cannot resolve links that are relative to it. A link to a missing file
    is reported as a warning.

    Examples:
        >>> import tempfile
        >>> from types import SimpleNamespace as Item
        >>> root = Path(tempfile.mkdtemp())
        >>> (root / ".github").mkdir()
        >>> _ = (root / "AGENTS.md").write_text("", encoding="utf-8")
        >>> text = "[a](../AGENTS.md#rules) [b](#setup) [c](https://x.org)"
        >>> _ = (root / ".github" / "CONTRIBUTING.md").write_text(text, encoding="utf-8")
        >>> config = Item(config_file_path=str(root / "mkdocs.yml"), repo_url="https://github.com/o/r")
        >>> on_page_markdown("", Item(file=Item(src_uri="contributing.md")), config)
        '[a](https://github.com/o/r/blob/main/AGENTS.md#rules) [b](#setup) [c](https://x.org)'
        >>> on_page_markdown("own text", Item(file=Item(src_uri="usage.md")), config)
        'own text'
    """
    source = _INCLUDED_PAGES.get(page.file.src_uri)
    if not source:
        return markdown
    root = Path(config.config_file_path).parent

    def _github_link(match: re.Match[str]) -> str:
        """Return the GitHub address of the linked file."""
        path = posixpath.normpath(posixpath.join(posixpath.dirname(source), match[1]))
        if not (root / path).exists():
            _log.warning("%s links to a missing file: %s", source, match[1])
        return f"{config.repo_url.rstrip('/')}/blob/main/{path}"

    return _RELATIVE_LINK.sub(_github_link, (root / source).read_text(encoding="utf-8"))


def on_pre_page(page: Any, config: Any, **_: Any) -> Any:
    """Point the edit button of an included page at the file that holds its text.

    Examples:
        >>> from types import SimpleNamespace as Item
        >>> file, config = Item(src_uri="contributing.md"), Item(docs_dir="/repo/docs")
        >>> page = Item(file=file, edit_url="https://github.com/o/r/edit/dev/docs/contributing.md")
        >>> on_pre_page(page, config).edit_url
        'https://github.com/o/r/edit/dev/.github/CONTRIBUTING.md'
        >>> on_pre_page(Item(file=file, edit_url=None), config).edit_url is None  # edit links turned off
        True
    """
    source = _INCLUDED_PAGES.get(page.file.src_uri)
    stub = f"{PurePath(config.docs_dir).name}/{page.file.src_uri}"  # how MkDocs' own link ends
    if source and page.edit_url and page.edit_url.endswith(stub):
        page.edit_url = page.edit_url.removesuffix(stub) + source
    return page
