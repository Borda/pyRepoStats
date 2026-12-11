"""The action definition and the example workflow, read as YAML and never run."""

import re

import pytest
from conftest import ACTION_PATH, load_yaml

from repo_stats.metrics.inputs import _FIELDS, _FLAGS

ACTION = load_yaml(ACTION_PATH / "action.yml")
EXAMPLE = load_yaml(ACTION_PATH / "examples" / "repo-stats.yml")
INPUTS = sorted({*_FIELDS, *_FLAGS, "token"})
(STEP,) = ACTION["runs"]["steps"]
JOB_STEPS = EXAMPLE["jobs"]["stats"]["steps"]
(RUN_STEP,) = (step for step in JOB_STEPS if step.get("id") == "stats")
(COMMIT_STEP,) = (step for step in JOB_STEPS if "git push" in step.get("run", ""))


def test_action_declares_exactly_the_inputs_of_the_entry_point() -> None:
    assert sorted(ACTION["inputs"]) == INPUTS


@pytest.mark.parametrize("name", INPUTS)
def test_input_reaches_its_variable_through_env(name: str) -> None:
    assert STEP["env"][f"REPO_STATS_{name.upper().replace('-', '_')}"] == f"${{{{ inputs.{name} }}}}"


@pytest.mark.parametrize("name", INPUTS)
def test_input_description_is_a_whole_sentence(name: str) -> None:
    assert ACTION["inputs"][name]["description"].endswith(".")  # a plain value with ` #` is cut at the comment


@pytest.mark.parametrize(
    ("name", "default"),
    [
        pytest.param("repository", "${{ github.repository }}", id="repository"),
        pytest.param("token", "${{ github.token }}", id="token"),
        pytest.param("render-only", "false", id="render-only"),
        pytest.param("reset", "false", id="reset"),
        pytest.param("package", "", id="package-unset"),
        pytest.param("frequency", "", id="frequency-from-entry-point"),
    ],
)
def test_input_defaults(name: str, default: str) -> None:
    assert ACTION["inputs"][name]["default"] == default


@pytest.mark.parametrize("name", ["changed", "path"])
def test_output_comes_from_the_step(name: str) -> None:
    assert ACTION["outputs"][name]["value"] == f"${{{{ steps.stats.outputs.{name} }}}}"


def test_action_is_one_isolated_launch_without_installs() -> None:
    assert ACTION["runs"]["using"] == "composite"
    assert STEP["shell"] == "bash"
    assert "uses" not in STEP
    assert re.fullmatch(r"python3 -I -S -c \".*\"", STEP["run"].strip())
    assert STEP["env"]["REPO_STATS_ACTION_PATH"] == "${{ github.action_path }}"


def test_example_triggers_on_schedule_and_manual_render_only() -> None:
    assert sorted(EXAMPLE["on"]) == ["schedule", "workflow_dispatch"]
    assert EXAMPLE["on"]["workflow_dispatch"]["inputs"]["render-only"]["type"] == "boolean"


def test_example_grants_write_to_contents_only_and_never_cancels_a_run() -> None:
    assert EXAMPLE["permissions"] == {"contents": "write"}
    assert EXAMPLE["concurrency"]["cancel-in-progress"] is False


def test_example_checks_out_the_branch_tip_with_a_pinned_commit() -> None:
    checkout = JOB_STEPS[0]
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"]["ref"] == "${{ github.ref_name }}"


def test_example_passes_only_declared_inputs() -> None:
    assert set(RUN_STEP["with"]) <= set(ACTION["inputs"])
    assert RUN_STEP["with"]["render-only"] == "${{ inputs.render-only || 'false' }}"


def test_example_commits_only_a_changed_file_by_its_literal_path() -> None:
    assert COMMIT_STEP["if"] == "steps.stats.outputs.changed == 'true'"
    assert COMMIT_STEP["env"] == {"SVG": "${{ steps.stats.outputs.path }}"}
    assert 'git --literal-pathspecs add -- "$SVG"' in COMMIT_STEP["run"]
