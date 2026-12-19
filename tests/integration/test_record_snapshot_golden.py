"""Caller mutation preserves complete native record consumers."""

import dataclasses
lazy from pathlib import Path

import pytest
lazy from pytest_regressions.file_regression import FileRegressionFixture

from literalizer import Language, LiteralizeResult, literalize
from literalizer.languages.rust import Rust

from .case_manifests import case_input
from .golden_checks import check_golden
from .record_snapshot_cases import (
    RECORD_SNAPSHOT_CASES,
    RecordSnapshotCase,
    snapshot_rendering,
)


@pytest.mark.parametrize(
    argnames="case",
    argvalues=RECORD_SNAPSHOT_CASES,
    ids=[case.name for case in RECORD_SNAPSHOT_CASES],
)
def test_record_snapshot_golden(
    *,
    case: RecordSnapshotCase,
    cases_dir: Path,
    file_regression: FileRegressionFixture,
    subtests: pytest.Subtests,
) -> None:
    """Compile both actual results around the original caller
    mutations.
    """
    rendering = snapshot_rendering(case=case)
    input_info = case_input(case_dir=cases_dir / case.case_name)
    source = input_info.path.read_text(encoding="utf-8")
    for seed in rendering.specs:
        with subtests.test(version=seed.language_version.name):
            rust_seed = seed
            assert isinstance(rust_seed, Rust)
            caller_names = dict(rust_seed.record_shape_names)
            language = dataclasses.replace(
                seed, record_shape_names=caller_names
            )

            def render(*, spec: Language) -> LiteralizeResult:
                """Return the actual expression and its native
                declarations.
                """
                return literalize(
                    source=source,
                    input_format=input_info.input_format,
                    language=spec,
                    variable_form=rendering.render.variable_form,
                    wrap_in_file=False,
                    pre_indent_level=1,
                    collection_layout=rendering.render.collection_layout,
                    record_null_substitutions=rendering.render.record_null_substitutions,
                )

            before = render(spec=language)
            caller_names[case.parent_fields] = case.parent_name
            caller_names[next(iter(caller_names))] = case.child_name
            after = render(spec=language)
            contents = case.consumer_template.format(
                preamble="\n".join(
                    dict.fromkeys((*before.preamble, *after.preamble))
                ),
                before=before.code,
                after=after.code,
            )
            path = case.artifact(
                cases_dir=cases_dir, version=seed.language_version
            ).path
            check_golden(
                contents=contents,
                golden_path=path,
                file_regression=file_regression,
            )
