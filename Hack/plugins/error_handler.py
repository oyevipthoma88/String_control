"""Process wide error handling.

Installs the log-group forwarder and re-exports the ``safe`` decorator so
plugins have a single import for error plumbing.
"""

from __future__ import annotations

from Hack.core.errors import install_log_forwarder, report_error, sanitize
from Hack.helpers import safe

install_log_forwarder()

__all__ = ["install_log_forwarder", "report_error", "safe", "sanitize"]
