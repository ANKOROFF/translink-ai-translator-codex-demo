from __future__ import annotations

from html import escape
from pathlib import Path

import pytest
from openpyxl import load_workbook

from translink.core.errors import InvalidStateTransition, TerminologyConflictError
from translink.job_glossary import (
    ApprovalDestination,
    CandidateExtractionConfig,
    JobGlossaryExtractor,
    JobGlossaryRepository,
    JobGlossaryService,
    JobGlossarySource,
    JobTermOrigin,
    MockGlossaryProposalProvider,
    SourceGlossaryUnit,
    validate_private_glossary_smoke_gate,
)
from translink.providers import MockProvider, ModelRouter
from translink.providers.contract import Route
from translink.terminology import (
    SQLiteTermRepository,
    TermEntry,
    TermScope,
    TermStatus,
    export_customer_template_xlsx,
    export_xlsx,
    import_xlsx,
)
from translink.translation.batching import BatchPlanner, BatchPlannerConfig
from translink.translation.mock import MockTranslator
from translink.workflows import MQXLIFFProviderJobWorkflow
from translink.workflows.mqxliff_job import MQXLIFFJobWorkflow


def _mqxliff(path: Path, texts: tuple[str, ...]) -> Path:
    units = "".join(
        f'<trans-unit id="u{i}" mq:segmentguid="g{i}"><source>{escape(text)}</source>'
        f"<target>{escape(text)}</target></trans-unit>"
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


def _workflow(root: Path) -> MQXLIFFJobWorkflow:
    return MQXLIFFJobWorkflow(root, MockTranslator("identity"))


def _provider_workflow(root: Path, provider: MockProvider) -> MQXLIFFProviderJobWorkflow:
    return MQXLIFFProviderJobWorkflow(
        root,
        ModelRouter(
            {
                "bulk_translation": Route("bulk_translation", "bulk-v1", provider),
                "hard_retry": Route("hard_retry", "hard-v1", provider),
            }
        ),
        BatchPlanner(BatchPlannerConfig(max_units=20)),
    )


def _approved(
    term_id: str,
    source: str,
    target: str,
    scope: TermScope = TermScope.GLOBAL,
    scope_id: str | None = None,
) -> TermEntry:
    return TermEntry(
        term_id,
        "ru",
        "en",
        source,
        target,
        scope,
        status=TermStatus.APPROVED,
        scope_id=scope_id,
    )


def test_every_job_gets_durable_glossary_and_approved_term_dominates_extraction(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    SQLiteTermRepository(workflow.store).save_all((_approved("ecl", "ОКУ", "ECL"),))
    source = _mqxliff(
        tmp_path / "source.mqxliff",
        (
            "ОКУ модель кредитного риска применяется.",
            "ОКУ модель кредитного риска рассчитывается.",
            "ОКУ модель кредитного риска проверяется.",
            "ОРНЗ 22006014805 и в на.",
        ),
    )
    job_id = workflow.create_job(workflow.register_source(source))
    empty = JobGlossaryRepository(workflow.store).summary(job_id)
    assert empty.total_entries == 0 and empty.revision == 0

    assert workflow.extract_job(job_id) == 4
    repository = JobGlossaryRepository(workflow.store)
    entries = repository.entries(job_id)
    ecl = next(term for term in entries if term.termbase_term_id == "ecl")
    assert (ecl.status, ecl.origin, ecl.target_term, ecl.occurrence_count) == (
        TermStatus.APPROVED,
        JobTermOrigin.TERMBASE_APPROVED,
        "ECL",
        3,
    )
    assert not any("22006014805" in term.source_term for term in entries)
    assert not any(term.source_term.casefold() in {"и", "в", "на"} for term in entries)
    assert any(term.origin is JobTermOrigin.AUTO_EXTRACTED for term in entries)
    assert repository.artifact_id(job_id) is not None
    glossary_artifact = workflow.store.get_artifact(repository.artifact_id(job_id))
    assert glossary_artifact.original_filename == "job_glossary.xlsx"
    workflow.close()

    reopened = _workflow(tmp_path / "runtime")
    before = JobGlossaryRepository(reopened.store).summary(job_id)
    assert reopened.extract_job(job_id) == 4
    after = JobGlossaryRepository(reopened.store).summary(job_id)
    assert (after.total_entries, after.revision, after.fingerprint) == (
        before.total_entries,
        before.revision,
        before.fingerprint,
    )
    reopened.close()


def test_supplied_glossary_merge_preserves_conflict_instead_of_overwriting(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    SQLiteTermRepository(workflow.store).save_all((_approved("bank", "Банк", "Bank"),))
    supplied = tmp_path / "provided.xlsx"
    export_xlsx(supplied, (_approved("provided", "Банк", "Financial institution"),))
    source = _mqxliff(tmp_path / "source.mqxliff", ("Банк работает.",))
    job_id = workflow.create_job(workflow.register_source(source))
    workflow.extract_job(job_id, supplied)
    repository = JobGlossaryRepository(workflow.store)
    assert {term.origin for term in repository.entries(job_id)} == {
        JobTermOrigin.TERMBASE_APPROVED,
        JobTermOrigin.USER_GLOSSARY,
    }
    assert {finding.code for finding in repository.findings(job_id)} == {
        "JOB_TERM_APPROVED_CONFLICT"
    }
    with pytest.raises(TerminologyConflictError):
        repository.mandatory_entries(job_id)
    workflow.close()


def test_supplied_glossary_for_another_scope_is_review_conflict(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    supplied = tmp_path / "provided.xlsx"
    export_xlsx(
        supplied,
        (_approved("other-project", "ОКУ", "ECL", TermScope.PROJECT, "project-B"),),
    )
    source = _mqxliff(tmp_path / "source.mqxliff", ("ОКУ применяется.",))
    job_id = workflow.create_job(workflow.register_source(source), project_id="project-A")
    workflow.extract_job(job_id, supplied)
    repository = JobGlossaryRepository(workflow.store)
    assert "JOB_TERM_SCOPE_CONFLICT" in {finding.code for finding in repository.findings(job_id)}
    with pytest.raises(TerminologyConflictError):
        repository.mandatory_entries(job_id)
    workflow.close()


def test_mock_proposal_stays_candidate_then_job_only_approval_changes_mandatory_only(
    tmp_path,
) -> None:
    workflow = _workflow(tmp_path / "runtime")
    source = _mqxliff(
        tmp_path / "source.mqxliff",
        ("модель кредитного риска", "модель кредитного риска", "модель кредитного риска"),
    )
    job_id = workflow.create_job(workflow.register_source(source), project_id="project-A")
    workflow.extract_job(job_id)
    service = JobGlossaryService(workflow.store, workflow.artifacts)
    repository = service.repository
    candidate = next(term for term in repository.entries(job_id) if not term.target_term)
    original = repository.summary(job_id)
    provider = MockGlossaryProposalProvider({candidate.source_term: "credit risk model"})
    assert service.propose(job_id, provider) >= 1
    proposed = repository.get(candidate.job_term_id)
    after_proposal = repository.summary(job_id)
    assert proposed.status is TermStatus.CANDIDATE
    assert proposed.origin is JobTermOrigin.AUTO_PROPOSED
    assert after_proposal.fingerprint != original.fingerprint
    assert after_proposal.mandatory_fingerprint == original.mandatory_fingerprint

    service.approve(candidate.job_term_id)
    approved = repository.get(candidate.job_term_id)
    after_approval = repository.summary(job_id)
    assert approved.status is TermStatus.APPROVED
    assert approved.scope == ApprovalDestination.JOB_ONLY
    assert after_approval.mandatory_fingerprint != original.mandatory_fingerprint
    assert SQLiteTermRepository(workflow.store).entries() == ()
    assert repository.mandatory_entries(job_id)[0].approved_target == "credit risk model"
    workflow.close()


def test_review_xlsx_round_trip_and_explicit_shared_promotion(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    source = _mqxliff(tmp_path / "source.mqxliff", ("кредитный риск",) * 3)
    job_id = workflow.create_job(
        workflow.register_source(source), project_id="project-A", client_id="client-A"
    )
    workflow.extract_job(job_id)
    service = JobGlossaryService(workflow.store, workflow.artifacts)
    candidate = next(term for term in service.repository.entries(job_id) if not term.target_term)
    workbook_path = tmp_path / "job_glossary.xlsx"
    service.export_xlsx(job_id, workbook_path)
    workbook = load_workbook(workbook_path)
    sheet = workbook.active
    headers = {cell.value: cell.column for cell in sheet[1]}
    row = next(
        row
        for row in range(2, sheet.max_row + 1)
        if sheet.cell(row, headers["term_id"]).value == candidate.job_term_id
    )
    sheet.cell(row, headers["target_term"], "credit risk")
    sheet.cell(row, headers["status"], "APPROVED")
    workbook.save(workbook_path)
    service.import_reviewed_xlsx(job_id, workbook_path)
    assert service.repository.get(candidate.job_term_id).status is TermStatus.APPROVED
    assert SQLiteTermRepository(workflow.store).entries() == ()

    service.approve(candidate.job_term_id, ApprovalDestination.PROJECT)
    promoted = SQLiteTermRepository(workflow.store).entries()
    assert len(promoted) == 1
    assert (promoted[0].scope, promoted[0].scope_id) == (TermScope.PROJECT, "project-A")
    workflow.close()


def test_reject_edit_manual_and_invalid_global_pollution_controls(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    source = _mqxliff(tmp_path / "source.mqxliff", ("риск ликвидности",) * 3)
    job_id = workflow.create_job(workflow.register_source(source))
    workflow.extract_job(job_id)
    service = JobGlossaryService(workflow.store)
    term = next(value for value in service.repository.entries(job_id) if not value.target_term)
    service.edit(term.job_term_id, "liquidity risk")
    service.reject(term.job_term_id)
    assert service.repository.get(term.job_term_id).status is TermStatus.REJECTED
    manual = service.add_manual(job_id, "ручной термин", "manual term")
    service.approve(manual)
    assert service.repository.get(manual).scope == ApprovalDestination.JOB_ONLY
    with pytest.raises(ValueError, match="project identity"):
        service.approve(manual, ApprovalDestination.PROJECT)
    service.approve(manual, ApprovalDestination.GLOBAL)
    assert SQLiteTermRepository(workflow.store).entries()[0].scope is TermScope.GLOBAL
    workflow.close()


def test_customer_glossary_template_round_trip_imports_simple_schema(tmp_path) -> None:
    template = tmp_path / "customer_glossary_input_template.xlsx"
    export_customer_template_xlsx(template)
    workbook = load_workbook(template)
    sheet = workbook["Customer Glossary"]
    sheet.append(("кредитный риск", "credit risk", "ru", "en", "APPROVED", "IFRS 9", "", "glossary"))
    workbook.save(template)

    entries, findings = import_xlsx(template)
    assert not findings
    assert any(entry.source_term == "кредитный риск" for entry in entries)
    imported = next(entry for entry in entries if entry.source_term == "кредитный риск")
    assert imported.scope is TermScope.GLOBAL
    assert imported.status is TermStatus.APPROVED


def test_job_glossary_export_contains_language_and_review_sheets(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    source = _mqxliff(tmp_path / "source.mqxliff", ("ОКУ применяется.", "ОКУ применяется.", "ОКУ применяется."))
    job_id = workflow.create_job(workflow.register_source(source))
    workflow.extract_job(job_id)
    service = JobGlossaryService(workflow.store, workflow.artifacts)
    workbook_path = tmp_path / "job_glossary.xlsx"
    service.export_xlsx(job_id, workbook_path)
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    assert "Job Glossary" in workbook.sheetnames
    assert "Glossary EN" in workbook.sheetnames
    assert "Review Findings" in workbook.sheetnames
    workflow.close()


def test_multi_file_candidate_occurrences_are_aggregated_with_provenance(tmp_path) -> None:
    workflow = _workflow(tmp_path / "runtime")
    first = _mqxliff(tmp_path / "first.mqxliff", ("кредитный риск",))
    second = _mqxliff(tmp_path / "second.mqxliff", ("кредитный риск", "кредитный риск"))
    first_id = workflow.register_source(first)
    second_id = workflow.register_source(second)
    job_id = workflow.create_job(first_id)
    service = JobGlossaryService(
        workflow.store,
        workflow.artifacts,
        JobGlossaryExtractor(CandidateExtractionConfig(minimum_occurrences=3)),
    )
    service.prepare(
        job_id,
        (
            JobGlossarySource(
                first_id, "first.mqxliff", (SourceGlossaryUnit("u1", "кредитный риск"),)
            ),
            JobGlossarySource(
                second_id,
                "second.mqxliff",
                (
                    SourceGlossaryUnit("u1", "кредитный риск"),
                    SourceGlossaryUnit("u2", "кредитный риск"),
                ),
            ),
        ),
    )
    term = next(
        value
        for value in service.repository.entries(job_id)
        if value.source_term == "кредитный риск"
    )
    summary = service.repository.summary(job_id)
    assert term.occurrence_count == 3
    assert summary.source_files == ("first.mqxliff", "second.mqxliff")
    revision = summary.revision
    service.reject(term.job_term_id)
    service.prepare(
        job_id,
        (
            JobGlossarySource(
                first_id, "first.mqxliff", (SourceGlossaryUnit("u1", "кредитный риск"),)
            ),
            JobGlossarySource(
                second_id,
                "second.mqxliff",
                (
                    SourceGlossaryUnit("u1", "кредитный риск"),
                    SourceGlossaryUnit("u2", "кредитный риск"),
                ),
            ),
        ),
    )
    assert service.repository.get(term.job_term_id).status is TermStatus.REJECTED
    assert service.repository.summary(job_id).revision >= revision + 1
    workflow.close()


def test_candidate_changes_do_not_invalidate_batch_but_job_approval_does_and_is_injected(
    tmp_path,
) -> None:
    provider = MockProvider("term_obey")
    workflow = _provider_workflow(tmp_path / "runtime", provider)
    source = _mqxliff(tmp_path / "source.mqxliff", ("кредитный риск",) * 3)
    job_id = workflow.create_job(workflow.register_source(source))
    workflow.extract_job(job_id)
    service = JobGlossaryService(workflow.store, workflow.artifacts)
    candidate = next(term for term in service.repository.entries(job_id) if not term.target_term)
    first = workflow.plan_batches(job_id)[0]["execution_fingerprint"]
    service.edit(candidate.job_term_id, "credit risk")
    assert workflow.plan_batches(job_id)[0]["execution_fingerprint"] == first
    service.approve(candidate.job_term_id)
    with pytest.raises(InvalidStateTransition, match="execution inputs changed"):
        workflow.plan_batches(job_id)
    workflow.close()

    second_provider = MockProvider("term_obey")
    second = _provider_workflow(tmp_path / "second-runtime", second_provider)
    second_source = _mqxliff(tmp_path / "second-source.mqxliff", ("кредитный риск",) * 3)
    second_job = second.create_job(second.register_source(second_source))
    second.extract_job(second_job)
    second_service = JobGlossaryService(second.store, second.artifacts)
    second_candidate = next(
        term for term in second_service.repository.entries(second_job) if not term.target_term
    )
    second_service.edit(second_candidate.job_term_id, "credit risk")
    second_service.approve(second_candidate.job_term_id)
    assert second.process_batched_job(second_job) == 1
    assert {(term.source, term.target) for term in second_provider.requests[0].required_terms} == {
        ("кредитный риск", "credit risk")
    }
    second.close()


def test_extractor_is_deterministic_bounded_and_preserves_full_occurrence_count() -> None:
    source = JobGlossarySource(
        "artifact",
        "source.mqxliff",
        tuple(
            SourceGlossaryUnit(f"u{index}", "модель кредитного риска и ОКУ") for index in range(12)
        ),
    )
    extractor = JobGlossaryExtractor(
        CandidateExtractionConfig(
            minimum_occurrences=2,
            maximum_candidates=2,
            maximum_contexts=1,
        )
    )
    first = extractor.extract((source,))
    assert first == extractor.extract((source,))
    assert len(first) == 2
    assert all(candidate.occurrence_count == 12 for candidate in first)
    assert all(sum(item.count for item in candidate.occurrences) == 12 for candidate in first)
    with pytest.raises(PermissionError):
        validate_private_glossary_smoke_gate(10, {})
    validate_private_glossary_smoke_gate(
        10, {"ALLOW_PRIVATE_GLOSSARY_SMOKE": "1", "PROXYAPI_API_KEY": "not-used"}
    )
    with pytest.raises(ValueError, match="1..20"):
        validate_private_glossary_smoke_gate(
            21, {"ALLOW_PRIVATE_GLOSSARY_SMOKE": "1", "PROXYAPI_API_KEY": "not-used"}
        )
