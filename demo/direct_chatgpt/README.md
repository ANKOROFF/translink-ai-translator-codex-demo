# Direct ChatGPT demo

Эта папка показывает минимальный переносимый набор для сценария `Direct ChatGPT`.

Содержимое:

- `demo_source_ru.docx` — безопасный пример исходного документа;
- `demo_template_en.docx` — безопасный пример отдельного шаблона;
- `demo_glossary.xlsx` — безопасный пример входного глоссария;
- `CHAT_PROMPT_RU.md` — готовый текст для чата.

Для показа оператор прикладывает:

1. корневой `TRANSLINK_RULES.md`;
2. `demo_source_ru.docx`;
3. при необходимости `demo_template_en.docx`;
4. при необходимости `demo_glossary.xlsx`.

Ожидаемый результат:

- переведённый документ;
- rich `job_glossary.xlsx`;
- `review_notes.md` только если реально нужны решения человека.

Проверьте, что glossary включает не только master list, но и сокращения,
контексты и review items. Если LLM не может надёжно вернуть такой результат,
переключайте задачу в `Codex Agent`.
