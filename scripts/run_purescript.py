"""Run PureScript golden files end-to-end via ``purs compile`` + Node
to catch runtime errors that survive the compile-only check.
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import click

from scripts.bounded_command import bounded_command
from scripts.purescript_common import write_lint_environment

# Dynamically import the compiled ``Check`` module so Node runs its
# top-level bindings. PureScript compiles each top-level value into a
# strict expression that is evaluated at module load, so importing
# ``Check`` forces all top-level bindings to be constructed, surfacing
# foreign implementation errors or other load-time crashes that a
# compile-only check would miss.
_NODE_DRIVER = (
    "import('./output/Check/index.js')"
    ".catch(e => {"
    " console.error(e && e.stack ? e.stack : e);"
    " process.exit(1);"
    " })"
)


def _run_fixture(
    *,
    filename: str,
    tmpdir: Path,
    check_path: Path,
    env_purs_paths: list[Path],
    output_dir: Path,
    purs_path: str,
    node_path: str,
) -> bool:
    """Compile and run one fixture.  Return True on failure."""
    src = Path(filename)
    _ = check_path.write_text(
        data=src.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    compile_result = subprocess.run(
        args=bounded_command(
            args=[
                purs_path,
                "compile",
                check_path.as_posix(),
                *(p.as_posix() for p in env_purs_paths),
                "-o",
                output_dir.as_posix(),
            ],
            fixture=filename,
            timeout_seconds=60,
        ),
        capture_output=True,
        text=True,
        check=False,
    )
    if compile_result.returncode != 0:
        msg = f"{filename}: purs compile failed\n"
        msg += compile_result.stderr + compile_result.stdout
        _ = sys.stderr.write(msg)
        return True
    run_result = subprocess.run(
        args=bounded_command(
            args=[node_path, "--input-type=module", "-e", _NODE_DRIVER],
            fixture=filename,
            timeout_seconds=60,
        ),
        capture_output=True,
        text=True,
        check=False,
        cwd=tmpdir,
    )
    if run_result.returncode != 0:
        msg = f"{filename}: node run failed\n"
        msg += run_result.stderr + run_result.stdout
        _ = sys.stderr.write(msg)
        return True
    return False


def run_fixtures(
    *, filenames: tuple[str, ...], purs_path: str, node_path: str
) -> bool:
    """Compile and run fixtures through one reusable workspace."""
    failed = False
    with tempfile.TemporaryDirectory() as tmpdir_str:
        tmpdir = Path(tmpdir_str)
        env_purs_paths = write_lint_environment(tmpdir=tmpdir)
        check_path = tmpdir / "Check.purs"
        output_dir = tmpdir / "output"
        for filename in filenames:
            if _run_fixture(
                filename=filename,
                tmpdir=tmpdir,
                check_path=check_path,
                env_purs_paths=env_purs_paths,
                output_dir=output_dir,
                purs_path=purs_path,
                node_path=node_path,
            ):
                failed = True
    return not failed


@click.command()
@click.argument("filenames", nargs=-1)
def main(
    *,
    filenames: tuple[str, ...],
) -> None:
    """Run each PureScript golden file end-to-end."""
    purs_path = shutil.which(cmd="purs")
    if purs_path is None or purs_path == "":
        purs_path = "purs"
    node_path = shutil.which(cmd="node")
    if node_path is None or node_path == "":
        node_path = "node"
    if not run_fixtures(
        filenames=filenames, purs_path=purs_path, node_path=node_path
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
