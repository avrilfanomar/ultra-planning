"""Test that the version is single-sourced from ``ultra_plan.__version__``."""

from __future__ import annotations

import re
from pathlib import Path

import tomli

from ultra_plan import __version__


def test_version_is_well_formed():
    """``__version__`` — the single source of truth — is a PEP 440-ish version."""
    assert re.fullmatch(r"\d+\.\d+\.\d+([.-].+)?", __version__), (
        f"__version__ {__version__!r} is not a valid version string"
    )


def test_pyproject_version_is_dynamic():
    """pyproject.toml must not hardcode a version; it derives it from __version__.

    This keeps the version single-sourced so the mismatches that shipped in the
    past (0.1.2, 0.1.7, 0.3.3) cannot recur.
    """
    pyproject_path = Path(__file__).parent.parent / "pyproject.toml"
    with open(pyproject_path, "rb") as f:
        pyproject_data = tomli.load(f)

    project = pyproject_data["project"]
    assert "version" not in project, (
        "pyproject.toml [project] hardcodes a version; it should be declared "
        "dynamic and sourced from ultra_plan.__version__"
    )
    assert "version" in project.get("dynamic", []), (
        "pyproject.toml must list 'version' under [project] dynamic"
    )

    dynamic_cfg = pyproject_data["tool"]["setuptools"]["dynamic"]
    assert dynamic_cfg["version"] == {"attr": "ultra_plan.__version__"}, (
        "version must be sourced from the ultra_plan.__version__ attribute"
    )
