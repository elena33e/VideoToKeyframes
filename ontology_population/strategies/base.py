"""Contractul strategiilor de generare pentru popularea ontologiei."""

from dataclasses import dataclass
from typing import (
    Any,
    Protocol,
)


class GenerationError(RuntimeError):
    """Apel eșuat; păstrează statisticile disponibile ale furnizorului."""

    def __init__(
        self,
        message: str,
        *,
        usage: dict[str, Any] | None = None,
        finish_reason: str | None = None,
        message_id: str | None = None,
        model: str | None = None,
        invalid_response: bool = False
    ):
        super().__init__(message)
        self.usage = dict(usage) if usage is not None else {}
        self.finish_reason = finish_reason
        self.message_id = message_id
        self.model = model
        self.invalid_response = invalid_response

    @classmethod
    def from_body(
        cls,
        message: str,
        body: object,
        *,
        finish_reason: object = None,
        invalid_response: bool = True,
    ):
        data = body if isinstance(body, dict) else {}
        usage = data.get("usage")
        message_id = data.get("id")
        model = data.get("model")

        return cls(
            message,
            usage=usage if isinstance(usage, dict) else None,
            finish_reason=(
                finish_reason if isinstance(finish_reason, str) else None
            ),
            message_id=message_id if isinstance(message_id, str) else None,
            model=model if isinstance(model, str) else None,
            invalid_response=invalid_response,
        )


@dataclass(frozen=True)
class GenerationResponse:
    text: str
    message_id: str
    model: str
    usage: dict[str, Any]


class GenerationStrategy(Protocol):
    def generate(
        self,
        *,
        system_prompt: str,
        ontology_turtle: str | None,
        user_prompt: str,
    ) -> GenerationResponse:
        ...