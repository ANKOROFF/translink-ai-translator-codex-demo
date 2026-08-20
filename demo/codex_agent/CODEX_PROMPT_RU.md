Открой репозиторий `Translink AI Translator` и обработай задачу из
`input/<job_id>/`.

Сначала проинвентаризируй файлы и определи их роли: `SOURCE`, `TEMPLATE`,
`GLOSSARY`, `REFERENCE_TRANSLATION`, `STYLE_GUIDE` или
`SUPPORTING_REFERENCE`.

Дальше выполни перевод в режиме `Codex Agent`:

1. иди последовательно, файл за файлом или батч за батчем;
2. используй существующий engine репозитория, batching, glossary, QA,
   persistence и resume;
3. если отдельного шаблона нет, максимально сохраняй оформление исходника;
4. недостающую терминологию ищи только в официальных первичных источниках;
5. после каждого перевода собирай rich `job_glossary.xlsx` с core sheets:
   - `Glossary`
   - `Occurrences`
   - `Abbreviations`
   - `File_Manifest`
   - `Coverage`
   - `Candidate_Audit`
   - `Validation_Sources`
   - `Needs_Review`
   - `QA_Report`
6. веди glossary по политике recall-first: аббревиатуры, defined terms,
   title/header/table-label terms и важные multi-word terms не должны теряться;
7. не утверждай новые термины автоматически;
8. не трогай работающие переводные ядра без необходимости;
9. складывай временное состояние в `work/<job_id>/`, а финальные результаты в
   `output/<job_id>/`.

На выходе должны быть:

- переведённый документ или набор документов;
- `job_glossary.xlsx`;
- `review_notes.md` только если остаются реальные нерешённые вопросы.

Если работа уже была начата, продолжи её от текущего состояния, а не запускай
перевод заново.
