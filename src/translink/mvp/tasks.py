"""Conservative local interpretation of a chat instruction into a confirmable task."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class InterpretedTask:
    task_type: str
    source_files: tuple[str, ...]
    source_language: str
    target_language: str
    glossary_files: tuple[str, ...]
    template_file: str | None
    output_format: str
    output_mode: str
    user_instructions: str

    def payload(self) -> dict[str, object]:
        return asdict(self)


class TaskInterpreter:
    """No hidden paid call: interpretation is visible and must be confirmed by the user."""

    def interpret(self, message: str, attachments: tuple[str, ...]) -> InterpretedTask:
        lowered = message.casefold()
        template = next(
            (
                name
                for name in attachments
                if "template" in name.casefold() or "шаблон" in name.casefold()
            ),
            None,
        )
        glossaries = tuple(
            name for name in attachments if "gloss" in name.casefold() or "глосс" in name.casefold()
        )
        sources = tuple(name for name in attachments if name not in glossaries and name != template)
        source_language, target_language = _languages(lowered)
        output = (
            "docx"
            if template or any(Path(name).suffix.casefold() == ".pdf" for name in sources)
            else (Path(sources[0]).suffix.lstrip(".").casefold() if sources else "docx")
        )
        return InterpretedTask(
            "translation",
            sources,
            source_language,
            target_language,
            glossaries,
            template,
            output,
            "template" if template else "same_format",
            message.strip(),
        )


def _languages(text: str) -> tuple[str, str]:
    if "англ" in text or "english" in text or "en" in text:
        if "рус" in text or "russian" in text or "ru" in text:
            return ("ru", "en") if text.find("рус") <= text.find("англ") else ("en", "ru")
        return "ru", "en"
    return "ru", "en"
