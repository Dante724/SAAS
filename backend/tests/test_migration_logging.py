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


def test_loading_a_maintenance_script_leaves_logging_on():
    import importlib
    import sys
    names = ("check_fk_orphans", "find_cross_shop_rows", "find_default_passwords", "find_duplicate_invoice_numbers")
    before = logging.root.manager.disable
    logging.disable(logging.NOTSET)
    try:
        for name in names:
            sys.modules.pop(f"scripts.{name}", None)
            importlib.import_module(f"scripts.{name}")
            assert logging.root.manager.disable == logging.NOTSET, name
    finally:
        logging.disable(before)
