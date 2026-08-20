"""Loopback FastAPI shell for the portable MVP."""

from __future__ import annotations

import threading
from dataclasses import asdict
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import FastAPI, HTTPException
from fastapi import Request as FastAPIRequest
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from translink.job_glossary import JobGlossaryRepository
from translink.providers import ModelRouter, ProxyAPIProvider, Route

from .conversations import ConversationRepository
from .service import MvpJobService
from .settings import AppSettings, SettingsStore, save_runtime_api_key
from .tasks import InterpretedTask, TaskInterpreter
from .workspace import MvpWorkspace


class MessagePayload(BaseModel):
    content: str
    attachments: list[str] = []


class SettingsPayload(BaseModel):
    api_key: str | None = None
    base_url: str = "https://openai.api.proxyapi.ru/v1"
    model: str = "openai/gpt-5.6-luna"


class JobPayload(BaseModel):
    task: dict
    source_file: str
    glossary_file: str | None = None
    template_file: str | None = None
    conversation_id: str | None = None
    project_id: str | None = None
    client_id: str | None = None
    domain: str | None = None


class ReviewEditPayload(BaseModel):
    target: str


def create_app(root: Path) -> FastAPI:
    workspace = MvpWorkspace.initialize(root)
    settings = SettingsStore(workspace.data)
    app = FastAPI(title="Translink Translator", docs_url=None, redoc_url=None)
    active_jobs: dict[str, threading.Thread] = {}

    def service() -> MvpJobService:
        config = settings.proxy_config()
        if config is None:
            raise HTTPException(409, "Укажите ProxyAPI ключ в настройках")
        provider = ProxyAPIProvider(config)
        return MvpJobService(
            workspace,
            ModelRouter(
                {"bulk_translation": Route("bulk_translation", config.route_revision, provider)}
            ),
        )

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

    @app.get("/api/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "api_key_configured": settings.proxy_config() is not None}

    @app.get("/api/settings")
    def get_settings() -> dict[str, object]:
        value = settings.load()
        return {
            "base_url": value.base_url,
            "model": value.model,
            "api_key_configured": settings.proxy_config() is not None,
        }

    @app.put("/api/settings")
    def put_settings(payload: SettingsPayload) -> dict[str, object]:
        settings.save(AppSettings(payload.base_url, payload.model))
        if payload.api_key:
            save_runtime_api_key(payload.api_key)
        return get_settings()

    @app.post("/api/settings/check")
    def check_settings() -> dict[str, str]:
        config = settings.proxy_config()
        if config is None:
            raise HTTPException(409, "API key is not configured")
        request = Request(
            f"{config.base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {config.api_key}"},
        )
        try:
            with urlopen(request, timeout=5) as response:  # no automatic call; explicit UI action
                if not 200 <= response.status < 300:
                    raise HTTPException(502, "ProxyAPI returned an unavailable status")
        except HTTPError as exc:
            raise HTTPException(502, f"ProxyAPI rejected connection ({exc.code})") from exc
        except URLError as exc:
            raise HTTPException(502, "ProxyAPI connection is unavailable") from exc
        return {"status": "API подключен"}

    @app.post("/api/uploads")
    async def upload(request: FastAPIRequest, filename: str) -> dict[str, str]:
        safe_name = Path(filename).name
        if not safe_name:
            raise HTTPException(400, "Имя файла отсутствует")
        destination = workspace.input / f"upload_{safe_name}"
        destination.write_bytes(await request.body())
        return {"filename": destination.name}

    @app.get("/api/conversations")
    def conversations() -> list[dict[str, str]]:
        temporary = MvpJobService(workspace, ModelRouter({}))
        try:
            return [
                {"conversation_id": item.conversation_id, "title": item.title}
                for item in ConversationRepository(temporary.store).list()
            ]
        finally:
            temporary.close()

    @app.post("/api/conversations")
    def new_conversation() -> dict[str, str]:
        temporary = MvpJobService(workspace, ModelRouter({}))
        try:
            item = ConversationRepository(temporary.store).create()
            return {"conversation_id": item.conversation_id, "title": item.title}
        finally:
            temporary.close()

    @app.get("/api/conversations/{conversation_id}/messages")
    def messages(conversation_id: str) -> tuple[dict[str, str | None], ...]:
        temporary = MvpJobService(workspace, ModelRouter({}))
        try:
            return ConversationRepository(temporary.store).messages(conversation_id)
        finally:
            temporary.close()

    @app.post("/api/conversations/{conversation_id}/messages")
    def message(conversation_id: str, payload: MessagePayload) -> dict[str, object]:
        temporary = MvpJobService(workspace, ModelRouter({}))
        try:
            conversations = ConversationRepository(temporary.store)
            conversations.add_message(conversation_id, "user", payload.content)
            task = TaskInterpreter().interpret(payload.content, tuple(payload.attachments))
            conversations.add_message(
                conversation_id,
                "assistant",
                "Задача распознана. Проверьте карточку и запустите перевод.",
            )
            return task.payload()
        finally:
            temporary.close()

    @app.post("/api/jobs")
    def create_job(payload: JobPayload) -> dict[str, str]:
        try:
            task = InterpretedTask(**payload.task)
            source = workspace.input / Path(payload.source_file).name
            glossary = (
                workspace.input / Path(payload.glossary_file).name
                if payload.glossary_file
                else None
            )
            template = (
                workspace.input / Path(payload.template_file).name
                if payload.template_file
                else None
            )
            runtime = service()
            try:
                job_id = runtime.create_job(
                    task,
                    source,
                    glossary=glossary,
                    template=template,
                    project_id=payload.project_id,
                    client_id=payload.client_id,
                    domain=payload.domain,
                )
            finally:
                runtime.close()
        except Exception as exc:
            raise HTTPException(400, str(exc)[:500]) from exc
        return {"job_id": job_id}

    @app.post("/api/jobs/{job_id}/start")
    def start_job(job_id: str) -> dict[str, str]:
        if job_id in active_jobs and active_jobs[job_id].is_alive():
            return {"status": "already_running"}

        def runner() -> None:
            runtime = service()
            try:
                runtime.run(job_id)
            except Exception as exc:
                try:
                    runtime.store.transition_job(
                        job_id, "FAILED", f"MVP worker failure: {str(exc)[:300]}"
                    )
                except Exception:
                    pass
            finally:
                runtime.close()

        thread = threading.Thread(target=runner, name=f"translink-{job_id}", daemon=True)
        active_jobs[job_id] = thread
        thread.start()
        return {"status": "started"}

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str) -> dict[str, object]:
        runtime = MvpJobService(workspace, ModelRouter({}))
        try:
            return asdict(runtime.status(job_id))
        finally:
            runtime.close()

    @app.get("/api/jobs/{job_id}/output")
    def output(job_id: str):
        runtime = MvpJobService(workspace, ModelRouter({}))
        try:
            path = runtime.output_path(job_id)
        finally:
            runtime.close()
        if path is None or not path.exists():
            raise HTTPException(404, "Результат ещё не готов")
        return FileResponse(path, filename=path.name)

    @app.get("/api/jobs/{job_id}/review")
    def review(job_id: str) -> list[dict[str, object]]:
        runtime = MvpJobService(workspace, ModelRouter({}))
        try:
            return [
                {
                    "review_item_id": item.review_item_id,
                    "unit_id": item.unit_id,
                    "source": item.source,
                    "candidate": item.candidate,
                    "findings": [
                        {
                            "code": code,
                            "severity": severity,
                            "reason": _russian_reason(code),
                        }
                        for code, severity, _detail in item.findings
                    ],
                    "can_accept": item.can_accept,
                }
                for item in runtime.review_items(job_id)
            ]
        finally:
            runtime.close()

    @app.post("/api/review/{review_item_id}/accept")
    def accept_review(review_item_id: str) -> dict[str, object]:
        runtime = service()
        try:
            return asdict(runtime.accept_review(review_item_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            runtime.close()

    @app.post("/api/review/{review_item_id}/edit")
    def edit_review(review_item_id: str, payload: ReviewEditPayload) -> dict[str, object]:
        runtime = service()
        try:
            return asdict(runtime.edit_review(review_item_id, payload.target))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            runtime.close()

    @app.post("/api/review/{review_item_id}/retry")
    def retry_review(review_item_id: str) -> dict[str, object]:
        runtime = service()
        try:
            return asdict(runtime.retry_review(review_item_id))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            runtime.close()

    @app.get("/api/jobs/{job_id}/glossary")
    def glossary(job_id: str):
        runtime = MvpJobService(workspace, ModelRouter({}))
        try:
            artifact_id = JobGlossaryRepository(runtime.store).artifact_id(job_id)
            if artifact_id is None:
                raise HTTPException(404, "Глоссарий ещё не готов")
            artifact = runtime.store.get_artifact(artifact_id)
            path = Path(artifact.storage_path)
        finally:
            runtime.close()
        return FileResponse(path, filename="job_glossary.xlsx")

    return app


def _russian_reason(code: str) -> str:
    return {
        "TERM-001 REQUIRED_MISSING": "Не использован утверждённый термин.",
        "NUM-001 VALUE_MISSING": "Изменено числовое значение.",
        "DATE-001 VALUE_CHANGED": "Изменена дата.",
        "LIT-001 PROTECTED_LITERAL": "Изменён или потерян защищённый идентификатор.",
        "TAG-001 PARITY": "Нарушена структура служебных тегов документа.",
    }.get(code, "Требуется проверка перевода.")
