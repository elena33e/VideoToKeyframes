"""Generarea și validarea propunerilor de identitate."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from ontology.loader import graph_sha256
from ontology_population.strategies.base import GenerationError, GenerationStrategy
from ontology_population.strategies.json_response import load_generation_json
from session_context.models import SessionContext

from .context import IdentityProposalContext
from .prompting import PROMPT_VERSION, SYSTEM_PROMPT
from .proposals import IdentityProposals, check_identity_proposals


class IdentityProposalError(GenerationError):
    """Eroare a apelului de identitate, cu proveniența cererii."""

    def __init__(
        self,
        message: str,
        *,
        request: IdentityProposalContext,
        provider: str,
        requested_model: str,
        invalid_response: bool,
        usage: dict[str, Any] | None = None,
        message_id: str | None = None,
        model: str | None = None,
        finish_reason: str | None = None,
    ):
        super().__init__(
            message,
            invalid_response=invalid_response,
            usage=usage,
            message_id=message_id,
            model=model,
            finish_reason=finish_reason,
        )
        self.request = request
        self.provider = provider
        self.requested_model = requested_model
        self.prompt_version = PROMPT_VERSION


@dataclass(frozen=True)
class IdentityProposalResult:
    proposals: IdentityProposals
    request: IdentityProposalContext
    provider: str
    requested_model: str
    prompt_version: str
    message_id: str
    model: str
    usage: dict[str, Any]


def validate_identity_proposal_snapshot(
    request: IdentityProposalContext,
    snapshot: SessionContext,
) -> None:
    if (
        request.session_id != snapshot.session_id
        or request.observations_sha256 != snapshot.source_sha256
        or request.observations_graph_sha256 != graph_sha256(snapshot.observations)
        or request.identities_sha256 != graph_sha256(snapshot.identities)
    ):
        raise ValueError("Contextul cererii diferă de snapshotul sesiunii.")

    if sha256(request.payload_json.encode("utf-8")).hexdigest() != request.payload_sha256:
        raise ValueError("Amprenta contextului JSON nu corespunde cererii.")


def generate_identity_proposals(
    request: IdentityProposalContext,
    *,
    snapshot: SessionContext,
    client: GenerationStrategy,
    provider: str,
    requested_model: str,
) -> IdentityProposalResult:
    """Generează propuneri folosind un snapshot izolat al sesiunii."""
    validate_identity_proposal_snapshot(request, snapshot)

    try:
        response = client.generate(
            system_prompt=SYSTEM_PROMPT,
            ontology_turtle=None,
            user_prompt=request.payload_json,
        )
    except GenerationError as exc:
        raise IdentityProposalError(
            str(exc),
            request=request,
            provider=provider,
            requested_model=requested_model,
            invalid_response=exc.invalid_response,
            usage=exc.usage,
            message_id=exc.message_id,
            model=exc.model,
            finish_reason=exc.finish_reason,
        ) from exc

    try:
        proposals = check_identity_proposals(
            IdentityProposals.model_validate(load_generation_json(response.text)),
            context=snapshot,
            target_occurrences=request.target_occurrences,
            candidate_occurrences=request.candidate_occurrences,
            available_evidence_iris=request.available_evidence_iris,
        )
    except (ValueError, RecursionError) as exc:
        raise IdentityProposalError(
            f"Propunerile de identitate au fost respinse. {exc}",
            request=request,
            provider=provider,
            requested_model=requested_model,
            invalid_response=True,
            usage=response.usage,
            message_id=response.message_id,
            model=response.model,
        ) from exc

    return IdentityProposalResult(
        proposals=proposals,
        request=request,
        provider=provider,
        requested_model=requested_model,
        prompt_version=PROMPT_VERSION,
        message_id=response.message_id,
        model=response.model,
        usage=dict(response.usage),
    )
