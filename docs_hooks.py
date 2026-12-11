"""MkDocs hooks of this site (listed under ``hooks`` in ``mkdocs.yml``)."""

from pathlib import PurePath
from typing import Any

#: Pages whose text is included from a file outside ``docs/``, with that file.
_INCLUDED_PAGES = {"contributing.md": ".github/CONTRIBUTING.md"}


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
