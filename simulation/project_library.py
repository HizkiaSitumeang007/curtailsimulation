"""Pure helpers for selecting projects in the Streamlit project library."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def resolve_project_selection(
    projects: Sequence[Mapping[str, Any]],
    requested_id: str | None = None,
    current_id: str | None = None,
) -> str | None:
    """Prefer a newly requested ID, then the current ID, then the first result.

    Returns None when the filtered project library is empty. This helper is
    intentionally pure so selection behavior can be regression-tested without
    starting Streamlit.
    """
    available = {str(project["id"]) for project in projects}
    if requested_id is not None and str(requested_id) in available:
        return str(requested_id)
    if current_id is not None and str(current_id) in available:
        return str(current_id)
    if projects:
        return str(projects[0]["id"])
    return None
