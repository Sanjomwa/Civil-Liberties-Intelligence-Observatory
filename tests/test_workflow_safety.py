"""Offline checks on the GitHub workflows, on how the agreement check makes sure
its dataset exists, and on the GCP setup script.

They read files from the repository and use a stand-in BigQuery client, so they
need no network and no credentials.
"""

import importlib.util
import re
from pathlib import Path

import pytest
import yaml
from google.api_core.exceptions import Forbidden, NotFound

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"
WORKFLOWS = sorted([*WORKFLOW_DIR.glob("*.yml"), *WORKFLOW_DIR.glob("*.yaml")])
SETUP_SCRIPT = REPO_ROOT / "infra" / "setup-gcp.sh"
AGREEMENT_CHECK = (
    REPO_ROOT / "Bruin" / "scripts" / "agreement_check" / "ooni_agreement_check.py"
)

PINNED = re.compile(r"[^@\s]+@[0-9a-f]{40}")
TAGGED_USES_LINE = re.compile(
    r"^\s*(?:-\s+)?uses:\s*([^\s#]+)[ \t]+#[ \t]*v\d+(?:\.\d+)*[ \t]*$",
    re.MULTILINE,
)
EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
TYPED_VALUE = re.compile(r"\binputs\b|\bgithub\.event\b")
PIPED_DOWNLOAD = re.compile(
    # curl ... | sh, also through sudo, env or a full path
    r"\b(?:curl|wget)\b[^\n]*\|\s*(?:sudo\s+(?:-\S+\s+)*)?(?:env\s+(?:\S+=\S*\s+)*)?"
    r"(?:\S*/)?(?:ba|da|z|k)?sh\b"
    # bash <(curl ...), sh -c "$(curl ...)"
    r"|(?:\bsource\b|\b(?:ba|da|z|k)?sh\b)[^\n]*(?:<\(|\$\()\s*(?:curl|wget)\b"
)
INSTALL_COMMAND = re.compile(
    r"\b(?:pip3?|npm|apt|apt-get)\b[^\n]*\binstall\b|\b(?:curl|wget)\b"
)
SIGN_IN_ACTION = "google-github-actions/auth@"


def load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def steps_of(job):
    return job.get("steps", [])


def run_texts(workflow):
    return [
        step["run"]
        for job in workflow["jobs"].values()
        for step in steps_of(job)
        if "run" in step
    ]


def triggers_of(workflow):
    # YAML 1.1 reads an unquoted `on:` key as the boolean True.
    on = workflow.get("on", workflow.get(True))
    return {on} if isinstance(on, str) else set(on)


def takes_typed_value(script):
    return any(TYPED_VALUE.search(body) for body in EXPRESSION.findall(script))


def pipes_download_into_shell(script):
    joined = re.sub(r"\\\n|(?<=\|)[ \t]*\n", " ", script)
    return bool(PIPED_DOWNLOAD.search(joined))


def writes_id_token(permissions):
    if permissions == "write-all":
        return True
    return isinstance(permissions, dict) and permissions.get("id-token") == "write"


def signs_in(step):
    return step.get("uses", "").startswith(SIGN_IN_ACTION)


def installs(step):
    return step.get("uses", "").startswith("actions/setup-") or bool(
        INSTALL_COMMAND.search(step.get("run", ""))
    )


# --- the workflows ---------------------------------------------------------


def test_there_are_workflows_and_sign_ins_to_check():
    assert WORKFLOWS
    assert any(
        signs_in(step)
        for path in WORKFLOWS
        for job in load(path)["jobs"].values()
        for step in steps_of(job)
    )


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit_with_its_tag(path):
    jobs = load(path)["jobs"].values()
    used = [job["uses"] for job in jobs if "uses" in job]
    used += [step["uses"] for job in jobs for step in steps_of(job) if "uses" in step]
    assert [ref for ref in used if not PINNED.fullmatch(ref)] == []
    tagged = TAGGED_USES_LINE.findall(path.read_text(encoding="utf-8"))
    assert sorted(tagged) == sorted(used), "each uses: line needs '# vN' after it"


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_permissions_are_declared(path):
    workflow = load(path)
    assert "permissions" in workflow or all(
        "permissions" in job for job in workflow["jobs"].values()
    )


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_typed_value_stands_in_command_text(path):
    assert [s for s in run_texts(load(path)) if takes_typed_value(s)] == []


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_download_is_piped_into_a_shell(path):
    assert [s for s in run_texts(load(path)) if pipes_download_into_shell(s)] == []


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_workflow_that_can_sign_in_runs_on_pull_requests(path):
    workflow = load(path)
    blocks = [workflow.get("permissions")]
    blocks += [job.get("permissions") for job in workflow["jobs"].values()]
    if any(writes_id_token(block) for block in blocks):
        assert not triggers_of(workflow) & {"pull_request", "pull_request_target"}


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_sign_in_comes_after_the_last_install_step(path):
    for name, job in load(path)["jobs"].items():
        steps = steps_of(job)
        sign_ins = [i for i, step in enumerate(steps) if signs_in(step)]
        install_steps = [i for i, step in enumerate(steps) if installs(step)]
        if sign_ins and install_steps:
            assert min(sign_ins) > max(install_steps), name


@pytest.mark.parametrize(
    "script, expected",
    [
        ("curl -LsSf https://example.org/install | sh", True),
        ("wget -qO- https://example.org/i | sudo -E bash", True),
        ('curl "https://example.org/i?a=1&b=2" |\n  /bin/sh -s', True),
        ("curl -s https://example.org/i \\\n  | bash", True),
        ("bash <(curl -s https://example.org/i)", True),
        ('sh -c "$(curl -fsSL https://example.org/i)"', True),
        ('curl -fsSL -o "$f" https://example.org/a.tar.gz', False),
        ('curl -s https://example.org/a | sha256sum', False),
        ('echo "$HASH  $f" | sha256sum -c -', False),
    ],
)
def test_piped_download_detector(script, expected):
    assert pipes_download_into_shell(script) is expected


@pytest.mark.parametrize(
    "script, expected",
    [
        ('run "${{ inputs.test_type }}"', True),
        ("echo ${{github.event.pull_request.title}}", True),
        ("echo ${{ format('{0}', inputs.name) }}", True),
        ("echo ${{ github.event_name }}", False),
        ("echo ${{ steps.check.outputs.exit_code }}", False),
        ('run "$TEST_TYPE"', False),
    ],
)
def test_typed_value_detector(script, expected):
    assert takes_typed_value(script) is expected


# --- the agreement check's dataset step ------------------------------------


@pytest.fixture(scope="module")
def agreement_check():
    spec = importlib.util.spec_from_file_location(
        "ooni_agreement_check_under_test", AGREEMENT_CHECK
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StandInClient:
    def __init__(self, lookup_error=None):
        self.lookup_error = lookup_error
        self.looked_up = []
        self.statements = []

    def get_dataset(self, dataset_id):
        self.looked_up.append(dataset_id)
        if self.lookup_error:
            raise self.lookup_error

    def query(self, sql):
        self.statements.append(" ".join(sql.split()))
        return self

    def result(self):
        return None

    def kinds(self):
        return [" ".join(s.split()[:2]) for s in self.statements]


BOTH_PLACES = [
    ("ensure_audit_table", ["CREATE TABLE", "ALTER TABLE"]),
    ("ensure_findings_table", ["CREATE TABLE"]),
]


@pytest.mark.parametrize("function, table_statements", BOTH_PLACES)
def test_an_existing_dataset_is_not_created(
    agreement_check, function, table_statements
):
    client = StandInClient()
    getattr(agreement_check, function)(client, "a-project")
    assert client.looked_up == ["a-project.audit"]
    assert client.kinds() == table_statements


@pytest.mark.parametrize("function, table_statements", BOTH_PLACES)
def test_a_missing_dataset_is_created_once(
    agreement_check, function, table_statements
):
    client = StandInClient(NotFound("no such dataset"))
    getattr(agreement_check, function)(client, "a-project")
    assert client.kinds() == ["CREATE SCHEMA", *table_statements]
    assert client.statements[0] == (
        "CREATE SCHEMA IF NOT EXISTS `a-project.audit` "
        "OPTIONS(location='us-central1')"
    )


@pytest.mark.parametrize("function, table_statements", BOTH_PLACES)
def test_another_lookup_error_is_not_swallowed(
    agreement_check, function, table_statements
):
    client = StandInClient(Forbidden("not allowed"))
    with pytest.raises(Forbidden):
        getattr(agreement_check, function)(client, "a-project")
    assert client.statements == []


# --- the setup script ------------------------------------------------------


def test_setup_script_creates_no_key():
    script = SETUP_SCRIPT.read_text(encoding="utf-8").replace("\\\n", " ")
    assert not re.search(r"\bkeys\s+create\b", script)
