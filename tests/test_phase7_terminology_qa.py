from translink.terminology import (
    TermBase,
    TermEntry,
    TermScope,
    TermStatus,
    terminology_fingerprint,
)
from translink.translation.production_qa import (
    Severity,
    dates_equivalent,
    is_pass_through,
    numbers_equivalent,
    protect_literals,
    restore_literals,
    terminology_findings,
)


def _term(term_id: str, source: str, target: str, scope: TermScope) -> TermEntry:
    return TermEntry(term_id, "ru", "en", source, target, scope, status=TermStatus.APPROVED)


def test_approved_only_scope_longest_matching_and_conflicts() -> None:
    terms = TermBase(
        (
            _term("global", "кредит", "credit", TermScope.GLOBAL),
            _term("project", "кредитный риск", "credit risk", TermScope.PROJECT),
            TermEntry("candidate", "ru", "en", "банк", "bank", TermScope.GLOBAL),
            _term("conflict-a", "ставка", "rate", TermScope.CLIENT),
            _term("conflict-b", "ставка", "interest", TermScope.CLIENT),
        )
    )
    matches = terms.resolve(
        "Кредитный риск и ставка",
        "ru",
        "en",
        (TermScope.PROJECT, TermScope.CLIENT, TermScope.GLOBAL),
    )
    assert [match.term.term_id for match in matches] == ["project"]
    assert terms.conflicts("ru", "en", TermScope.CLIENT) == ("ставка",)
    assert terminology_fingerprint(matches) != terminology_fingerprint(())


def test_literals_numbers_dates_passthrough_and_term_qa() -> None:
    masked, literals = protect_literals("ОРНЗ 22006014805 № 213-И")
    assert masked == "[[TL_LITERAL:1]] [[TL_LITERAL:2]]"
    restored, findings = restore_literals(masked, literals)
    assert restored == "ОРНЗ 22006014805 № 213-И" and not findings
    _, findings = restore_literals("[[TL_LITERAL:1]]", literals)
    assert findings[0].severity is Severity.BLOCKING
    assert numbers_equivalent("15 709; 100; 100", "15,709; 100; 100")
    assert not numbers_equivalent("15 709", "15,790")
    assert dates_equivalent("12 июля 2024 г.", "July 12, 2024")
    assert not dates_equivalent("12 июля 2024 г.", "July 13, 2024")
    assert is_pass_through("12 994 215") and is_pass_through("-") and not is_pass_through("С.")
    match = TermBase((_term("ecl", "ОКУ", "ECL", TermScope.GLOBAL),)).resolve(
        "ОКУ", "ru", "en", (TermScope.GLOBAL,)
    )
    assert terminology_findings("expected loss", match)[0].code == "TERM-001 REQUIRED_MISSING"
