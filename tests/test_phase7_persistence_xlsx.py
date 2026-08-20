import pytest

from translink.persistence import LocalExecutionStore
from translink.terminology import (
    SQLiteTermRepository,
    TermBase,
    TermEntry,
    TermScope,
    TermStatus,
    export_xlsx,
    import_xlsx,
    persist_xlsx_import,
)


def test_sqlite_and_xlsx_round_trip(tmp_path) -> None:
    entries = (
        TermEntry(
            "p",
            "ru",
            "en",
            "ОКУ",
            "ECL",
            TermScope.PROJECT,
            status=TermStatus.APPROVED,
            scope_id="project",
        ),
        TermEntry("c", "ru", "en", "резерв", "provision", TermScope.GLOBAL),
    )
    workbook = tmp_path / "terms.xlsx"
    export_xlsx(workbook, entries)
    imported, findings = import_xlsx(workbook)
    assert not findings and tuple(sorted(imported, key=lambda entry: entry.term_id)) == tuple(
        sorted(entries, key=lambda entry: entry.term_id)
    )
    store = LocalExecutionStore(tmp_path / "runtime")
    repository = SQLiteTermRepository(store)
    repository.save_all(imported)
    loaded = repository.entries()
    assert (
        TermBase(loaded)
        .resolve("ОКУ", "ru", "en", (TermScope.PROJECT, TermScope.GLOBAL))[0]
        .term.approved_target
        == "ECL"
    )
    store.close()


def test_xlsx_rejects_approved_empty_target(tmp_path) -> None:
    from openpyxl import Workbook

    from translink.terminology import XLSX_COLUMNS

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(XLSX_COLUMNS)
    sheet.append(
        ("bad", "ОКУ", "", "ru", "en", "PROJECT", "p", "", "APPROVED", "INSENSITIVE", "EXACT", "")
    )
    path = tmp_path / "bad.xlsx"
    workbook.save(path)
    entries, findings = import_xlsx(path)
    assert not entries and findings


def test_xlsx_validation_precedes_atomic_persistence(tmp_path) -> None:
    from openpyxl import Workbook

    from translink.terminology import XLSX_COLUMNS

    store = LocalExecutionStore(tmp_path / "runtime")
    repository = SQLiteTermRepository(store)
    repository.save_all(
        (
            TermEntry(
                "existing",
                "ru",
                "en",
                "банк",
                "bank",
                TermScope.GLOBAL,
                status=TermStatus.APPROVED,
            ),
        )
    )
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(XLSX_COLUMNS)
    sheet.append(
        (
            "valid",
            "ОКУ",
            "ECL",
            "ru",
            "en",
            "PROJECT",
            "p",
            "",
            "APPROVED",
            "INSENSITIVE",
            "EXACT",
            "",
        )
    )
    sheet.append(
        ("invalid", "", "bad", "ru", "en", "GLOBAL", "", "", "APPROVED", "INSENSITIVE", "EXACT", "")
    )
    path = tmp_path / "atomic.xlsx"
    workbook.save(path)
    _, findings = persist_xlsx_import(repository, path)
    assert findings
    assert [entry.term_id for entry in repository.entries()] == ["existing"]
    store.close()


def test_repository_prevalidates_all_entries_before_transaction(tmp_path) -> None:
    store = LocalExecutionStore(tmp_path / "runtime")
    repository = SQLiteTermRepository(store)
    valid = TermEntry(
        "valid", "ru", "en", "банк", "bank", TermScope.GLOBAL, status=TermStatus.APPROVED
    )
    invalid = TermEntry(
        "invalid", "ru", "en", "", "bad", TermScope.GLOBAL, status=TermStatus.APPROVED
    )
    with pytest.raises(ValueError, match="source term"):
        repository.save_all((valid, invalid))
    assert repository.entries() == ()
    store.close()
