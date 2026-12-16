"""_generate: verificarea logică a lotului n rulează cât LLM generează n+1.

Nu se creează o fereastră Tk: metodele OntologyWindow sunt legate de un
obiect simplu, iar LLM-ul și reasonerul sunt înlocuite cu variante false.
"""
import io
import types
import unittest
from queue import Empty, Queue
from threading import Event, Lock, active_count
from types import SimpleNamespace
from unittest.mock import patch

from gui.ontology import window as ontology_window

WAIT_SECONDS = 5.0
BOUND_METHODS = (
    "_verify_batch",
    "_verify_queued_batches",
    "_generate",
)
BATCHES = (
    ("a1", "a2"),
    ("b1", "b2"),
    ("c1", "c2"),
)


class FakeReasoningCache:
    def __init__(self, *, failing=(), on_verify=None):
        self.failing = set(failing)
        self.on_verify = on_verify
        self.calls = []
        self.max_active = 0
        self._active = 0
        self._lock = Lock()

    def verify(self, ontology_source, graph, *, engine):
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)

        try:
            if self.on_verify is not None:
                self.on_verify(graph)

            self.calls.append(graph)

            if graph in self.failing:
                raise RuntimeError(f"verificare eșuată {graph}")

            return {"status": "consistent", "graph": graph}
        finally:
            with self._lock:
                self._active -= 1


def make_window(cache, *, verified=True):
    window = SimpleNamespace(
        events=Queue(),
        stop=Event(),
        verified_ontology=object() if verified else None,
        reasoning_cache=cache,
    )

    for name in BOUND_METHODS:
        method = getattr(ontology_window.OntologyWindow, name)
        setattr(window, name, types.MethodType(method, window))

    return window


def make_reports(batches, *, fail_at=None, on_report=None):
    """Înlocuiește iter_population_reports: un raport per lot."""

    def iterate(*args, **kwargs):
        number = 0

        for frame_ids in batches:
            number += 1

            if on_report is not None:
                on_report(number)

            if fail_at == number:
                raise RuntimeError(f"LLM eșuat la lotul {number}")

            yield {"frames": list(frame_ids)}

    return iterate


def fake_build_review_frames(session, report, *, review_ontology):
    frames = []

    for frame_id in report["frames"]:
        frames.append(SimpleNamespace(analysis_id=frame_id, graph=frame_id))

    return frames


def drain_events(window):
    events = []

    while True:
        try:
            events.append(window.events.get_nowait())
        except Empty:
            break

    return events


def run_generate(window, reports):
    providers = {
        "test": ("TEST", "test-model", lambda **kwargs: object()),
    }

    with patch.dict(ontology_window.PROVIDERS, providers), \
            patch.object(ontology_window, "iter_population_reports", reports), \
            patch.object(
                ontology_window,
                "build_review_frames",
                fake_build_review_frames,
            ), \
            patch.object(
                ontology_window,
                "prepare_review_ontology",
                lambda source: None,
            ):
        window._generate(
            {},
            "ontologie",
            "test",
            "test-model",
            2,
            None,
            engine="hermit",
        )

    return drain_events(window)


def event_kinds(events):
    kinds = []

    for kind, payload in events:
        kinds.append(kind)

    return kinds


class GeneratePipelineTest(unittest.TestCase):
    def test_verification_overlaps_next_llm_call(self):
        second_call_started = Event()
        observed = {}

        def on_verify(graph):
            if graph == "a1":
                observed["overlap"] = second_call_started.wait(WAIT_SECONDS)

        def on_report(number):
            if number == 2:
                second_call_started.set()

        cache = FakeReasoningCache(on_verify=on_verify)
        window = make_window(cache)

        run_generate(window, make_reports(BATCHES, on_report=on_report))

        # Cu execuție serială, a1 ar aștepta în zadar apelul LLM al lotului 2.
        self.assertTrue(observed.get("overlap"))
        self.assertEqual(1, cache.max_active)
        self.assertEqual(6, len(cache.calls))

    def test_events_keep_their_order(self):
        window = make_window(FakeReasoningCache())

        events = run_generate(window, make_reports(BATCHES))
        kinds = event_kinds(events)

        self.assertEqual("batch", kinds[0])
        self.assertEqual("done", kinds[-1])
        self.assertEqual(1, kinds.count("done"))
        self.assertEqual(0, kinds.count("error"))

        batch_positions = []
        start_positions = {}
        result_positions = {}
        start_numbers = []

        for position, (kind, payload) in enumerate(events):
            if kind == "batch":
                batch_positions.append(position)
            elif kind == "reasoning_started":
                start_positions[payload[0]] = position
                start_numbers.append((payload[1], payload[2]))
            elif kind == "reasoning_result":
                result_positions[payload[0]] = position

        self.assertEqual(3, len(batch_positions))
        self.assertEqual([(1, 2), (2, 2)] * 3, start_numbers)

        for number, frame_ids in enumerate(BATCHES):
            for frame_id in frame_ids:
                self.assertLess(
                    batch_positions[number], start_positions[frame_id]
                )
                self.assertLess(
                    start_positions[frame_id], result_positions[frame_id]
                )

    def test_frame_error_is_reported_and_others_continue(self):
        cache = FakeReasoningCache(failing={"a2"})
        window = make_window(cache)

        events = run_generate(window, make_reports(BATCHES))

        results = {}
        for kind, payload in events:
            if kind == "reasoning_result":
                results[payload[0]] = payload

        self.assertEqual(6, len(results))
        self.assertIsNone(results["a2"][1])
        self.assertIn("verificare eșuată a2", results["a2"][2])
        self.assertIsNotNone(results["b1"][1])
        self.assertEqual("done", events[-1][0])

    def test_llm_error_verifies_queued_frames_then_reports_error(self):
        cache = FakeReasoningCache()
        window = make_window(cache)

        events = run_generate(window, make_reports(BATCHES, fail_at=3))
        kinds = event_kinds(events)

        self.assertEqual("error", kinds[-1])
        self.assertEqual(1, kinds.count("error"))
        self.assertEqual(0, kinds.count("done"))
        self.assertEqual("LLM eșuat la lotul 3", events[-1][1])
        self.assertEqual(["a1", "a2", "b1", "b2"], sorted(cache.calls))
        self.assertEqual(4, kinds.count("reasoning_result"))

    def test_stop_skips_remaining_frames_and_still_finishes(self):
        window = make_window(None)

        def on_verify(graph):
            if graph == "a1":
                window.stop.set()

        cache = FakeReasoningCache(on_verify=on_verify)
        window.reasoning_cache = cache
        threads_before = active_count()

        events = run_generate(window, make_reports(BATCHES))

        self.assertEqual("done", events[-1][0])
        self.assertEqual(["a1"], cache.calls)
        self.assertEqual(threads_before, active_count())

    def test_error_before_worker_does_not_hang(self):
        window = make_window(FakeReasoningCache(), verified=False)
        providers = {
            "test": ("TEST", "test-model", lambda **kwargs: object()),
        }

        def broken_load(*args, **kwargs):
            raise ValueError("ontologie lipsă")

        threads_before = active_count()

        with patch.dict(ontology_window.PROVIDERS, providers), \
                patch.object(
                    ontology_window,
                    "_ontology_location",
                    lambda name, session: ("cale", "xml"),
                ), \
                patch.object(
                    ontology_window, "load_ontology_source", broken_load
                ):
            window._generate(
                {},
                "ontologie",
                "test",
                "test-model",
                2,
                None,
                engine="hermit",
            )

        events = drain_events(window)

        self.assertEqual(["error"], event_kinds(events))
        self.assertEqual("ontologie lipsă", events[0][1])
        self.assertEqual(threads_before, active_count())

    def test_unencodable_console_does_not_break_generation(self):
        """Un print eșuat (consolă cp1252, ca în CI) nu oprește generarea."""
        window = make_window(FakeReasoningCache())
        console = io.TextIOWrapper(
            io.BytesIO(), encoding="cp1252", errors="strict"
        )

        with patch("sys.stdout", console):
            events = run_generate(window, make_reports(BATCHES))

        self.assertEqual("done", event_kinds(events)[-1])

    def test_no_reports_gives_only_done(self):
        window = make_window(FakeReasoningCache())

        events = run_generate(window, make_reports(()))

        self.assertEqual(["done"], event_kinds(events))


if __name__ == "__main__":
    unittest.main()
