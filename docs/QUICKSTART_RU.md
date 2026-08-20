# Быстрый старт

Для операторского демо в репозитории есть два сценария:

1. `Direct ChatGPT`
   - Откройте [DEMO_README_RU.md](../DEMO_README_RU.md) и [prompts/case1_browser_universal.md](../prompts/case1_browser_universal.md).
   - Возьмите материалы из `demo/direct_chatgpt/`.
   - Прикрепите в ChatGPT `TRANSLINK_RULES.md`, универсальный browser-only prompt, исходный документ и, если нужно, шаблон и глоссарий.
   - Ожидаемый результат: переведённый документ + rich `job_glossary.xlsx`.

2. `Codex Agent`
   - Откройте этот репозиторий в Codex.
   - Сначала отправьте [prompts/case2_install_ru.md](../prompts/case2_install_ru.md).
   - Затем положите реальные файлы задачи в `input/<job_id>/` или пришлите их в чат.
   - После этого отправьте [prompts/case2_run_ru.md](../prompts/case2_run_ru.md).
   - Ожидаемый результат: финальные файлы в `output/<job_id>/`, включая rich `job_glossary.xlsx`.

Для переводчиков и операторов дополнительно подготовлен
[TRANSLATOR_PLAYBOOK_RU.md](./TRANSLATOR_PLAYBOOK_RU.md).

Этот quickstart специально написан без обязательных Python/CLI-шагов для
оператора. Внутренние automation-команды в репозитории остаются, но для демо
не требуются.
