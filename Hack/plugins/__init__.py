"""Plugin discovery.

``error_handler`` is imported first (it installs the log forwarder) and the
remaining modules are loaded alphabetically.
"""

from __future__ import annotations

import glob
import importlib
from os.path import basename, dirname, isfile

from logger import LOGGER

LOG = LOGGER(__name__)

_FIRST = ("error_handler",)


def discover() -> list[str]:
    paths = glob.glob(dirname(__file__) + "/*.py")
    return sorted(
        basename(path)[:-3]
        for path in paths
        if isfile(path) and path.endswith(".py") and not path.endswith("__init__.py")
    )


ALL_MODULES = discover()


def load_plugins() -> list[str]:
    """Import every plugin module, returning the ones that loaded."""
    ordered = [name for name in _FIRST if name in ALL_MODULES]
    ordered += [name for name in ALL_MODULES if name not in ordered]
    loaded: list[str] = []
    for name in ordered:
        try:
            importlib.import_module(f"Hack.plugins.{name}")
            loaded.append(name)
        except Exception as exc:  # pragma: no cover - import time failure
            LOG.exception("Failed to load plugin %s: %s", name, exc)
            raise
    LOG.info("Loaded %d plugins: %s", len(loaded), ", ".join(loaded))
    return loaded


__all__ = ["ALL_MODULES", "discover", "load_plugins"]
