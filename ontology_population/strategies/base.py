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
    ):
        super().__init__(message)
        self.usage = dict(usage) if usage is not None else {}
        self.finish_reason = finish_reason
        self.message_id = message_id
        self.model = model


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
        ontology_turtle: str,
        user_prompt: str,
    ) -> GenerationResponse:
        ...