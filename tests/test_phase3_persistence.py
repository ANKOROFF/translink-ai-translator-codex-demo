from __future__ import annotations

from hashlib import sha256
from pathlib import Path

import pytest

from translink.core.errors import (
    ArtifactStorageError,
    DatabaseError,
    InjectedCrash,
    InvalidStateTransition,
)
from translink.persistence import LocalExecutionStore
from translink.translation import MockTranslator
from translink.workflows import MQXLIFFJobWorkflow, execution_fingerprint


def _many_unit_mqxliff(path: Path, count: int = 100) -> Path:
    units = "".join(
        f'<trans-unit id="u{index}" mq:segmentguid="g{index}"><source>Source {index}.</source>'
        f"<target>Target {index}.</target></trans-unit>"
        for index in range(count)
    )
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2" '
        'xmlns:mq="MQXliff"><file original="fixture" source-language="ru" '
        'target-language="en" datatype="x-memoq"><body>'
        f"{units}</body></file></xliff>",
        encoding="utf-8",
    )
    return path


def _new_job(
    runtime_root: Path, source: Path, translator: MockTranslator
) -> tuple[MQXLIFFJobWorkflow, str]:
    workflow = MQXLIFFJobWorkflow(runtime_root, translator)
    artifact_id = workflow.register_source(source)
    return workflow, workflow.create_job(artifact_id)


def test_schema_artifact_deduplication_and_invalid_transition(tmp_path, basic_path) -> None:
    workflow, job_id = _new_job(tmp_path, basic_path, MockTranslator("identity"))
    assert workflow.store.schema_version() == 8
    duplicate = workflow.register_source(basic_path)
    assert duplicate == workflow.store.get_job(job_id).source_artifact_id
    with pytest.raises(InvalidStateTransition):
        workflow.store.transition_job(job_id, "COMPLETED", "cannot skip checkpoints")
    workflow.close()


def test_corrupt_existing_database_is_not_silently_recreated(tmp_path) -> None:
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    (runtime / "translink.sqlite3").write_bytes(b"not a sqlite database")
    with pytest.raises(DatabaseError, match="cannot open"):
        LocalExecutionStore(runtime)


def test_crash_at_73_percent_restarts_without_reprocessing_durable_units(tmp_path) -> None:
    source = _many_unit_mqxliff(tmp_path / "hundred.mqxliff")
    translator = MockTranslator("marker")
    workflow, job_id = _new_job(tmp_path / "runtime", source, translator)
    assert workflow.extract_job(job_id) == 100
    with pytest.raises(InjectedCrash, match="after durable"):
        workflow.process_job(job_id, crash_after_durable_results=73)
    assert len(translator.invocations) == 73
    workflow.close()

    restarted = MQXLIFFJobWorkflow(tmp_path / "runtime", translator)
    assert restarted.process_job(job_id) == 27
    assert len(translator.invocations) == 100
    completed = restarted.render_and_validate_job(job_id)
    assert completed.state == "COMPLETED"
    assert len(restarted.store.units(job_id)) == 100
    assert {unit.state for unit in restarted.store.units(job_id)} == {"QA_PASSED"}
    assert restarted.process_job(job_id) == 0
    assert len(translator.invocations) == 100
    restarted.close()


def test_precommit_crash_is_retried_and_stale_attempt_is_recovered(tmp_path, basic_path) -> None:
    translator = MockTranslator("marker")
    workflow, job_id = _new_job(tmp_path / "runtime", basic_path, translator)
    workflow.extract_job(job_id)
    with pytest.raises(InjectedCrash, match="before result"):
        workflow.process_job(job_id, crash_before_commit_at=1)
    workflow.close()

    restarted = MQXLIFFJobWorkflow(tmp_path / "runtime", translator)
    assert restarted.process_job(job_id) == 2
    assert translator.invocations.count("mqxliff:u1") == 2
    attempts = restarted.store.attempts(job_id)
    assert [attempt["state"] for attempt in attempts] == ["UNKNOWN", "COMMITTED", "COMMITTED"]
    restarted.close()


def test_render_temp_failure_never_creates_output_record(tmp_path, basic_path) -> None:
    translator = MockTranslator("marker")
    workflow, job_id = _new_job(tmp_path / "runtime", basic_path, translator)
    with pytest.raises(ArtifactStorageError, match="temporary artifact"):
        workflow.render_and_validate_job(job_id, fail_after_temp_write=True)
    assert workflow.store.get_job(job_id).output_artifact_id is None
    assert not list((tmp_path / "runtime" / "temp").iterdir())
    calls_before = len(translator.invocations)
    workflow.close()

    restarted = MQXLIFFJobWorkflow(tmp_path / "runtime", translator)
    assert restarted.render_and_validate_job(job_id).state == "COMPLETED"
    assert len(translator.invocations) == calls_before
    restarted.close()


def test_registered_output_is_revalidated_without_retranslation_after_restart(
    tmp_path, basic_path
) -> None:
    translator = MockTranslator("marker")
    workflow, job_id = _new_job(tmp_path / "runtime", basic_path, translator)
    with pytest.raises(InjectedCrash, match="output registration"):
        workflow.render_and_validate_job(job_id, crash_after_output_registration=True)
    output_id = workflow.store.get_job(job_id).output_artifact_id
    assert output_id is not None
    calls_before = len(translator.invocations)
    workflow.close()

    restarted = MQXLIFFJobWorkflow(tmp_path / "runtime", translator)
    assert restarted.render_and_validate_job(job_id).state == "COMPLETED"
    assert len(translator.invocations) == calls_before
    restarted.close()


def test_missing_registered_output_is_rerendered_without_retranslation(
    tmp_path, basic_path
) -> None:
    translator = MockTranslator("marker")
    workflow, job_id = _new_job(tmp_path / "runtime", basic_path, translator)
    with pytest.raises(InjectedCrash):
        workflow.render_and_validate_job(job_id, crash_after_output_registration=True)
    output = workflow.store.get_artifact(workflow.store.get_job(job_id).output_artifact_id or "")
    Path(output.storage_path).unlink()
    calls_before = len(translator.invocations)
    workflow.close()

    restarted = MQXLIFFJobWorkflow(tmp_path / "runtime", translator)
    completed = restarted.render_and_validate_job(job_id)
    assert completed.state == "COMPLETED"
    assert len(translator.invocations) == calls_before
    assert restarted.store.get_job(job_id).output_artifact_id is not None
    restarted.close()


def test_execution_fingerprint_changes_with_profile_or_route(basic_path) -> None:
    from translink.adapters.mqxliff import MQXLIFFAdapter

    unit = MQXLIFFAdapter().extract_path(basic_path).units[0]
    baseline = execution_fingerprint(unit, "profile-a", "mock:marker")
    assert baseline == execution_fingerprint(unit, "profile-a", "mock:marker")
    assert baseline != execution_fingerprint(unit, "profile-b", "mock:marker")
    assert baseline != execution_fingerprint(unit, "profile-a", "mock:identity")


def test_real_golden_persisted_identity_keeps_raw_immutable(tmp_path, golden_path) -> None:
    before = sha256(golden_path.read_bytes()).hexdigest()
    workflow, job_id = _new_job(tmp_path / "runtime", golden_path, MockTranslator("identity"))
    assert workflow.extract_job(job_id) == 6820
    assert workflow.render_and_validate_job(job_id).state == "COMPLETED"
    assert sha256(golden_path.read_bytes()).hexdigest() == before
    workflow.close()
