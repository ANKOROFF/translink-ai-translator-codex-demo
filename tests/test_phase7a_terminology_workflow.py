from __future__ import annotations

import json
from pathlib import Path

import pytest

from translink.core.errors import InvalidStateTransition, TerminologyConflictError
from translink.persistence import LocalExecutionStore
from translink.providers import MockProvider, ModelRouter
from translink.providers.contract import Route
from translink.terminology import (
    SQLiteTermRepository,
    TermEntry,
    TerminologyContext,
    TerminologyService,
    TermScope,
    TermStatus,
)
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.workflows import MQXLIFFProviderJobWorkflow


def _term(
    term_id: str,
    source: str,
    target: str,
    scope: TermScope,
    *,
    scope_id: str | None = None,
    status: TermStatus = TermStatus.APPROVED,
    domain: str | None = None,
) -> TermEntry:
    return TermEntry(
        term_id,
        "ru",
        "en",
        source,
        target,
        scope,
        domain=domain,
        status=status,
        scope_id=scope_id,
    )


def _source(path: Path, texts: tuple[str, ...] = ("ОКУ Банк МСФО", "обычный текст")) -> Path:
    units = "".join(
        f'<trans-unit id="u{i}" mq:segmentguid="g{i}"><source>{text}</source>'
        f"<target>{text}</target></trans-unit>"
        for i, text in enumerate(texts)
    )
    path.write_text(
        '<?xml version="1.0"?><xliff version="1.2" '
        'xmlns="urn:oasis:names:tc:xliff:document:1.2" xmlns:mq="MQXliff">'
        '<file source-language="ru" target-language="en" datatype="x-memoq"><body>'
        + units
        + "</body></file></xliff>",
        encoding="utf-8",
    )
    return path


def _workflow(root: Path, provider: MockProvider) -> MQXLIFFProviderJobWorkflow:
    router = ModelRouter(
        {
            "bulk_translation": Route("bulk_translation", "bulk-v1", provider),
            "hard_retry": Route("hard_retry", "hard-v1", provider),
        }
    )
    return MQXLIFFProviderJobWorkflow(root, router, BatchPlanner(BatchPlannerConfig(max_units=10)))


def test_persisted_context_approved_scope_domain_and_history_survive_restart(tmp_path) -> None:
    store = LocalExecutionStore(tmp_path / "runtime")
    repository = SQLiteTermRepository(store)
    repository.save_all(
        (
            _term("pa", "ОКУ", "ECL", TermScope.PROJECT, scope_id="project-A"),
            _term("pb", "ОКУ", "expected losses", TermScope.PROJECT, scope_id="project-B"),
            _term("ca", "Банк", "Bank", TermScope.CLIENT, scope_id="client-A"),
            _term("cb", "Банк", "Institution", TermScope.CLIENT, scope_id="client-B"),
            _term("global", "МСФО", "IFRS", TermScope.GLOBAL),
            _term("other-domain", "риск", "risk", TermScope.GLOBAL, domain="other"),
            _term(
                "candidate", "резерв", "provision", TermScope.GLOBAL, status=TermStatus.CANDIDATE
            ),
            _term("retired", "ставка", "rate", TermScope.GLOBAL, status=TermStatus.RETIRED),
        )
    )
    # Update preserves created_at and records both authoritative revisions.
    created = store.connection.execute(
        "SELECT created_at FROM terminology_entries WHERE term_id='pa'"
    ).fetchone()[0]
    repository.save_all(
        (_term("pa", "ОКУ", "ECL revised", TermScope.PROJECT, scope_id="project-A"),)
    )
    assert (
        store.connection.execute(
            "SELECT created_at FROM terminology_entries WHERE term_id='pa'"
        ).fetchone()[0]
        == created
    )
    assert [item["revision"] for item in repository.history("pa")] == [1, 2]
    store.close()

    provider = MockProvider("term_obey")
    workflow = _workflow(tmp_path / "runtime", provider)
    source = _source(tmp_path / "source.mqxliff")
    job_id = workflow.create_job(
        workflow.register_source(source),
        project_id="project-A",
        client_id="client-A",
        domain="banking",
    )
    job = workflow.store.get_job(job_id)
    assert (job.project_id, job.client_id, job.domain) == ("project-A", "client-A", "banking")
    service = TerminologyService(
        SQLiteTermRepository(workflow.store),
        TerminologyContext("ru", "en", job.project_id, job.client_id, job.domain),
    )
    resolution = service.resolve("ОКУ Банк МСФО резерв ставка риск")
    assert {match.term.term_id for match in resolution.matches} == {"pa", "ca", "global"}
    workflow.close()

    reopened = _workflow(tmp_path / "runtime", provider)
    loaded = reopened.store.get_job(job_id)
    assert (loaded.project_id, loaded.client_id, loaded.domain) == (
        "project-A",
        "client-A",
        "banking",
    )
    reopened.close()


def test_workflow_injects_only_relevant_terms_and_persists_v2_provenance(tmp_path) -> None:
    provider = MockProvider("term_obey")
    workflow = _workflow(tmp_path / "runtime", provider)
    SQLiteTermRepository(workflow.store).save_all(
        (
            _term("project", "ОКУ", "ECL", TermScope.PROJECT, scope_id="project-A"),
            _term("other-project", "ОКУ", "other", TermScope.PROJECT, scope_id="project-B"),
            _term("client", "Банк", "Bank", TermScope.CLIENT, scope_id="client-A"),
            _term("global", "МСФО", "IFRS", TermScope.GLOBAL),
            _term("unrelated", "ипотека", "mortgage", TermScope.GLOBAL),
            _term("candidate", "ОКУ", "candidate", TermScope.GLOBAL, status=TermStatus.CANDIDATE),
        )
    )
    source = _source(tmp_path / "source.mqxliff")
    job_id = workflow.create_job(
        workflow.register_source(source), project_id="project-A", client_id="client-A"
    )
    workflow.extract_job(job_id)
    batch = workflow.plan_batches(job_id)[0]
    assert batch["prompt_revision"] == "translation_prompt_v2_terminology"
    assert json.loads(batch["effective_term_ids_json"]) == ["client", "global", "project"]
    original_execution = batch["execution_fingerprint"]
    assert workflow.process_batched_job(job_id) == 1
    request = provider.requests[0]
    assert request.prompt_revision == "translation_prompt_v2_terminology"
    assert {term.term_id for term in request.required_terms} == {"project", "client", "global"}
    workflow.close()

    restarted = _workflow(tmp_path / "runtime", provider)
    assert restarted.plan_batches(job_id)[0]["execution_fingerprint"] == original_execution
    assert restarted.process_batched_job(job_id) == 0
    assert len(provider.invocations) == 1
    restarted.close()


def test_effective_change_invalidates_plan_but_irrelevant_candidate_and_shadowed_do_not(
    tmp_path,
) -> None:
    provider = MockProvider("identity")
    workflow = _workflow(tmp_path / "runtime", provider)
    repository = SQLiteTermRepository(workflow.store)
    repository.save_all(
        (
            _term("project", "ОКУ", "ECL", TermScope.PROJECT, scope_id="project-A"),
            _term("global-shadowed", "ОКУ", "global", TermScope.GLOBAL),
        )
    )
    source = _source(tmp_path / "source.mqxliff", ("ОКУ",))
    job_id = workflow.create_job(workflow.register_source(source), project_id="project-A")
    workflow.extract_job(job_id)
    fingerprint = workflow.plan_batches(job_id)[0]["execution_fingerprint"]
    repository.save_all(
        (
            _term("unrelated", "ипотека", "mortgage", TermScope.GLOBAL),
            _term("candidate", "ОКУ", "candidate", TermScope.GLOBAL, status=TermStatus.CANDIDATE),
            _term("global-shadowed", "ОКУ", "changed global", TermScope.GLOBAL),
        )
    )
    assert workflow.plan_batches(job_id)[0]["execution_fingerprint"] == fingerprint
    repository.save_all(
        (
            _term(
                "project", "ОКУ", "expected credit losses", TermScope.PROJECT, scope_id="project-A"
            ),
        )
    )
    with pytest.raises(InvalidStateTransition, match="execution inputs changed"):
        workflow.plan_batches(job_id)
    with pytest.raises(TerminologyConflictError, match="changed since"):
        workflow.process_batched_job(job_id)
    assert not provider.invocations
    workflow.close()


def test_same_scope_conflict_blocks_only_matching_project(tmp_path) -> None:
    provider = MockProvider("identity")
    workflow = _workflow(tmp_path / "runtime", provider)
    SQLiteTermRepository(workflow.store).save_all(
        (
            _term("a", "ОКУ", "ECL", TermScope.PROJECT, scope_id="project-A"),
            _term("b", "ОКУ", "expected losses", TermScope.PROJECT, scope_id="project-A"),
        )
    )
    source = _source(tmp_path / "source.mqxliff", ("ОКУ",))
    blocked = workflow.create_job(workflow.register_source(source), project_id="project-A")
    workflow.extract_job(blocked)
    with pytest.raises(TerminologyConflictError, match="a,b"):
        workflow.plan_batches(blocked)
    assert not provider.invocations
    unaffected = workflow.create_job(workflow.register_source(source), project_id="project-B")
    workflow.extract_job(unaffected)
    assert workflow.plan_batches(unaffected)
    workflow.close()
