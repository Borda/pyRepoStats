"""Rewriting of the star counts quoted in other files, through the public entry point."""

from pathlib import Path

import pytest
from conftest import PACKAGE, Harness

PHRASE = "{rounded} GitHub stars"


def quote(harness: Harness, name: str, text: str) -> Path:
    """Write a workspace file that quotes a star count."""
    path = harness.workspace / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.mark.parametrize(
    ("stars", "template", "before", "after"),
    [
        pytest.param(39_000, PHRASE, "38,000+ GitHub stars", "39,000+ GitHub stars", id="exact-thousand"),
        pytest.param(39_749, PHRASE, "38,000+ GitHub stars", "39,000+ GitHub stars", id="below-nearly-threshold"),
        pytest.param(39_750, PHRASE, "38,000+ GitHub stars", "nearly 40,000 GitHub stars", id="at-nearly-threshold"),
        pytest.param(40_000, PHRASE, "nearly 40,000 GitHub stars", "40,000+ GitHub stars", id="leaves-nearly"),
        pytest.param(15, PHRASE, "1,000+ GitHub stars", "15+ GitHub stars", id="below-thousand"),
        pytest.param(
            51_000,
            "{rounded} [GitHub stars]",
            "has nearly 50,000 [GitHub stars](https://example.com) now",
            "has 51,000+ [GitHub stars](https://example.com) now",
            id="linked-label",
        ),
        pytest.param(
            39_750, "github_stars: {count}", "  github_stars: 38000\n", "  github_stars: 39750\n", id="bare-count"
        ),
        pytest.param(39_750, "{count} stars", "38,000 stars", "39,750 stars", id="count-keeps-separators"),
        pytest.param(10_383, "{short} stars", "v1.2: 6.4k stars, 2.0", "v1.2: 10.4k stars, 2.0", id="short"),
        pytest.param(52_000, "{short} stars", "950 stars", "52k stars", id="short-whole-thousands"),
        pytest.param(2_000, PHRASE, "1,000+ GitHub stars\r\nrest\r\n", "2,000+ GitHub stars\r\nrest\r\n", id="crlf"),
    ],
)
def test_quoted_count_follows_recorded_stars(
    harness: Harness, stars: int, template: str, before: str, after: str
) -> None:
    harness.script_ok(stars=stars)
    target = quote(harness, "docs/page.md", before)
    assert harness.run("--stars-files=docs/page.md", f"--stars-text={template}") == 0
    assert target.read_bytes() == after.encode()


def test_every_listed_file_takes_any_template_and_rerun_is_quiet(harness: Harness) -> None:
    harness.script_ok(stars=39_750)
    page = quote(harness, "docs/index.md", "Now 38,000+ GitHub stars.\n")
    config = quote(harness, "mkdocs.yml", "extra:\n  github_stars: 38000\n")
    argv = (
        f"--package={PACKAGE}",
        "--stars-files=docs/index.md\n\n  mkdocs.yml\n",
        f"--stars-text={PHRASE}\ngithub_stars: {{count}}\n",
    )
    assert harness.run(*argv) == 0
    assert page.read_text(encoding="utf-8") == "Now nearly 40,000 GitHub stars.\n"
    assert config.read_text(encoding="utf-8") == "extra:\n  github_stars: 39750\n"
    assert "- note: star counts updated in: `docs/index.md`, `mkdocs.yml`\n" in harness.summary()
    (harness.workspace / "_summary.md").unlink()
    assert harness.run(*argv) == 0
    assert "star counts updated" not in harness.summary()


def test_render_only_quotes_stored_stars_without_requests(harness: Harness) -> None:
    harness.script_ok(stars=39_750)
    assert harness.run() == 0
    harness.outputs()
    harness.server.requests.clear()
    page = quote(harness, "README.md", "38,000+ GitHub stars")
    assert harness.run("--render-only", "--stars-files=README.md", f"--stars-text={PHRASE}") == 0
    assert page.read_text(encoding="utf-8") == "nearly 40,000 GitHub stars"
    assert harness.outputs()["changed"] == "false"  # it reports the SVG only, not the rewritten file
    assert harness.server.requests == []


@pytest.mark.parametrize(
    ("files", "text", "message"),
    [
        pytest.param("ok.md\nbare.md", PHRASE, "bare.md matches no line of stars-text", id="file-without-match"),
        pytest.param("ok.md\nmissing.md", PHRASE, "missing.md cannot be read", id="missing-file"),
        pytest.param("../ok.md", PHRASE, "no .. segment", id="outside-workspace"),
        pytest.param("ok.md", "", "stars-files and stars-text", id="files-without-text"),
        pytest.param("", PHRASE, "stars-files and stars-text", id="text-without-files"),
        pytest.param("ok.md", "GitHub stars", "exactly one of", id="no-placeholder"),
        pytest.param("ok.md", "{count} of {count} stars", "exactly one of", id="two-placeholders"),
        pytest.param("ok.md", "{count}+", "needs words", id="no-words"),
    ],
)
def test_refused_rewrite_writes_nothing(
    harness: Harness, capsys: pytest.CaptureFixture[str], files: str, text: str, message: str
) -> None:
    harness.script_ok(stars=39_750)
    page = quote(harness, "ok.md", "38,000+ GitHub stars")
    quote(harness, "bare.md", "no count here")
    assert harness.run(f"--stars-files={files}", f"--stars-text={text}") == 1
    assert message in capsys.readouterr().err
    assert page.read_text(encoding="utf-8") == "38,000+ GitHub stars"
    assert not harness.svg.exists()
