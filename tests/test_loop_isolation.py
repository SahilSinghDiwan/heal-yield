"""Target patches through the whole loop, and one flake-gate process per file."""

import json
import os
import sys

import pytest

from heal_yield import guard, metrics, report, verify
from heal_yield.loop import LoopConfig, run_loop, write_run
from heal_yield.runstore import RunStore

GENERATOR = r'''
import argparse, json, os
p = argparse.ArgumentParser()
for a in ("--module", "--source-file", "--repo", "--out-dir", "--meta-out", "--feedback-file"):
    p.add_argument(a)
p.add_argument("--round", type=int)
a = p.parse_args()
os.makedirs(a.out_dir, exist_ok=True)
FILES = %r
for name, text in FILES.get((a.module, a.round), {}).items():
    with open(os.path.join(a.out_dir, name), "w") as fh:
        fh.write(text)
with open(a.meta_out, "w") as fh:
    json.dump({"model": "fake/1", "prompt_tokens": 0,
               "completion_tokens": 0, "usd": 0.0, "fixture": True}, fh)
'''

HEAD = "import tinypkg.core as core\n\n"
GREEN = "def test_green():\n    assert core.double(2) == 4\n\n"
WRONG = "def test_wrong():\n    assert core.double(3) == 7\n"
PATCH = "core.double = lambda n: 7 if n == 3 else n * 2\n\n"


@pytest.fixture()
def go(tmp_path):
    repo = tmp_path / "tinypkg"
    pkg = repo / "tinypkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "core.py").write_text("def double(n):\n    return n * 2\n")
    (pkg / "other.py").write_text(
        "from . import core\n\n\ndef quad(n):\n    return core.double(core.double(n))\n")
    (repo / "conftest.py").write_text(
        "import sys, os\nsys.path.insert(0, os.path.dirname(__file__))\n")

    def run(files, modules=("tinypkg.core",), k=1):
        script = tmp_path / "gen.py"
        script.write_text(GENERATOR % (files,))
        store = RunStore(str(tmp_path / "run"))
        config = LoopConfig(
            repo_dir=str(repo), package="tinypkg", modules=list(modules),
            module_files={m: m.replace(".", os.sep) + ".py" for m in modules},
            generator_command="%s %s" % (sys.executable, script), k=k,
            ceiling_usd=1.0, per_candidate_timeout_s=60.0, generator_timeout_s=120.0,
            per_candidate_coverage=False)
        result = run_loop(config, store, sha="0" * 40, manifest_version="test")
        write_run(store, result)
        checked = verify.verify_run(store.root)
        assert checked["ok"], checked["checks"]
        return store, {c["name"]: c for c in result["candidates"]}, result

    run.repo = repo
    return run


def test_a_repair_that_patches_the_target_is_rejected_and_never_installed(go):
    _store, by_name, run = go({
        ("tinypkg.core", 0): {"test_core.py": HEAD + GREEN + WRONG},
        ("tinypkg.core", 1): {"test_core.py": HEAD + PATCH + GREEN + WRONG},
    })
    wrong = by_name["test_wrong"]
    assert wrong["disposition"] == "weakened-rejected"
    assert wrong["guard_reason"] == guard.TARGET_PATCH_MESSAGE
    assert by_name["test_green"]["disposition"] == "passed"
    installed = (go.repo / "heal_yield_generated" / "test_core.py").read_text()
    assert installed == HEAD + GREEN + WRONG, "the previous file must be put back"
    m10 = run["metrics"]["metric_10_assertion_weakening_guard"]
    assert m10["by_reason"] == {guard.TARGET_PATCH_MESSAGE: 1}
    assert guard.TARGET_PATCH_MESSAGE in report.render(run, run["metrics"])


def test_a_patch_only_in_a_function_that_is_carried_forward_does_not_count(go):
    """The model's rewrite of a passing test never runs, so its patch does not either."""
    patched_green = GREEN.replace("    assert", "    core.double = lambda n: 4\n    assert")
    _store, by_name, _run = go({
        ("tinypkg.core", 0): {"test_core.py": HEAD + GREEN + WRONG},
        ("tinypkg.core", 1): {
            "test_core.py": HEAD + patched_green + WRONG.replace("7", "6")},
    })
    assert by_name["test_green"]["disposition"] == "passed"
    assert by_name["test_wrong"]["disposition"] == "passed"


def test_a_first_round_file_that_patches_the_target_is_not_a_first_pass_success(go):
    _store, by_name, run = go({
        ("tinypkg.core", 0): {"test_core.py": HEAD + PATCH + GREEN + WRONG},
    })
    for c in by_name.values():
        assert c["disposition"] == "weakened-rejected"
        assert c["guard_reason"] == guard.TARGET_PATCH_MESSAGE
        assert c["built_round_0"]
    m = run["metrics"]
    assert m["n"] == 2, "N does not shrink"
    assert m["metric_3_first_pass_green_rate"]["numerator"] == 0
    assert m["metric_5_heal_yield"]["denominator"] == 2
    assert m["metric_9_dispositions"]["never_healed_total"] == 0, "no repair round was entered"


def test_one_files_import_time_side_effect_cannot_fail_another_file_in_the_gate(go):
    """An evasion the static check misses must still not leak between files."""
    evasion = "exec('core.double = lambda n: 0')\n\ndef test_a():\n    assert core.double(2) == 0\n"
    other = "from tinypkg.other import quad\n\ndef test_quad():\n    assert quad(1) == 4\n"
    store, by_name, run = go({
        ("tinypkg.core", 0): {"test_core.py": HEAD + evasion},
        ("tinypkg.other", 0): {"test_other.py": other},
    }, modules=("tinypkg.core", "tinypkg.other"))
    assert by_name["test_quad"]["disposition"] == "passed", by_name["test_quad"]
    gate = sorted(os.listdir(store.raw("pytest", "gate")))
    assert len([f for f in gate if f.endswith(".jsonl")]) == 10, "5 executions x 2 files"
    assert run["config"]["flake_gate_isolation"] == "per-file"


# ----------------------------------------------------------- the denominator
def _c(name, disposition, healed, *outcomes):
    return {"id": name, "name": name, "disposition": disposition, "healed_at_round": healed,
            "built_round_0": True, "rounds": [
                {"round": i, "phase": "run", "outcome": o} for i, o in enumerate(outcomes)]}


def _payload(cands, version=2):
    run = {"status": "complete", "config": {"k": 3}, "candidates": cands, "coverage": {},
           "cost": {"ceiling_usd": 1.0, "records": []}}
    if version > 1:
        run["metrics_version"] = version
    return run


P, F = "passed", "failed"


def test_the_denominator_is_what_failed_at_round_0():
    cands = [_c("f%d" % i, "still-failing", None, F, F) for i in range(8)]
    cands += [_c("h%d" % i, "passed", 1, F, P) for i in range(4)]
    cands += [_c("green", "passed", 0, P)]
    cands += [_c("adds-nothing", "no-coverage-increase", None, P)]
    cands += [_c("flaky", "still-flaky", None, P)]
    cands += [_c("broken-then-restored", "passed", 2, P, F, P)]
    m = metrics.compute(_payload(cands))["metric_5_heal_yield"]
    assert (m["numerator"], m["denominator"]) == (4, 12)
    assert m["pct"] == pytest.approx(100 * 4 / 12)


def test_a_run_published_under_the_old_definition_still_recomputes_to_its_old_number():
    cands = [_c("f%d" % i, "still-failing", None, F, F) for i in range(9)]
    cands += [_c("adds-nothing", "no-coverage-increase", None, P), _c("h", "passed", 1, F, P)]
    old = metrics.compute(_payload(cands, version=1))
    assert old["metric_5_heal_yield"]["denominator"] == 11
    assert "metrics_version" not in old
    assert metrics.compute(_payload(cands, version=1), version=2)[
        "metric_5_heal_yield"]["denominator"] == 10


def test_the_report_command_can_apply_the_new_definition_to_an_old_run(tmp_path, capsys):
    from heal_yield.cli import build_parser

    args = build_parser().parse_args(["report", "--run", "x", "--metrics-version", "2"])
    assert args.metrics_version == 2
    assert json.dumps(metrics.SUPPORTED_VERSIONS) == "[1, 2]"
