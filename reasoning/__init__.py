"""Inferență și verificarea consistenței ontologiilor."""

from .service import compare_reasoners, reasoning_state, run_reasoner, verify_candidate

__all__ = ["compare_reasoners", "reasoning_state", "run_reasoner", "verify_candidate"]
