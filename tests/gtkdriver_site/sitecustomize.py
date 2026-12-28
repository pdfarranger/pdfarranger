"""
Load the GTK test driver server into a Python process started by the GUI tests.

The GUI tests (tests/test.py) add this directory to PYTHONPATH so Python imports this
module automatically at start-up. It does nothing unless PDFARRANGER_TEST_DRIVER is set.
"""
import os

if os.environ.get("PDFARRANGER_TEST_DRIVER"):
    import gtkdriver_server

    gtkdriver_server.start(os.environ["PDFARRANGER_TEST_DRIVER"])
