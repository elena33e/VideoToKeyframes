from ontology.reader import OntologySource
from ontology_population.state import PopulationState
from ontology_population.strategies.base import GenerationStrategy
from reasoning.cache import ReasoningCache
from session_context.graph import entities_for_frame, snapshot_session_context
from session_context.identity.llm.context import build_identity_proposal_context
from session_context.identity.resolution.reasoning import (
    IdentityReasoningResult,
    verify_identity_proposals,
)
from session_context.identity.llm.service import generate_identity_proposals
from session_context.models import SessionContext


def analyze_frame_identity(
    *,
    context: SessionContext,
    population: PopulationState,
    ontology_source: OntologySource,
    reference_frame_id: str,
    target_frame_id: str,
    client: GenerationStrategy,
    provider: str,
    requested_model: str,
    cache: ReasoningCache,
    max_characters: int,
    engine: str = "hermit",
) -> IdentityReasoningResult:
    if reference_frame_id == target_frame_id:
        raise ValueError("Alege două cadre diferite.")

    snapshot = snapshot_session_context(context)
    populated_frames = {
        entry.source.frame_id
        for entry in population.frames_for(snapshot, ontology_source)
    }
    if not {reference_frame_id, target_frame_id} <= populated_frames:
        raise ValueError("Ambele cadre trebuie să aibă grafuri populate.")

    request = build_identity_proposal_context(
        snapshot,
        population=population,
        ontology_source=ontology_source,
        target_occurrences=entities_for_frame(snapshot, target_frame_id),
        candidate_occurrences=entities_for_frame(snapshot, reference_frame_id),
        max_characters=max_characters,
    )
    generation = generate_identity_proposals(
        request,
        snapshot=snapshot,
        client=client,
        provider=provider,
        requested_model=requested_model,
    )
    return verify_identity_proposals(
        generation,
        context=snapshot,
        population=population,
        ontology_source=ontology_source,
        cache=cache,
        engine=engine,
    )