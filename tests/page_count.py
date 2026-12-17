"""How many pages the main window must have: one answer for every test.

The public source builds PUBLIC_PAGES pages. A build tree may also wire in
local-only pages that are not in this repo. Whether one is wired in is read
from wolfrat.app itself (the class is a name in the module, which is what
MainWindow's guard looks the class up by), never from an environment variable
or a number someone has to remember to change.

The count stays exact: a page that goes missing, or is added twice, still
fails, in either tree.
"""

import importlib

PUBLIC_PAGES = 15

# Local-only pages: (class name in wolfrat.app, the guard's label for it).
LOCAL_PAGES = (("SettTab", "Sett"),)


def _app(app_module=None):
    return app_module if app_module is not None else importlib.import_module("wolfrat.app")


def local_pages(app_module=None):
    """The local-only pages this wolfrat.app wires in, as (class name, label)."""
    names = vars(_app(app_module))
    return [(class_name, label) for class_name, label in LOCAL_PAGES if class_name in names]


def expected_tab_count(app_module=None):
    """The exact number of pages the main window must show."""
    return PUBLIC_PAGES + len(local_pages(app_module))
