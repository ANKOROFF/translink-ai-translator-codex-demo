from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from translink.mvp.conversations import ConversationRepository
from translink.mvp.documents import CsvAdapter, DocxAdapter, XlsxAdapter
from translink.mvp.service import MvpJobService
from translink.mvp.tasks import TaskInterpreter
from translink.mvp.workspace import MvpWorkspace
from translink.providers import MockProvider, ModelRouter, Route
from translink.terminology import SQLiteTermRepository, TermEntry, TermScope, TermStatus


def _service(root: Path, provider: MockProvider) -> MvpJobService:
    return MvpJobService(
        MvpWorkspace.initialize(root),
        ModelRouter({"bulk_translation": Route("bulk_translation", "mock-v1", provider)}),
    )


def test_first_run_workspace_task_history_and_text_delivery(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    assert all(
        path.is_dir()
        for path in (workspace.input, workspace.output, workspace.data, workspace.logs)
    )
    source = workspace.input / "report.txt"
    source.write_text("Кредитный риск\n-\n12 994 215\n", encoding="utf-8")
    provider = MockProvider("marker")
    service = _service(workspace.root, provider)
    task = TaskInterpreter().interpret("Переведи с русского на английский", (source.name,))
    job_id = service.create_job(task, source)
    status = service.run(job_id)
    assert status.state == "COMPLETED"
    assert len(provider.requests) == 1
    assert (workspace.output / "report_job_glossary.xlsx").is_file()
    assert (
        (workspace.output / "report_RU-EN_translated.txt")
        .read_text(encoding="utf-8")
        .startswith("[MOCK]")
    )
    service.close()


def test_docx_xlsx_and_csv_adapters_preserve_supported_structure(tmp_path) -> None:
    docx_path = tmp_path / "input.docx"
    word = Document()
    word.add_paragraph("Привет мир")
    word.add_table(rows=1, cols=1).cell(0, 0).text = "Кредитный риск"
    word.save(docx_path)
    docx = DocxAdapter().extract(docx_path)
    output_docx = tmp_path / "output.docx"
    DocxAdapter().render(
        docx, {unit.unit_id: f"EN {unit.source}" for unit in docx.units}, output_docx
    )
    assert "EN Привет" in Document(output_docx).paragraphs[0].text

    book = Workbook()
    sheet = book.active
    sheet["A1"] = "Текст"
    sheet["B1"] = "=SUM(1,2)"
    xlsx_path = tmp_path / "input.xlsx"
    book.save(xlsx_path)
    xlsx = XlsxAdapter().extract(xlsx_path)
    output_xlsx = tmp_path / "output.xlsx"
    XlsxAdapter().render(xlsx, {"Sheet!A1": "Text"}, output_xlsx)
    rendered = load_workbook(output_xlsx, data_only=False)
    assert rendered["Sheet"]["A1"].value == "Text"
    assert rendered["Sheet"]["B1"].value == "=SUM(1,2)"

    csv_path = tmp_path / "input.csv"
    csv_path.write_text("text;number\nПривет;10\n", encoding="utf-8")
    csv_document = CsvAdapter().extract(csv_path)
    output_csv = tmp_path / "output.csv"
    CsvAdapter().render(csv_document, {"cell:2:1": "Hello"}, output_csv)
    assert "Hello;10" in output_csv.read_text(encoding="utf-8")


def test_template_requires_explicit_mapping(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    source = workspace.input / "source.txt"
    source.write_text("Привет мир", encoding="utf-8")
    template = workspace.input / "template.docx"
    document = Document()
    document.add_paragraph("{{content}}")
    document.save(template)
    service = _service(workspace.root, MockProvider("marker"))
    task = TaskInterpreter().interpret(
        "Переведи с русского на английский по шаблону", (source.name, template.name)
    )
    job_id = service.create_job(task, source, template=template)
    status = service.run(job_id)
    assert status.state == "COMPLETED"
    assert "[MOCK]" in Document(service.output_path(job_id)).paragraphs[0].text
    service.close()


def test_conversation_history_survives_fresh_runtime(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    first = _service(workspace.root, MockProvider())
    conversation = ConversationRepository(first.store).create("Demo Client")
    ConversationRepository(first.store).add_message(
        conversation.conversation_id, "user", "Перевести отчёт"
    )
    first.close()
    second = _service(workspace.root, MockProvider())
    assert ConversationRepository(second.store).list()[0].title == "Demo Client"
    assert (
        ConversationRepository(second.store).messages(conversation.conversation_id)[0]["content"]
        == "Перевести отчёт"
    )
    second.close()


def test_mqxliff_uses_existing_lossless_provider_workflow(tmp_path, basic_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    source = workspace.input / "sample.mqxliff"
    source.write_bytes(basic_path.read_bytes())
    service = _service(workspace.root, MockProvider("identity"))
    task = TaskInterpreter().interpret("Переведи CAT файл", (source.name,))
    job_id = service.create_job(task, source)
    assert service.run(job_id).state == "COMPLETED"
    assert service.output_path(job_id).suffix == ".mqxliff"
    service.close()


def test_mqxliff_review_edit_creates_durable_target_and_output(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    fixture = Path(__file__).parent / "fixtures" / "mqxliff" / "review.mqxliff"
    source = workspace.input / "review.mqxliff"
    source.write_bytes(fixture.read_bytes())
    provider = MockProvider("numeric_mutated")
    service = _service(workspace.root, provider)
    task = TaskInterpreter().interpret("Переведи CAT файл", (source.name,))
    job_id = service.create_job(task, source)
    assert service.run(job_id).state == "REVIEW_REQUIRED"
    item = service.review_items(job_id)[0]
    assert item.source == "Сумма 15 709"
    assert service.edit_review(item.review_item_id, "Amount 15,709").state == "COMPLETED"
    output = service.output_path(job_id)
    assert output is not None and "Amount 15,709" in output.read_text(encoding="utf-8")
    service.close()


def test_review_edit_persists_revalidates_and_finalizes_after_restart(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    source = workspace.input / "numbers.txt"
    source.write_text("Сумма 15 709", encoding="utf-8")
    provider = MockProvider("numeric_mutated")
    service = _service(workspace.root, provider)
    task = TaskInterpreter().interpret("Переведи с русского на английский", (source.name,))
    job_id = service.create_job(task, source)
    assert service.run(job_id).state == "REVIEW_REQUIRED"
    item = service.review_items(job_id)[0]
    assert item.findings[0][0] == "NUM-001 VALUE_MISSING"
    service.close()

    restarted = _service(workspace.root, provider)
    persisted = restarted.review_items(job_id)
    assert len(persisted) == 1
    assert persisted[0].source == "Сумма 15 709"
    with pytest.raises(ValueError):
        restarted.edit_review(persisted[0].review_item_id, "Amount 15,790")
    status = restarted.edit_review(persisted[0].review_item_id, "Amount 15,709")
    assert status.state == "COMPLETED"
    assert not restarted.store.review_items(job_id)
    assert (workspace.output / "numbers_RU-EN_translated.txt").is_file()
    restarted.close()


def test_review_accept_and_selected_retry_do_not_retranslate_resolved_unit(tmp_path) -> None:
    workspace = MvpWorkspace.initialize(tmp_path / "runtime")
    source = workspace.input / "terms.txt"
    source.write_text("ОКУ\nОбычный текст", encoding="utf-8")
    provider = MockProvider("term_violation")
    service = _service(workspace.root, provider)
    term = TermEntry("ecl", "ru", "en", "ОКУ", "ECL", TermScope.GLOBAL, status=TermStatus.APPROVED)
    SQLiteTermRepository(service.store).save_all((term,))
    task = TaskInterpreter().interpret("Переведи с русского на английский", (source.name,))
    job_id = service.create_job(task, source)
    assert service.run(job_id).state == "REVIEW_REQUIRED"
    item = service.review_items(job_id)[0]
    assert item.can_accept
    assert service.accept_review(item.review_item_id).state == "COMPLETED"
    assert len(provider.requests) == 2
    assert all(segment.unit_id != item.unit_id for segment in provider.requests[1].segments)
    service.close()

    retry_source = workspace.input / "retry.txt"
    retry_source.write_text("Сумма 15 709", encoding="utf-8")
    retry_provider = MockProvider("numeric_mutated")
    retry_service = _service(workspace.root, retry_provider)
    retry_job = retry_service.create_job(task, retry_source)
    assert retry_service.run(retry_job).state == "REVIEW_REQUIRED"
    retry_item = retry_service.review_items(retry_job)[0]
    retry_provider.mode = "numeric_locale"
    assert retry_service.retry_review(retry_item.review_item_id).state == "COMPLETED"
    assert len(retry_provider.requests) == 2
    assert len(retry_service.store.attempts(retry_job)) == 2
    retry_service.close()
