"""A migration must not switch off the app's own logs."""
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config

from backend.services.locked_codes import log


def test_the_apps_loggers_stay_on_after_a_migration_command(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.chdir(root)
    handlers, level = logging.getLogger().handlers[:], logging.getLogger().level
    try:
        command.current(Config(str(root / "backend" / "alembic.ini")))
        assert not log.disabled
    finally:
        log.disabled = False
        logging.getLogger().handlers[:] = handlers
        logging.getLogger().setLevel(level)
