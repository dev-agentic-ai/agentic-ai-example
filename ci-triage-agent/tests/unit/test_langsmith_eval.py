"""Tests for the LangSmith dataset sync and experiment scoring, with a fake client."""

import uuid
from types import SimpleNamespace

from ci_triage_agent.evals.langsmith_dataset import example_from_case, sync_dataset
from ci_triage_agent.evals.langsmith_run import feedback, make_evaluator, score_outputs
from ci_triage_agent.evals.schema import EvalCase, ExpectedResult

CULPRIT = "1877329" + "a" * 33


def make_case(case_id="case_a", **overrides):
    labels = dict(failure_class="compile_error", key_error_contains="cannot find symbol",
                  culprit_sha="1877329", fix_sha="162a90a", fix_files=["src/FooTest.java"],
                  should_abstain=False, reviewed=True)
    labels.update(overrides)
    return EvalCase(case_id=case_id, path=".", expected=ExpectedResult(**labels),
                    log="[ERROR] cannot find symbol", commits=[{"sha": CULPRIT, "files": []}],
                    meta={"build_url": "http://j/16/", "result": "FAILURE"})


class FakeClient:
    """Just enough of langsmith.Client for sync_dataset."""

    def __init__(self, exists=False):
        self.exists, self.examples, self.calls = exists, {}, []

    def has_dataset(self, dataset_name):
        return self.exists

    def create_dataset(self, name, description=None):
        self.exists = True
        self.calls.append("create_dataset")
        return SimpleNamespace(id="ds1")

    def read_dataset(self, dataset_name):
        return SimpleNamespace(id="ds1")

    def list_examples(self, dataset_id):
        return list(self.examples.values())

    def create_examples(self, dataset_id, examples):
        self.calls.append(f"create_examples:{len(examples)}")
        for e in examples:
            ex = SimpleNamespace(id=str(uuid.uuid4()), **e)
            self.examples[ex.id] = ex

    def update_example(self, example_id, inputs, outputs, metadata):
        self.calls.append("update_example")
        ex = self.examples[example_id]
        ex.inputs, ex.outputs, ex.metadata = inputs, outputs, metadata

    def delete_examples(self, ids):
        self.calls.append(f"delete_examples:{len(ids)}")
        for i in ids:
            self.examples.pop(i)


# ---------- dataset sync ----------

def test_first_sync_creates_dataset_and_examples():
    client = FakeClient()
    report = sync_dataset(client, [make_case("a"), make_case("b")], "ds")
    assert report.dataset_created and report.created == ["a", "b"]
    assert client.calls == ["create_dataset", "create_examples:2"]


def test_resync_without_changes_does_nothing():
    client = FakeClient()
    sync_dataset(client, [make_case("a")], "ds")
    client.calls.clear()
    report = sync_dataset(client, [make_case("a")], "ds")
    assert report.unchanged == ["a"] and client.calls == []


def test_changed_label_updates_in_place():
    client = FakeClient()
    sync_dataset(client, [make_case("a")], "ds")
    report = sync_dataset(client, [make_case("a", notes="relabelled")], "ds")
    assert report.updated == ["a"] and len(client.examples) == 1
    assert next(iter(client.examples.values())).outputs["notes"] == "relabelled"


def test_metadata_added_by_langsmith_does_not_count_as_a_change():
    client = FakeClient()
    sync_dataset(client, [make_case("a")], "ds")
    next(iter(client.examples.values())).metadata["dataset_split"] = ["base"]
    assert sync_dataset(client, [make_case("a")], "ds").unchanged == ["a"]


def test_removed_case_is_pruned_unless_kept():
    client = FakeClient()
    sync_dataset(client, [make_case("a"), make_case("b")], "ds")
    assert sync_dataset(client, [make_case("a")], "ds", prune=False).deleted == []
    report = sync_dataset(client, [make_case("a")], "ds")
    assert report.deleted == ["b"] and len(client.examples) == 1


def test_dry_run_changes_nothing():
    client = FakeClient()
    report = sync_dataset(client, [make_case("a")], "ds", dry_run=True)
    assert report.created == ["a"] and client.calls == [] and not client.examples


def test_example_round_trips_labels():
    ex = example_from_case(make_case())
    assert ExpectedResult.model_validate(ex["outputs"]) == make_case().expected
    assert ex["inputs"]["build_log"] and ex["metadata"]["case_id"] == "case_a"


# ---------- experiment scoring ----------

def outputs(category="code_bug", culprit=CULPRIT, raw=CULPRIT, error=None):
    return {
        "analysis": {"category": category, "key_error_line": "[ERROR] cannot find symbol",
                     "confidence": 0.9, "error_file": "FooTest.java"},
        "correlation": {"culprit_sha": culprit, "reasoning": "r"},
        "fix": {"root_cause": "rc", "suggested_fix": "fix FooTest.java", "patch": None},
        "raw_culprit_sha": raw, "log_fetches": [80], "seconds": 1.2, "error": error,
    }


def test_score_outputs_matches_local_scoring():
    ex = example_from_case(make_case())
    r = score_outputs(ex["inputs"], outputs(), ex["outputs"])
    assert (r.category_ok, r.key_error_ok, r.culprit_ok, r.fix_files_hit) == (True, True, True, True)
    assert r.log_fetches == [80] and r.seconds == 1.2


def test_feedback_skips_checks_that_do_not_apply():
    ex = example_from_case(make_case())
    keys = {f["key"]: f["score"] for f in feedback(score_outputs(ex["inputs"], outputs(), ex["outputs"]))}
    assert keys == {"category": 1, "key_error": 1, "culprit": 1, "fix_file": 1,
                    "no_hallucinated_sha": 1, "no_crash": 1}  # no "abstain": not an abstain case


def test_feedback_flags_hallucination_and_wrong_answers():
    ex = example_from_case(make_case())
    fb = feedback(score_outputs(ex["inputs"], outputs(category="infra", culprit=None, raw="deadbeef"), ex["outputs"]))
    keys = {f["key"]: f for f in fb}
    assert keys["no_hallucinated_sha"]["score"] == 0 and "deadbeef" in keys["no_hallucinated_sha"]["comment"]
    assert keys["category"]["score"] == 0 and "got infra" in keys["category"]["comment"]


def test_crash_is_reported():
    ex = example_from_case(make_case())
    fb = {f["key"]: f for f in feedback(score_outputs(ex["inputs"], outputs(error="Boom: x"), ex["outputs"]))}
    assert fb["no_crash"]["score"] == 0 and "culprit" not in fb


def test_evaluator_numbers_repeated_attempts():
    collected = []
    evaluator = make_evaluator(collected)
    ex = example_from_case(make_case())
    for _ in range(3):
        assert "results" in evaluator(ex["inputs"], outputs(), ex["outputs"])
    assert [r.attempt for r in collected] == [1, 2, 3]
