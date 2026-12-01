"""Source-entailment gate for generated text.

Each generated statement is checked, claim by claim, against the only sources it may
rely on, by judges who see nothing else: not the question, the audience, or what the
author was aiming for. An isolated judge can only check entailment; an informed one
drifts toward what it knows the author wanted.

Several independent runs are merged with the worst verdict winning, and verdicts are
cached by (text, sources), so a re-run only re-judges statements that changed.
"""
from .core import (INSTRUCTIONS, RANK, RESPONSE_SCHEMA, VERDICT_SCHEMA, VERDICTS,
                   build_worklist, content_hash, join_verdicts, leaked_terms, merge_runs,
                   tally)
from .judge import judge_items

__all__ = ["INSTRUCTIONS", "RANK", "RESPONSE_SCHEMA", "VERDICT_SCHEMA", "VERDICTS",
           "build_worklist", "content_hash", "join_verdicts", "leaked_terms", "merge_runs",
           "tally", "judge_items"]
