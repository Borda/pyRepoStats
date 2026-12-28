from unittest import mock

import pytest

from repo_stats.hosts import GitHub

_ENV_NAMES = ("GH_API_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("env", "explicit", "expected"),
    [
        pytest.param({"GITHUB_TOKEN": "from-github-token"}, "explicit", "explicit", id="argument-beats-env"),
        pytest.param({"GITHUB_TOKEN": "from-github-token"}, None, "from-github-token", id="env-beats-gh-cli"),
        pytest.param(
            {"GITHUB_TOKEN": "from-github-token", "GH_API_TOKEN": "from-api-token"},
            None,
            "from-api-token",
            id="gh-api-token-beats-github-token",
        ),
    ],
)
@mock.patch("repo_stats.hosts.github.subprocess.run", autospec=True)
def test_token_priority(run, env, explicit, expected, tmp_path, monkeypatch):
    """Explicit argument beats env variables, which beat the `gh` CLI."""
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert GitHub("a/b", str(tmp_path), auth_token=explicit).auth_token == expected
    run.assert_not_called()


@mock.patch("repo_stats.hosts.github.shutil.which", autospec=True, return_value="/usr/bin/gh")
@mock.patch(
    "repo_stats.hosts.github.subprocess.run", autospec=True, return_value=mock.Mock(stdout="cli-token\n", returncode=0)
)
def test_token_from_gh_cli(run, which_mock, tmp_path):
    assert GitHub("a/b", str(tmp_path)).auth_token == "cli-token"
    # the token must travel through a pipe only: never on argv, never via a shell
    args, kwargs = run.call_args
    assert args[0] == ["/usr/bin/gh", "auth", "token", "--hostname", "github.com"]
    assert not kwargs.get("shell")


@pytest.mark.parametrize("which", [None, "/usr/bin/gh"])
@mock.patch("repo_stats.hosts.github.subprocess.run", autospec=True, return_value=mock.Mock(stdout="", returncode=1))
def test_token_cli_unavailable(run_mock, tmp_path, which):
    """Missing `gh` or a logged-out `gh` falls back to anonymous access."""
    with mock.patch("repo_stats.hosts.github.shutil.which", autospec=True, return_value=which):
        assert GitHub("a/b", str(tmp_path)).auth_token is None
