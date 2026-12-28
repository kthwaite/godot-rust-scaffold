import io
import json
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import pytest
from typer.testing import CliRunner

from godot_rust_scaffold.cli import (
    app,
    find_godot_binary,
    validate_engine,
    validate_versions,
)


def registry(*, vers="0.5.6", yanked=False, features=None, features2=None):
    return io.BytesIO(
        json.dumps(
            {
                "vers": vers,
                "yanked": yanked,
                "features": features if features is not None else {"api-4-7": []},
                "features2": features2 or {},
            }
        ).encode()
    )


@pytest.mark.parametrize(
    ("crate", "godot"),
    [
        ("^0.5.6", "4.7"),
        ("0.5", "4.7"),
        ("0.5.6-rc.1", "4.7"),
        ("0.05.6", "4.7"),
        ("0.5.6", "3.6"),
        ("0.5.6", "4.1"),
        ("0.5.6", "4.2-dev"),
        ("0.5.6", "4.02"),
    ],
)
def test_invalid_versions_rejected_without_network(crate, godot):
    with patch("godot_rust_scaffold.cli.urlopen") as fetch:
        with pytest.raises(ValueError):
            validate_versions(crate, godot, False)
        fetch.assert_not_called()


@pytest.mark.parametrize(("version", "yanked"), [("9.9.9", False), ("0.5.6", True)])
def test_unknown_and_yanked_crates_rejected(version, yanked):
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=registry(yanked=yanked)),
        pytest.raises(ValueError),
    ):
        validate_versions(version, "4.7", False)


def test_patch_zero_uses_minor_api():
    with patch("godot_rust_scaffold.cli.urlopen", return_value=registry()):
        assert validate_versions("0.5.6", "4.7.0", False) == "4.7"


def test_nonzero_patch_requires_exact_feature():
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=registry()),
        pytest.raises(ValueError, match="does not support"),
    ):
        validate_versions("0.5.6", "4.7.1", False)
    with patch(
        "godot_rust_scaffold.cli.urlopen",
        return_value=registry(features={"api-4-7-1": []}),
    ):
        assert validate_versions("0.5.6", "4.7.1", False) == "4.7.1"


def test_precision_requires_published_feature_in_either_index_map():
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=registry()),
        pytest.raises(ValueError, match="double-precision"),
    ):
        validate_versions("0.5.6", "4.7", True)
    with patch(
        "godot_rust_scaffold.cli.urlopen",
        return_value=registry(features2={"double-precision": [], "api-custom": []}),
    ):
        assert validate_versions("0.5.6", "4.7", True) == "4.7"


def test_precision_requires_custom_api_support():
    with (
        patch(
            "godot_rust_scaffold.cli.urlopen",
            return_value=registry(features2={"double-precision": []}),
        ),
        pytest.raises(ValueError, match="api-custom"),
    ):
        validate_versions("0.5.6", "4.7", True)


@pytest.mark.parametrize(
    ("godot_version", "double_precision", "expected"),
    [
        ("4.8", True, "4.8"),
        ("4.8.0", True, "4.8"),
        ("4.8.2", True, "4.8.2"),
        ("4.8", False, "4.8"),
        ("4.8.2", False, "4.8.2"),
    ],
)
def test_custom_api_accepts_unbundled_versions_without_prebuilt_feature(
    godot_version, double_precision, expected
):
    with patch(
        "godot_rust_scaffold.cli.urlopen",
        return_value=registry(features2={"double-precision": [], "api-custom": []}),
    ):
        assert (
            validate_versions(
                "0.5.6",
                godot_version,
                double_precision,
                use_custom_api=True,
            )
            == expected
        )


def test_custom_api_single_precision_requires_api_custom_feature():
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=registry()),
        pytest.raises(ValueError, match="api-custom"),
    ):
        validate_versions("0.5.6", "4.8", False, use_custom_api=True)


@pytest.mark.parametrize(
    ("requested", "version", "status", "double", "double_precision"),
    [
        ("4.8", "4.7.0", "stable", False, False),
        ("4.8", "4.8.1", "stable", False, False),
        ("4.8", "4.8.0", "dev", False, False),
        ("4.8", "4.8.0", "stable", True, False),
        ("4.8", "4.8.0", "stable", False, True),
        ("4.2", "4.3.0", "stable", True, True),
        ("4.2", "4.2.1", "stable", True, True),
        ("4.2", "4.2.0", "dev", True, True),
        (None, "4.1.0", "stable", False, False),
        (None, "3.6.0", "stable", False, False),
        (None, "4.8.0", "beta1", False, False),
    ],
)
def test_engine_validation_rejects_version_status_and_precision_mismatches(
    requested, version, status, double, double_precision
):
    info = {"version": version, "status": status, "double": double}
    result = subprocess.CompletedProcess(
        [], 0, "GODOT_RUST_SCAFFOLD:" + json.dumps(info), ""
    )
    with (
        patch("godot_rust_scaffold.cli.subprocess.run", return_value=result),
        pytest.raises(ValueError),
    ):
        validate_engine(
            Path("/custom/godot"), requested, double_precision=double_precision
        )


def test_precision_requires_engine_before_network_or_creation(tmp_path):
    with patch("godot_rust_scaffold.cli.urlopen") as fetch:
        result = CliRunner().invoke(
            app,
            [
                "Missing Engine",
                "--parent",
                str(tmp_path),
                "--yes",
                "--double-precision",
            ],
        )
        assert result.exit_code == 1
        assert not (tmp_path / "missing-engine").exists()
        fetch.assert_not_called()


def test_cli_validation_failure_leaves_destination_untouched(tmp_path):
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=registry()),
        patch("godot_rust_scaffold.cli.find_godot_binary", return_value=None),
    ):
        result = CliRunner().invoke(
            app,
            [
                "Invalid Game",
                "--parent",
                str(tmp_path),
                "--yes",
                "--godot-version",
                "4.99",
            ],
        )
        assert result.exit_code == 1
        assert not (tmp_path / "invalid-game").exists()


def test_unbundled_version_without_local_engine_reports_api_custom_guidance(tmp_path):
    with (
        patch(
            "godot_rust_scaffold.cli.urlopen",
            return_value=registry(features={"api-4-7": []}, features2={"api-custom": []}),
        ),
        patch("godot_rust_scaffold.cli.find_godot_binary", return_value=None),
    ):
        result = CliRunner().invoke(
            app,
            [
                "Need Engine",
                "--parent",
                str(tmp_path),
                "--yes",
                "--godot-version",
                "4.8",
            ],
        )
        assert result.exit_code == 1
        assert "api-custom" in result.output
        assert "--godot-bin" in result.output
        assert not (tmp_path / "need-engine").exists()


def test_registry_failure_leaves_destination_untouched(tmp_path):
    with patch("godot_rust_scaffold.cli.urlopen", side_effect=URLError("offline")):
        result = CliRunner().invoke(
            app,
            [
                "Offline Game",
                "--parent",
                str(tmp_path),
                "--yes",
            ],
        )
        assert result.exit_code == 1
        assert "crates.io" in result.output
        assert not (tmp_path / "offline-game").exists()


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("missing engine"),
        subprocess.CalledProcessError(1, ["godot"]),
        subprocess.TimeoutExpired(["godot"], 30),
    ],
)
def test_custom_engine_execution_failure_is_reported_as_validation_error(error):
    with (
        patch("godot_rust_scaffold.cli.subprocess.run", side_effect=error),
        pytest.raises(ValueError) as failure,
    ):
        validate_engine(Path("/custom/godot"), "4.8", double_precision=False)

    assert failure.value.__cause__ is error


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "Godot Engine v4.8.stable\n",
        "GODOT_RUST_SCAFFOLD:not-json\n",
        "GODOT_RUST_SCAFFOLD:{}\n",
    ],
)
def test_custom_engine_requires_valid_version_and_precision_report(stdout):
    result = subprocess.CompletedProcess([], 0, stdout, "")
    with (
        patch("godot_rust_scaffold.cli.subprocess.run", return_value=result),
        pytest.raises(ValueError),
    ):
        validate_engine(Path("/custom/godot"), "4.8", double_precision=False)


@pytest.mark.parametrize(
    ("requested", "reported", "expected", "double_precision"),
    [
        ("4.8", "4.8.0", "4.8", False),
        ("4.8.1", "4.8.1", "4.8.1", False),
        (None, "4.8.0", "4.8", False),
        (None, "4.8.1", "4.8.1", False),
        ("4.8", "4.8.0", "4.8", True),
        ("4.2.2", "4.2.2", "4.2.2", True),
    ],
)
def test_engine_accepts_exact_stable_match_and_normalizes_version(
    tmp_path, monkeypatch, requested, reported, expected, double_precision
):
    monkeypatch.chdir(tmp_path)
    info = {"version": reported, "status": "stable", "double": double_precision}
    result = subprocess.CompletedProcess(
        [],
        0,
        "Godot startup output\nGODOT_RUST_SCAFFOLD:" + json.dumps(info) + "\n",
        "",
    )
    with patch("godot_rust_scaffold.cli.subprocess.run", return_value=result):
        assert validate_engine(
            Path("engine/godot"), requested, double_precision=double_precision
        ) == (tmp_path / "engine/godot", expected)


def test_find_godot_binary_prefers_path_and_falls_back_to_macos_bundle(
    tmp_path, monkeypatch
):
    with patch(
        "godot_rust_scaffold.cli.shutil.which",
        side_effect=lambda name: "/usr/local/bin/godot4" if name == "godot4" else None,
    ):
        assert find_godot_binary() == Path("/usr/local/bin/godot4")

    with patch(
        "godot_rust_scaffold.cli.shutil.which",
        side_effect=lambda name: "/opt/homebrew/bin/godot" if name == "godot" else None,
    ):
        assert find_godot_binary() == Path("/opt/homebrew/bin/godot")

    bundle = tmp_path / "Godot"
    bundle.write_text("#!/bin/sh\n", encoding="utf-8")
    bundle.chmod(0o755)
    monkeypatch.setattr("godot_rust_scaffold.cli.sys.platform", "darwin")
    monkeypatch.setattr("godot_rust_scaffold.cli._MACOS_GODOT_APP", bundle)
    with patch("godot_rust_scaffold.cli.shutil.which", return_value=None):
        assert find_godot_binary() == bundle

    monkeypatch.setattr("godot_rust_scaffold.cli.sys.platform", "linux")
    with patch("godot_rust_scaffold.cli.shutil.which", return_value=None):
        assert find_godot_binary() is None


def test_malformed_registry_response_is_rejected():
    with (
        patch("godot_rust_scaffold.cli.urlopen", return_value=io.BytesIO(b"not json")),
        pytest.raises(ValueError),
    ):
        validate_versions("0.5.6", "4.7", False)


def test_registry_allows_blank_lines_and_selects_requested_release():
    older = {"vers": "0.4.5", "yanked": True, "features": {}}
    selected = {
        "vers": "0.5.6",
        "yanked": False,
        "features": {"api-4-7": [], "double-precision": [], "api-custom": []},
    }
    data = ("\n" + json.dumps(older) + "\n\n" + json.dumps(selected) + "\n").encode()
    with patch("godot_rust_scaffold.cli.urlopen", return_value=io.BytesIO(data)):
        assert validate_versions("0.5.6", "4.8", True) == "4.8"
