"""Shorter pauses from Python's memory clean-up in a running server."""
import gc

# New objects between two clean-ups of the youngest ones. Python's own 2,000 (700 before 3.13) is meant
# for small scripts: one page of Home makes many times that.
YOUNG = 20_000


def settle() -> None:
    """Call once the app has started. Python's full clean-up looks at every object there is, and about a
    million of ours are the app itself (modules, models, routes, prepared queries), which never go away:
    each pass stopped every request in that worker for 0.3 to 1 s. What exists now is set aside, and the
    passes come less often. Only the objects' bookkeeping changes: unused ones are still freed at once."""
    gc.collect()
    gc.freeze()
    gc.set_threshold(YOUNG, 10, 10)
