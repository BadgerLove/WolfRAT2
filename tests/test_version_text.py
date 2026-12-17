"""The version number and the test-build label are typed once.

The version lives in wolfrat/__init__.py (``__version__``), the test-build label
in wolfrat/app.py (``BUILD_LABEL``, "" for a release). Every title, label and log
line is built from those two. The places that cannot use them must say exactly
the same, and nothing in app.py may type the version or the label again.
"""

import ast
import re
import tomllib
from pathlib import Path

import wolfrat
from wolfrat import app

ROOT = Path(__file__).resolve().parent.parent


def test_the_version_is_a_plain_three_part_number():
    assert re.fullmatch(r"\d+\.\d+\.\d+", wolfrat.__version__), wolfrat.__version__


def test_the_package_docstring_says_the_version():
    # Code reads the version out of this line (the first x.y.z in it).
    assert wolfrat.__doc__ == f"WolfRAT {wolfrat.__version__} package."
    assert re.search(r"(\d+\.\d+\.\d+)", wolfrat.__doc__).group(1) == wolfrat.__version__


def test_pyproject_says_the_version():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == wolfrat.__version__


def test_the_window_and_the_update_check_use_the_package_version():
    assert app.VERSION == wolfrat.__version__
    assert type(app.MainWindow._CURRENT_VERSION) is str
    assert app.MainWindow._CURRENT_VERSION == wolfrat.__version__


def _string_constants(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    label_line = None
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], "id", None) == "BUILD_LABEL"):
            label_line = node.value.lineno
    strings = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            strings.append((node.lineno, node.value))
    return label_line, strings


def test_app_types_neither_the_version_nor_the_label_anywhere_else():
    # Comments may mention versions (history notes); strings and docstrings may not.
    label_line, strings = _string_constants(ROOT / "wolfrat" / "app.py")
    assert label_line is not None
    with_version = [line for line, text in strings if wolfrat.__version__ in text]
    assert with_version == []
    if app.BUILD_LABEL:
        with_label = [line for line, text in strings if app.BUILD_LABEL in text]
        assert with_label == [label_line]


def test_the_texts_of_a_test_build(monkeypatch):
    v = wolfrat.__version__
    monkeypatch.setattr(app, "BUILD_LABEL", "loginbutton TEST")
    assert app.version_text() == f"{v} loginbutton TEST"
    assert app.version_text(" - ") == f"{v} - loginbutton TEST"
    assert app.window_title() == f"WolfRAT {v} loginbutton TEST - Joint Operations Server Admin"
    assert app.window_title("Retail Test") == f"WolfRAT {v} loginbutton TEST — Retail Test"


def test_the_texts_of_a_release(monkeypatch):
    v = wolfrat.__version__
    monkeypatch.setattr(app, "BUILD_LABEL", "")
    assert app.version_text() == v
    assert app.version_text(" - ") == v
    assert app.window_title() == f"WolfRAT {v} - Joint Operations Server Admin"
    assert app.window_title("Retail Test") == f"WolfRAT {v} — Retail Test"
    assert app.window_title("") == f"WolfRAT {v} - Joint Operations Server Admin"
