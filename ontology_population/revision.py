"""Copia de lucru a unui graf și istoricul modificărilor."""
from collections.abc import Callable
from dataclasses import dataclass

from rdflib import Graph, OWL, RDF, RDFS, URIRef
from ontology.loader import graph_sha256

Relation = tuple[URIRef, URIRef, URIRef]

# Predicatele care descriu un individ, nu îl leagă de alt individ.
DESCRIPTIVE_PREDICATES = frozenset(
    {RDF.type, RDFS.label, RDFS.comment, OWL.sameAs}
)


@dataclass(frozen=True)
class TripleChange:
    removed: tuple[Relation, ...] = ()
    added: tuple[Relation, ...] = ()


class GraphRevision:
    def __init__(
        self,
        candidate: Graph,
        *,
        allowed_classes: frozenset[URIRef] = frozenset(),
        ontology_graph: Graph | None = None
    ) -> None:
        self.allowed_classes = allowed_classes
        self.ontology_graph = ontology_graph
        self.graph = Graph(identifier=candidate.identifier)
        self.graph += candidate
        self._history: list[TripleChange] = []
        self._listeners: list[Callable[["GraphRevision"], None]] = []
        self._hashed_triples: frozenset[tuple] | None = None
        self._cached_sha256: str | None = None

    def add_listener(
        self, listener: Callable[["GraphRevision"], None]
    ) -> None:
        """Abonează o funcție apelată după fiecare modificare sau anulare."""
        if listener not in self._listeners:
            self._listeners.append(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener(self)

    @property
    def can_undo(self) -> bool:
        return bool(self._history)

    @property
    def sha256(self) -> str:
        """Reutilizează amprenta cât timp conținutul grafului este identic."""
        triples = frozenset(self.graph)
        cached = self._cached_sha256

        if cached is not None and triples == self._hashed_triples:
            return cached

        snapshot = Graph()
        for triple in triples:
            snapshot.add(triple)

        digest = graph_sha256(snapshot)
        self._hashed_triples = triples
        self._cached_sha256 = digest
        return digest

    def remove_relation(self, relation: Relation) -> bool:
        if relation[1] == RDF.type:
            return False
        return self._apply_change(TripleChange(removed=(relation,)))

    def remove_individual(
            self,
            individual: URIRef,
            together_with: tuple[URIRef, ...] = (),
    ) -> bool:
        """Șterge indivizii dați și toate relațiile în care apar.

        Ștergerea este o singură intrare de istoric, deci un singur undo.
        """
        individuals = [individual]
        for other in together_with:
            if other not in individuals:
                individuals.append(other)

        triples = set()
        for item in individuals:
            if (
                    not isinstance(item, URIRef)
                    or not any(self.graph.objects(item, RDF.type))
            ):
                return False

            for triple in self.graph.triples((item, None, None)):
                triples.add(triple)
            for triple in self.graph.triples((None, None, item)):
                triples.add(triple)

        removed = tuple(sorted(triples, key=str))
        return self._apply_change(TripleChange(removed=removed))

    def neighbors_left_isolated(self, individual: URIRef) -> tuple[URIRef, ...]:
        """Vecinii care rămân fără nicio relație după ștergerea individului."""
        isolated = []
        for neighbor in self._linked_individuals(individual, set()):
            if not self._linked_individuals(neighbor, {individual}):
                isolated.append(neighbor)
        return tuple(sorted(isolated, key=str))

    def _linked_individuals(
            self, individual: URIRef, excluded: set[URIRef]
    ) -> list[URIRef]:
        """Indivizii tipizați din graf legați de individ printr-o relație."""
        typed = set(self.graph.subjects(RDF.type))
        linked = []

        for _, predicate, target in self.graph.triples((individual, None, None)):
            if predicate in DESCRIPTIVE_PREDICATES:
                continue
            if target == individual or target in excluded:
                continue
            if target in typed and target not in linked:
                linked.append(target)

        for source, predicate, _ in self.graph.triples((None, None, individual)):
            if predicate in DESCRIPTIVE_PREDICATES:
                continue
            if source == individual or source in excluded:
                continue
            if source in typed and source not in linked:
                linked.append(source)

        return linked

    def object_properties(self) -> set[URIRef]:
        if self.ontology_graph is None:
            return set()

        excluded = {RDF.type, OWL.sameAs, OWL.differentFrom}
        return {
            iri
            for iri in self.ontology_graph.subjects(RDF.type, OWL.ObjectProperty)
            if isinstance(iri, URIRef) and iri not in excluded
        }

    def relation_targets(self) -> set[URIRef]:
        targets = {
            iri for iri in self.graph.subjects(RDF.type)
            if isinstance(iri, URIRef)
        }
        if self.ontology_graph is not None:
            targets.update(
                iri
                for iri in self.ontology_graph.subjects(RDF.type, OWL.NamedIndividual)
                if isinstance(iri, URIRef)
            )
        return targets

    def add_relation(self, relation: Relation) -> bool:
        subject, predicate, target = relation
        if (
                not any(self.graph.objects(subject, RDF.type))
                or predicate not in self.object_properties()
                or target not in self.relation_targets()
        ):
            return False

        return self._apply_change(TripleChange(added=(relation,)))

    def replace_relation_target(self, relation: Relation, target: URIRef) -> bool:
        subject, predicate, _ = relation
        if predicate == RDF.type or target not in self.relation_targets():
            return False

        return self._apply_change(TripleChange(
            removed=(relation,),
            added=((subject, predicate, target),),
        ))

    def replace_type(
        self, individual: URIRef, old_class: URIRef, new_class: URIRef
    ) -> bool:
        if old_class == OWL.NamedIndividual or new_class not in self.allowed_classes:
            return False

        return self._apply_change(TripleChange(
            removed=((individual, RDF.type, old_class),),
            added=((individual, RDF.type, new_class),),
        ))

    def add_type(self, individual: URIRef, class_iri: URIRef) -> bool:
        if class_iri not in self.allowed_classes:
            return False

        return self._apply_change(TripleChange(
            added=((individual, RDF.type, class_iri),),
        ))

    def _apply_change(self, change: TripleChange) -> bool:
        if not change.removed and not change.added:
            return False

        for triple in change.removed:
            if triple not in self.graph:
                return False
        for triple in change.added:
            if triple in self.graph:
                return False

        for triple in change.removed:
            self.graph.remove(triple)
        for triple in change.added:
            self.graph.add(triple)

        self._history.append(change)
        self._notify()
        return True

    def individuals_lost_by_undo(self) -> tuple[URIRef, ...]:
        """Indivizii care ar rămâne fără clasă după următoarea anulare."""
        if not self._history:
            return ()

        change = self._history[-1]
        candidates = []
        for subject, predicate, _ in change.added:
            if predicate == RDF.type and subject not in candidates:
                candidates.append(subject)

        lost = []
        for individual in candidates:
            remaining = set(self.graph.objects(individual, RDF.type))
            for subject, predicate, class_iri in change.added:
                if subject == individual and predicate == RDF.type:
                    remaining.discard(class_iri)
            for subject, predicate, class_iri in change.removed:
                if subject == individual and predicate == RDF.type:
                    remaining.add(class_iri)
            remaining.discard(OWL.NamedIndividual)

            if not remaining:
                lost.append(individual)

        return tuple(lost)

    def undo(self) -> bool:
        if not self._history:
            return False

        change = self._history[-1]
        for triple in change.added:
            self.graph.remove(triple)
        for triple in change.removed:
            self.graph.add(triple)

        self._history.pop()
        self._notify()
        return True