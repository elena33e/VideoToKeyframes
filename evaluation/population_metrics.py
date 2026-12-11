"""Precizia și recall-ul populării pe cadru, față de foaia de adnotare."""

from collections.abc import Callable
from dataclasses import dataclass, field

from .frame_gold import FrameGold, GoldObject
from .population_load import PredictedEntity


ClassCompatibility = Callable[[str, str], bool]


@dataclass(frozen=True)
class FrameResult:
    frame_id: str
    matched: tuple[tuple[GoldObject, PredictedEntity], ...]
    missed: tuple[GoldObject, ...]
    spurious: tuple[PredictedEntity, ...]
    ignored: tuple[PredictedEntity, ...]


@dataclass(frozen=True)
class Scores:
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True)
class HierarchicalScores:
    """hP, hR, hF după Kiritchenko et al.: suprapunerea mulțimilor de strămoși."""

    shared: int
    predicted: int
    gold: int
    precision: float | None
    recall: float | None
    f1: float | None


@dataclass(frozen=True)
class PopulationEvaluation:
    frames: tuple[FrameResult, ...]
    annotated_without_population: tuple[str, ...]
    scores: Scores
    by_group: dict[str, Scores] = field(default_factory=dict)
    hierarchical: HierarchicalScores | None = None
    values: Scores | None = None


def same_class(gold_iri: str, predicted_iri: str) -> bool:
    return gold_iri == predicted_iri


def entity_fits(
    gold: GoldObject,
    entity: PredictedEntity,
    compatible: ClassCompatibility,
) -> bool:
    for class_iri in entity.classes:
        if compatible(gold.class_iri, str(class_iri)):
            return True
    return False


def _try_assign(gold_index, golds, entities, compatible, owner, visited):
    """Caută un drum de augmentare pentru golds[gold_index]."""
    for entity_index in range(len(entities)):
        if entity_index in visited:
            continue
        if not entity_fits(
            golds[gold_index], entities[entity_index], compatible,
        ):
            continue

        visited.add(entity_index)
        current = owner.get(entity_index)

        if current is None or _try_assign(
            current, golds, entities, compatible, owner, visited,
        ):
            owner[entity_index] = gold_index
            return True

    return False


def _maximum_matching(golds, entities, compatible) -> dict[int, int]:
    """Indice entitate -> indice obiect din foaie."""
    owner = {}
    for gold_index in range(len(golds)):
        visited = set()
        _try_assign(gold_index, golds, entities, compatible, owner, visited)
    return owner


def _as_rules(compatible) -> tuple[ClassCompatibility, ...]:
    if callable(compatible):
        return (compatible,)
    return tuple(compatible)


def _phased_matching(golds, entities, rules) -> dict[int, int]:
    """Potrivire maximă pe faze: fiecare regulă lucrează pe ce a rămas.

    Cu (same_class, related), potrivirile exacte se stabilesc primele,
    iar o clasă înrudită nu poate lua locul unei potriviri exacte.
    """
    owner = {}
    for rule in rules:
        free_golds = []
        for gold_index in range(len(golds)):
            if gold_index not in owner.values():
                free_golds.append(gold_index)
        free_entities = []
        for entity_index in range(len(entities)):
            if entity_index not in owner:
                free_entities.append(entity_index)

        sub_golds = []
        for gold_index in free_golds:
            sub_golds.append(golds[gold_index])
        sub_entities = []
        for entity_index in free_entities:
            sub_entities.append(entities[entity_index])

        phase = _maximum_matching(sub_golds, sub_entities, rule)
        for sub_entity, sub_gold in phase.items():
            owner[free_entities[sub_entity]] = free_golds[sub_gold]

    return owner


def evaluate_frame(
    frame_id: str,
    golds: tuple[GoldObject, ...],
    entities: tuple[PredictedEntity, ...],
    compatible,
) -> FrameResult:
    """compatible: o regulă de clasă sau un tuplu de reguli, în ordinea fazelor."""
    rules = _as_rules(compatible)

    required = []
    optional = []
    for gold in golds:
        if gold.optional:
            optional.append(gold)
        else:
            required.append(gold)

    owner = _phased_matching(required, entities, rules)

    matched = []
    matched_required = set()
    for entity_index in sorted(owner):
        gold_index = owner[entity_index]
        matched.append((required[gold_index], entities[entity_index]))
        matched_required.add(gold_index)

    missed = []
    for gold_index in range(len(required)):
        if gold_index not in matched_required:
            missed.append(required[gold_index])

    remaining = []
    for entity_index in range(len(entities)):
        if entity_index not in owner:
            remaining.append(entities[entity_index])

    optional_owner = _phased_matching(optional, remaining, rules)

    ignored = []
    spurious = []
    for entity_index in range(len(remaining)):
        if entity_index in optional_owner:
            ignored.append(remaining[entity_index])
        else:
            spurious.append(remaining[entity_index])

    return FrameResult(
        frame_id=frame_id,
        matched=tuple(matched),
        missed=tuple(missed),
        spurious=tuple(spurious),
        ignored=tuple(ignored),
    )


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    if precision + recall > 0:
        return 2 * precision * recall / (precision + recall)
    return 0.0


def scores_from_counts(
    true_positives: int,
    false_positives: int,
    false_negatives: int,
) -> Scores:
    precision = _ratio(true_positives, true_positives + false_positives)
    recall = _ratio(true_positives, true_positives + false_negatives)

    return Scores(
        true_positives=true_positives,
        false_positives=false_positives,
        false_negatives=false_negatives,
        precision=precision,
        recall=recall,
        f1=_f1(precision, recall),
    )


def scores_for(frames: tuple[FrameResult, ...]) -> Scores:
    """Micro-medie: sumele pe toate cadrele, apoi rapoartele."""
    true_positives = 0
    false_positives = 0
    false_negatives = 0

    for frame in frames:
        true_positives = true_positives + len(frame.matched)
        false_positives = false_positives + len(frame.spurious)
        false_negatives = false_negatives + len(frame.missed)

    return scores_from_counts(true_positives, false_positives, false_negatives)


def _add(counts: dict, key: str, position: int) -> None:
    if key not in counts:
        counts[key] = [0, 0, 0]
    counts[key][position] = counts[key][position] + 1


def scores_by_group(
    frames: tuple[FrameResult, ...],
    group_of: Callable[[str], str],
) -> dict[str, Scores]:
    """TP și FN după clasa din foaie, FP după prima clasă prezisă."""
    counts = {}

    for frame in frames:
        for gold, _entity in frame.matched:
            _add(counts, group_of(gold.class_iri), 0)
        for entity in frame.spurious:
            if entity.classes:
                key = group_of(str(entity.classes[0]))
            else:
                key = "(fără clasă)"
            _add(counts, key, 1)
        for gold in frame.missed:
            _add(counts, group_of(gold.class_iri), 2)

    result = {}
    for key in sorted(counts):
        true_positives, false_positives, false_negatives = counts[key]
        result[key] = scores_from_counts(
            true_positives, false_positives, false_negatives,
        )
    return result


def hierarchical_scores(
    frames: tuple[FrameResult, ...],
    ancestors: Callable[[str], frozenset[str]],
) -> HierarchicalScores:
    """hP = Σ|A(g) ∩ A(p)| / Σ|A(p)|,  hR = Σ|A(g) ∩ A(p)| / Σ|A(g)|.

    A(c) e clasa c împreună cu strămoșii ei. Predicțiile fără corespondent
    contează doar la numitorul lui hP, ratările doar la numitorul lui hR.
    O predicție fără clasă contează ca o singură clasă greșită.
    """
    shared = 0
    predicted = 0
    gold_total = 0

    for frame in frames:
        for gold, entity in frame.matched:
            gold_set = ancestors(gold.class_iri)
            predicted_set = set()
            for class_iri in entity.classes:
                predicted_set.update(ancestors(str(class_iri)))
            shared = shared + len(gold_set & predicted_set)
            predicted = predicted + max(len(predicted_set), 1)
            gold_total = gold_total + len(gold_set)

        for entity in frame.spurious:
            predicted_set = set()
            for class_iri in entity.classes:
                predicted_set.update(ancestors(str(class_iri)))
            predicted = predicted + max(len(predicted_set), 1)

        for gold in frame.missed:
            gold_total = gold_total + len(ancestors(gold.class_iri))

    precision = _ratio(shared, predicted)
    recall = _ratio(shared, gold_total)
    return HierarchicalScores(
        shared=shared,
        predicted=predicted,
        gold=gold_total,
        precision=precision,
        recall=recall,
        f1=_f1(precision, recall),
    )


def _local_name(iri) -> str:
    text = str(iri)
    after_hash = text.rsplit("#", 1)[-1]
    return after_hash.rsplit("/", 1)[-1]


def value_scores(frames: tuple[FrameResult, ...]) -> Scores:
    """Valorile (indivizi predefiniți) pe perechile potrivite.

    Se compară numele locale din foaie cu cele legate de individul prezis.
    Valorile obiectelor ratate nu intră aici: metrica e condiționată de
    găsirea obiectului, ca la clasificarea predicatelor în grafurile de scenă.
    Obiectele cu valori necunoscute („?” în foaie) sunt sărite.
    """
    true_positives = 0
    false_positives = 0
    false_negatives = 0

    for frame in frames:
        for gold, entity in frame.matched:
            if gold.values_unknown:
                continue
            expected = set(gold.values)
            found = set()
            for value in entity.values:
                found.add(_local_name(value))
            true_positives = true_positives + len(expected & found)
            false_positives = false_positives + len(found - expected)
            false_negatives = false_negatives + len(expected - found)

    return scores_from_counts(true_positives, false_positives, false_negatives)


def evaluate_population(
    gold: FrameGold,
    predictions: dict[str, tuple[PredictedEntity, ...]],
    compatible,
    *,
    group_of: Callable[[str], str] | None = None,
    ancestors: Callable[[str], frozenset[str]] | None = None,
) -> PopulationEvaluation:
    """predictions are o cheie pentru fiecare cadru populat."""
    golds_by_frame = {}
    for gold_object in gold.objects:
        if gold_object.frame_id not in golds_by_frame:
            golds_by_frame[gold_object.frame_id] = []
        golds_by_frame[gold_object.frame_id].append(gold_object)

    frames = []
    without_population = []

    for frame_id in gold.annotated_frame_ids:
        if frame_id not in predictions:
            without_population.append(frame_id)
            continue

        frame_golds = tuple(golds_by_frame.get(frame_id, []))
        frames.append(
            evaluate_frame(
                frame_id, frame_golds, predictions[frame_id], compatible,
            )
        )

    frame_results = tuple(frames)

    by_group = {}
    if group_of is not None:
        by_group = scores_by_group(frame_results, group_of)

    hierarchical = None
    if ancestors is not None:
        hierarchical = hierarchical_scores(frame_results, ancestors)

    return PopulationEvaluation(
        frames=frame_results,
        annotated_without_population=tuple(without_population),
        scores=scores_for(frame_results),
        by_group=by_group,
        hierarchical=hierarchical,
        values=value_scores(frame_results),
    )
