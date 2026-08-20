from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from translink.core.errors import InjectedCrash, RouteExhausted
from translink.providers import MockProvider, ModelRouter
from translink.providers.contract import Route
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.workflows import MQXLIFFProviderJobWorkflow


def _source(path: Path, count: int = 100) -> Path:
    units = "".join(
        f'<trans-unit id="u{i}" mq:segmentguid="g{i}"><source>Source {i}.</source><target>Target {i}.</target></trans-unit>'
        for i in range(count)
    )
    path.write_text(
        '<?xml version="1.0"?><xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2" xmlns:mq="MQXliff">'
        '<file source-language="ru" target-language="en" datatype="x-memoq"><body>'
        + units
        + "</body></file></xliff>",
        encoding="utf-8",
    )
    return path


def _workflow(
    root: Path, bulk: MockProvider, hard: MockProvider | None = None, *, batch_size: int = 10
):
    hard = hard or bulk
    router = ModelRouter(
        {
            "bulk_translation": Route("bulk_translation", "bulk-v1", bulk),
            "hard_retry": Route("hard_retry", "hard-v1", hard),
        }
    )
    return MQXLIFFProviderJobWorkflow(
        root, router, BatchPlanner(BatchPlannerConfig(max_units=batch_size))
    )


def _job(workflow, source: Path) -> str:
    return workflow.create_job(workflow.register_source(source))


def test_batch_planning_is_deterministic_and_bounded(tmp_path) -> None:
    source = _source(tmp_path / "source.mqxliff", 23)
    workflow = _workflow(tmp_path / "runtime", MockProvider("identity"), batch_size=10)
    job_id = _job(workflow, source)
    workflow.extract_job(job_id)
    batches = workflow.plan_batches(job_id)
    assert [len(workflow.store.batch_unit_ids(batch["batch_id"])) for batch in batches] == [
        10,
        10,
        3,
    ]
    assert [batch["ordinal"] for batch in batches] == [0, 1, 2]
    assert workflow.plan_batches(job_id)[0]["batch_fingerprint"] == batches[0]["batch_fingerprint"]
    workflow.close()


def test_100_units_crash_after_three_durable_batches_resumes_seven(tmp_path) -> None:
    source = _source(tmp_path / "source.mqxliff")
    provider = MockProvider("marker")
    workflow = _workflow(tmp_path / "runtime", provider)
    job_id = _job(workflow, source)
    with pytest.raises(InjectedCrash, match="after durable batch"):
        workflow.process_batched_job(job_id, crash_after_commit_ordinal=2)
    assert len(provider.invocations) == 3
    workflow.close()

    restarted = _workflow(tmp_path / "runtime", provider)
    assert restarted.process_batched_job(job_id) == 7
    assert len(provider.invocations) == 10
    assert restarted.render_and_validate_batched_job(job_id).state == "COMPLETED"
    assert len(provider.invocations) == 10
    assert len(restarted.store.usage(job_id)) == 10
    restarted.close()


def test_precommit_crash_repeats_provider_but_postcommit_does_not(tmp_path) -> None:
    source = _source(tmp_path / "source.mqxliff", 10)
    provider = MockProvider("marker")
    workflow = _workflow(tmp_path / "runtime", provider)
    job_id = _job(workflow, source)
    with pytest.raises(InjectedCrash, match="before batch commit"):
        workflow.process_batched_job(job_id, crash_before_commit_ordinal=0)
    assert len(provider.invocations) == 1
    workflow.close()
    restarted = _workflow(tmp_path / "runtime", provider)
    assert restarted.process_batched_job(job_id) == 1
    assert len(provider.invocations) == 2
    restarted.close()


def test_transient_bulk_failure_escalates_to_hard_route_and_records_usage(tmp_path) -> None:
    source = _source(tmp_path / "source.mqxliff", 10)
    bulk, hard = MockProvider("fail_once"), MockProvider("marker")
    workflow = _workflow(tmp_path / "runtime", bulk, hard)
    job_id = _job(workflow, source)
    assert workflow.process_batched_job(job_id) == 1
    attempts = workflow.store.batch_attempts(job_id)
    assert [attempt["route_id"] for attempt in attempts] == ["bulk_translation", "hard_retry"]
    assert [attempt["state"] for attempt in attempts] == ["FAILED", "COMMITTED"]
    assert len(workflow.store.usage(job_id)) == 1
    workflow.close()


@pytest.mark.parametrize("mode", ["malformed", "partial", "duplicate"])
def test_invalid_structured_response_is_never_rendered(tmp_path, mode: str) -> None:
    source = _source(tmp_path / "source.mqxliff", 10)
    provider = MockProvider(mode)
    workflow = _workflow(tmp_path / "runtime", provider)
    job_id = _job(workflow, source)
    with pytest.raises(RouteExhausted):
        workflow.process_batched_job(job_id)
    assert workflow.store.get_job(job_id).output_artifact_id is None
    assert [attempt["state"] for attempt in workflow.store.batch_attempts(job_id)] == [
        "FAILED",
        "FAILED",
    ]
    workflow.close()


def test_removed_provider_placeholder_is_rejected(tmp_path, basic_path) -> None:
    workflow = _workflow(tmp_path / "runtime", MockProvider("placeholder_removed"), batch_size=2)
    job_id = _job(workflow, basic_path)
    with pytest.raises(RouteExhausted):
        workflow.process_batched_job(job_id)
    assert workflow.store.get_job(job_id).output_artifact_id is None
    workflow.close()


def test_real_golden_provider_identity_smoke(tmp_path, golden_path) -> None:
    before = sha256(golden_path.read_bytes()).hexdigest()
    provider = MockProvider("source_identity")
    workflow = _workflow(tmp_path / "runtime", provider, batch_size=250)
    job_id = _job(workflow, golden_path)
    assert workflow.extract_job(job_id) == 6820
    assert len(workflow.plan_batches(job_id)) == 34
    assert sum(unit.state == "RESULT_DURABLE" for unit in workflow.store.units(job_id)) > 0
    assert workflow.render_and_validate_batched_job(job_id).state == "COMPLETED"
    assert len(provider.invocations) == 34
    assert sha256(golden_path.read_bytes()).hexdigest() == before
    workflow.close()
