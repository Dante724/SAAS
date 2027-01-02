"""The pauses of Python's memory clean-up: what the app is made of is set aside once it has started."""
import gc

from backend.core import jobs, memory


async def test_the_server_settles_its_memory_as_the_last_step_of_starting(monkeypatch):
    from backend.config import settings
    called = []
    monkeypatch.setattr(jobs, "settle", lambda: called.append(True))
    runner = jobs.JobRunner()
    await runner.start()
    await runner.stop()
    assert called == []                      # tests keep Python's own settings
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    await runner.start()
    await runner.stop()
    assert called == [True]


def test_settling_sets_the_app_aside_and_still_cleans_up_after_it():
    class Node:
        gone = 0

        def __del__(self):
            Node.gone += 1

    before = gc.get_threshold()
    try:
        memory.settle()
        assert gc.get_freeze_count() > 10_000 and gc.get_threshold()[0] == memory.YOUNG
        a = Node()
        a.me = a
        del a
        gc.collect()
        assert Node.gone == 1
    finally:
        gc.unfreeze()
        gc.set_threshold(*before)
