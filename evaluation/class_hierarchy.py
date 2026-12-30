"""Ierarhia de clase a ontologiei încărcate, fără presupuneri despre ea.

Folosește doar rdfs:subClassOf între clase numite. Nu conține nume de
clase și nu presupune o ontologie de nivel superior anume.
"""

from rdflib import Graph, OWL, RDF, RDFS, URIRef

from ontology.names import local_name


TOP_CLASSES = {OWL.Thing, RDFS.Resource}
# Tipuri care spun ce fel de resursă este un IRI, nu din ce clasă face parte.
META_TYPES = {OWL.NamedIndividual, OWL.Class, OWL.Thing}
NO_PARENT_GROUP = "(fără superclasă)"


class ClassHierarchy:
    def __init__(self, graph: Graph):
        self._parents = {}
        for child, parent in graph.subject_objects(RDFS.subClassOf):
            if not isinstance(child, URIRef) or not isinstance(parent, URIRef):
                continue
            if parent in TOP_CLASSES or parent == child:
                continue
            key = str(child)
            if key not in self._parents:
                self._parents[key] = set()
            self._parents[key].add(str(parent))

        self._individual_classes = {}
        for individual in graph.subjects(RDF.type, OWL.NamedIndividual):
            if not isinstance(individual, URIRef):
                continue
            classes = []
            for class_iri in graph.objects(individual, RDF.type):
                if isinstance(class_iri, URIRef) and class_iri not in META_TYPES:
                    classes.append(class_iri)
            classes.sort(key=str)
            self._individual_classes[str(individual)] = tuple(classes)

        self._ancestors = {}

    def direct_parents(self, class_iri: str) -> tuple[str, ...]:
        parents = self._parents.get(str(class_iri), set())
        return tuple(sorted(parents))

    def ancestors(self, class_iri: str) -> frozenset[str]:
        """Clasa însăși și toți strămoșii ei, fără owl:Thing."""
        key = str(class_iri)
        if key in self._ancestors:
            return self._ancestors[key]

        found = {key}
        pending = [key]
        while pending:
            current = pending.pop()
            for parent in self._parents.get(current, set()):
                if parent not in found:
                    found.add(parent)
                    pending.append(parent)

        result = frozenset(found)
        self._ancestors[key] = result
        return result

    def related(self, gold_iri: str, predicted_iri: str) -> bool:
        """Aceeași clasă, sau una este strămoș al celeilalte."""
        if gold_iri == predicted_iri:
            return True
        if predicted_iri in self.ancestors(gold_iri):
            return True
        if gold_iri in self.ancestors(predicted_iri):
            return True
        return False

    def group_of(self, class_iri: str) -> str:
        """Grupul unei clase: superclasa ei directă, așa cum e declarată."""
        parents = self.direct_parents(class_iri)
        if not parents:
            return NO_PARENT_GROUP
        names = []
        for parent in parents:
            names.append(local_name(parent))
        return " + ".join(names)

    def is_individual(self, iri) -> bool:
        return str(iri) in self._individual_classes

    def individual_classes(self, iri) -> tuple[URIRef, ...] | None:
        """Clasele unui individ predefinit; None dacă nu este unul."""
        return self._individual_classes.get(str(iri))
