"""Small SQLite-backed chat history; chat text is not TermBase knowledge."""

from __future__ import annotations

from dataclasses import dataclass

from translink.persistence.sqlite import LocalExecutionStore, new_id, utc_now


@dataclass(frozen=True, slots=True)
class Conversation:
    conversation_id: str
    title: str


class ConversationRepository:
    def __init__(self, store: LocalExecutionStore) -> None:
        self.store = store

    def create(self, title: str = "Новый перевод") -> Conversation:
        conversation = Conversation(new_id(), title.strip() or "Новый перевод")
        now = utc_now()
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO conversations VALUES (?, ?, ?, ?)",
                (conversation.conversation_id, conversation.title, now, now),
            )
        return conversation

    def list(self) -> tuple[Conversation, ...]:
        return tuple(
            Conversation(row["conversation_id"], row["title"])
            for row in self.store.connection.execute(
                "SELECT * FROM conversations ORDER BY updated_at DESC"
            )
        )

    def add_message(
        self, conversation_id: str, role: str, content: str, job_id: str | None = None
    ) -> str:
        message_id, now = new_id(), utc_now()
        with self.store.transaction():
            self.store.connection.execute(
                "INSERT INTO conversation_messages VALUES (?, ?, ?, ?, ?, ?)",
                (message_id, conversation_id, role, content, job_id, now),
            )
            self.store.connection.execute(
                "UPDATE conversations SET updated_at=? WHERE conversation_id=?",
                (now, conversation_id),
            )
        return message_id

    def messages(self, conversation_id: str) -> tuple[dict[str, str | None], ...]:
        return tuple(
            {
                "message_id": row["message_id"],
                "role": row["role"],
                "content": row["content"],
                "job_id": row["job_id"],
            }
            for row in self.store.connection.execute(
                "SELECT * FROM conversation_messages WHERE conversation_id=? ORDER BY created_at",
                (conversation_id,),
            )
        )
