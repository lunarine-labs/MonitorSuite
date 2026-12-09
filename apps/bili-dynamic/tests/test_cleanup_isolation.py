"""Exercise the production cleanup block without running network monitoring."""
import ast
from pathlib import Path
from unittest.mock import Mock
import sqlite3

import bili_dynamic_watch as watch


def test_cleanup_failure_does_not_escape_finally():
    tree = ast.parse(Path(watch.__file__).read_text(encoding='utf-8-sig'))
    block = next(node for node in ast.walk(tree) if isinstance(node, ast.Try)
                 and any(isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                         and child.func.attr == 'prune_delivered'
                         for statement in node.body for child in ast.walk(statement)))
    store = Mock()
    store.prune_delivered.side_effect = sqlite3.OperationalError('database is locked')
    log = Mock()
    exec(compile(ast.Module(body=[block], type_ignores=[]), '<cleanup>', 'exec'),
         {'store': store, 'log': log})
    log.warning.assert_called_once()
