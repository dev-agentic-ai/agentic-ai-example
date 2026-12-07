"""Mirror local eval cases into a LangSmith dataset (one-way: local files win).

Each case becomes one example:

    inputs     {"case_id", "build_log", "commits", "meta"}   what the pipeline sees
    outputs    the labels from expected.yaml                  reference answers
    metadata   {"case_id", "failure_class", "should_abstain", "build_url"}

Examples are matched to cases by ``metadata.case_id``, so re-syncing updates
changed cases in place instead of creating duplicates. LangSmith versions the
dataset on every change, so earlier experiments keep pointing at their data.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

from ci_triage_agent.evals.schema import EvalCase

DEFAULT_DATASET = os.environ.get("LANGSMITH_EVAL_DATASET", "ci-triage-eval")
DATASET_DESCRIPTION = (
    "Frozen Jenkins build failures with hand-checked labels for the CI triage agent. "
    "Synced from evals/cases by scripts/sync_langsmith_dataset.py; edit the local files, not this dataset."
)
_OUR_METADATA_KEYS = ("case_id", "failure_class", "should_abstain", "build_url")


def example_from_case(case: EvalCase) -> dict[str, Any]:
    """The LangSmith example for one local case."""
    return {
        "inputs": {
            "case_id": case.case_id,
            "build_log": case.log,
            "commits": case.commits,
            "meta": case.meta,
        },
        "outputs": case.expected.model_dump(mode="json"),
        "metadata": {
            "case_id": case.case_id,
            "failure_class": case.expected.failure_class,
            "should_abstain": case.expected.should_abstain,
            "build_url": case.meta.get("build_url", ""),
        },
    }


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


@dataclass
class SyncReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    dataset_created: bool = False


def sync_dataset(client: Any, cases: list[EvalCase], dataset_name: str = DEFAULT_DATASET,
                 prune: bool = True, dry_run: bool = False) -> SyncReport:
    """Create, update or delete examples so the dataset matches ``cases``.

    ``prune`` deletes examples whose case is no longer in ``cases`` (e.g. a case
    you deleted or set back to reviewed: false).
    """
    report = SyncReport()

    if client.has_dataset(dataset_name=dataset_name):
        dataset = client.read_dataset(dataset_name=dataset_name)
        existing = {}
        for ex in client.list_examples(dataset_id=dataset.id):
            cid = (ex.metadata or {}).get("case_id")
            if cid:
                existing[cid] = ex
    else:
        report.dataset_created = True
        dataset = None if dry_run else client.create_dataset(dataset_name, description=DATASET_DESCRIPTION)
        existing = {}

    to_create = []
    for case in cases:
        new = example_from_case(case)
        ex = existing.get(case.case_id)
        if ex is None:
            to_create.append(new)
            report.created.append(case.case_id)
            continue
        old_meta = {k: (ex.metadata or {}).get(k) for k in _OUR_METADATA_KEYS}
        if _same(ex.inputs, new["inputs"]) and _same(ex.outputs, new["outputs"]) and _same(old_meta, new["metadata"]):
            report.unchanged.append(case.case_id)
            continue
        report.updated.append(case.case_id)
        if not dry_run:
            client.update_example(ex.id, inputs=new["inputs"], outputs=new["outputs"],
                                  metadata={**(ex.metadata or {}), **new["metadata"]})

    if to_create and not dry_run:
        client.create_examples(dataset_id=dataset.id, examples=to_create)

    if prune:
        local_ids = {c.case_id for c in cases}
        gone = [cid for cid in existing if cid not in local_ids]
        report.deleted = sorted(gone)
        if gone and not dry_run:
            client.delete_examples([existing[cid].id for cid in gone])

    return report
