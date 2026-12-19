"""Stage unchanged modules for the existing warm compiler drivers."""

import shutil
lazy from collections.abc import Sequence
lazy from pathlib import Path

import click

from tests.integration.fixture_names import (
    fixture_module_name,
    is_default_module_fixture,
)


def stage_ada_fixture(*, fixture: Path, workspace: Path) -> Path:
    """Stage the fixture under its Ada library-unit filename."""
    name = "check" if is_default_module_fixture(path=fixture) else "main"
    destination = workspace / f"{name}.adb"
    _ = shutil.copyfile(src=fixture, dst=destination)
    return destination


def stage_fixture_modules(
    *,
    fixtures: Sequence[Path],
    workspace: Path,
    default_module_name: str,
) -> list[str]:
    """Copy modules under their declared identifiers and report their
    paths.
    """
    names: list[str] = []
    for fixture in fixtures:
        name = (
            default_module_name
            if is_default_module_fixture(path=fixture)
            else fixture_module_name(golden_path=fixture)
        )
        destination = workspace / f"{name}{fixture.suffix}"
        _ = shutil.copyfile(src=fixture, dst=destination)
        click.echo(message=f"{destination.name} <- {fixture}")
        names.append(name)
    return names
