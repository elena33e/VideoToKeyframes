"""Copia de lucru a unui graf și istoricul modificărilor."""
from collections.abc import Callable
from dataclasses import dataclass

from rdflib import Graph, OWL, RDF, URIRef
from ontology.loader import graph_sha256

Relation = tuple[URIRef, URIRef, URIRef]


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

    def remove_individual(self, individual: URIRef) -> bool:
        """Șterge un individ tipizat și toate relațiile în care apare."""
        if (
            not isinstance(individual, URIRef)
            or not any(self.graph.objects(individual, RDF.type))
        ):
            return False

        triples = set()
        for triple in self.graph.triples((individual, None, None)):
            triples.add(triple)
        for triple in self.graph.triples((None, None, individual)):
            triples.add(triple)

        removed = tuple(sorted(triples, key=str))
        return self._apply_change(TripleChange(removed=removed))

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