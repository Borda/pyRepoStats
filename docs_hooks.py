"""MkDocs hooks of this site (listed under ``hooks`` in ``mkdocs.yml``)."""

from typing import Any

#: Pages whose text is included from a file outside ``docs/``, with that file.
_INCLUDED_PAGES = {"contributing.md": ".github/CONTRIBUTING.md"}


def on_pre_page(page: Any, config: Any, **_: Any) -> Any:
    """Point the edit button of an included page at the file that holds its text.

    Examples:
        >>> from types import SimpleNamespace as Item
        >>> page = Item(file=Item(src_uri="contributing.md"), edit_url="")
        >>> on_pre_page(page, Item(repo_url="https://github.com/o/r")).edit_url
        'https://github.com/o/r/edit/main/.github/CONTRIBUTING.md'
    """
    source = _INCLUDED_PAGES.get(page.file.src_uri)
    if source:
        page.edit_url = f"{config.repo_url.rstrip('/')}/edit/main/{source}"
    return page
