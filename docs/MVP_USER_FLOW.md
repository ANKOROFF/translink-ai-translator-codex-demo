# MVP user flow

1. Extract `TranslinkTranslator.zip` and launch `TranslinkTranslator.exe`.
2. In the browser, open **Настройки API**, enter a ProxyAPI key and choose a model.
3. Create a translation, attach source files and optional glossary/template.
4. Send the Russian task instruction and confirm the displayed task card.
5. Start translation. The UI shows preparation, glossary, translation, QA and output stages.
6. For a review item, inspect source/candidate/reason and choose **Принять**
   where permitted, **Сохранить исправление** after editing, or **Повторить
   перевод** for that unit only. Structural, numeric and literal violations
   cannot be accepted unchanged.
   In an MQXLIFF segment, keep the controlled formatting markers in their
   displayed order; the application restores the real CAT structure itself.
7. Once every review item is resolved, the result and `job_glossary.xlsx` are
   published automatically.

Previous chats and messages are stored locally in SQLite. Chat text is not
automatically promoted into approved terminology.
