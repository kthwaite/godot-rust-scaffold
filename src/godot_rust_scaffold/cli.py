"""Create a godot project with Rust extension, following the godot-rust book's sibling
godot/ and rust/ project layout.

Requires Git, Rust 1.94+ (cargo), and internet access to crates.io.

The .gdextension paths are for local development. Before exporting, place
compiled libraries inside godot/ and update those paths (Godot cannot export
res://../ paths). Custom Cargo targets also require updating library paths.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from enum import StrEnum
from importlib.resources import files
from pathlib import Path
from typing import Annotated
from urllib.error import URLError
from urllib.request import urlopen

import questionary
import typer
from jinja2 import Environment, StrictUndefined
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from godot_rust_scaffold import resources

DEFAULT_CRATE_VERSION = "0.5.6"
DEFAULT_GODOT_VERSION = "4.7"
DEFAULT_INTERACTIVE_GODOT_VERSION = "4.8"
_CUSTOM_API_CHOICE = "custom"
_MACOS_GODOT_APP = Path("/Applications/Godot.app/Contents/MacOS/Godot")

app = typer.Typer(pretty_exceptions_enable=False)
console = Console(markup=False)
errors = Console(stderr=True, markup=False)


class Renderer(StrEnum):
    """Godot rendering backend for the project."""

    FORWARD_PLUS = "forward+"
    MOBILE = "mobile"
    COMPATIBILITY = "compatibility"


def run(*args: str | Path, cwd: Path) -> None:
    """Printing a command to the console and run it with `subprocess`.

    Raises:
        CalledProcessError: on nonzero exit.

    """
    console.print(f"+ {shlex.join(str(arg) for arg in args)}", style="dim")
    subprocess.run([str(arg) for arg in args], cwd=cwd, check=True)


def project_slug(name: str) -> tuple[str, str]:
    """Generate a project slug from a project name.

    Keeps user-facing titles separate from filesystem and Rust identifiers.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError(
            "Project name must contain at least one ASCII letter or digit."
        )
    # A prefix also avoids Rust keywords and Cargo-reserved package names.
    return slug, "game_" + slug.replace("-", "_")


def _crate_version_tuple(crate_version: str) -> tuple[int, ...]:
    return tuple(map(int, crate_version.split(".")))


def _needs_llvm_for_custom_api(crate_version: str) -> bool:
    """godot 0.5.3 switched api-custom to JSON-based codegen without bindgen/LLVM."""
    return _crate_version_tuple(crate_version) < (0, 5, 3)


def normalize_godot_version(godot_version: str) -> str:
    """Validate and normalize a Godot 4.2+ version string."""
    number = r"(?:0|[1-9][0-9]*)"
    if not re.fullmatch(rf"4\.{number}(?:\.{number})?", godot_version):
        raise ValueError("Godot version must be 4.MINOR or 4.MINOR.PATCH, e.g. 4.8.")
    parts = godot_version.split(".")
    if int(parts[1]) < 2:
        raise ValueError("This scaffold requires Godot 4.2 or newer.")
    # Patch zero uses the minor-level version (4.8, not 4.8.0).
    if len(parts) == 3 and parts[2] == "0":
        return ".".join(parts[:2])
    return godot_version


def find_godot_binary() -> Path | None:
    """Locate a local Godot executable on PATH or the standard macOS app bundle."""
    for candidate in ("godot4", "godot"):
        found = shutil.which(candidate)
        if found is not None:
            return Path(found)
    if (
        sys.platform == "darwin"
        and _MACOS_GODOT_APP.is_file()
        and os.access(_MACOS_GODOT_APP, os.X_OK)
    ):
        return _MACOS_GODOT_APP
    return None


def _crate_features(crate_version: str) -> dict[str, list[str]]:
    """Fetch the published features for one stable, non-yanked crate release."""
    number = r"(?:0|[1-9][0-9]*)"
    if not re.fullmatch(rf"{number}\.{number}\.{number}", crate_version):
        raise ValueError(
            f"Godot crate version must be an exact stable release, e.g. {DEFAULT_CRATE_VERSION}."
        )
    try:
        with urlopen("https://index.crates.io/go/do/godot", timeout=20) as response:
            releases = [json.loads(line) for line in response if line.strip()]
    except (OSError, URLError, ValueError) as error:
        raise ValueError(
            f"Could not verify versions with crates.io: {error}"
        ) from error
    release = next(
        (release for release in releases if release["vers"] == crate_version), None
    )
    if release is None:
        raise ValueError(f"godot crate {crate_version} is not published on crates.io.")
    if release["yanked"]:
        raise ValueError(
            f"godot crate {crate_version} is yanked; choose another release."
        )
    return release["features"] | release.get("features2", {})


def _supported_api_list(features: dict[str, list[str]]) -> str:
    return ", ".join(
        feature.removeprefix("api-").replace("-", ".")
        for feature in features
        if feature.startswith("api-4-")
    )


def validate_versions(
    crate_version: str,
    godot_version: str,
    double_precision: bool,
    *,
    features: dict[str, list[str]] | None = None,
    use_custom_api: bool = False,
) -> str:
    """Verify published Cargo features before creating any project files."""
    godot_version = normalize_godot_version(godot_version)
    if features is None:
        features = _crate_features(crate_version)
    if double_precision or use_custom_api:
        if double_precision and "double-precision" not in features:
            raise ValueError(
                f"godot crate {crate_version} does not support double-precision."
            )
        if "api-custom" not in features:
            raise ValueError(
                f"godot crate {crate_version} does not support api-custom."
            )
        return godot_version

    api_feature = "api-" + godot_version.replace(".", "-")
    if api_feature not in features:
        supported = _supported_api_list(features)
        raise ValueError(
            f"godot crate {crate_version} does not support Godot API {godot_version}. "
            f"Supported API versions: {supported or 'none'}."
        )
    return godot_version


def validate_engine(
    binary: Path,
    godot_version: str | None,
    *,
    double_precision: bool,
) -> tuple[Path, str]:
    """Inspect a local Godot executable and verify its version, status, and precision."""
    binary = binary.expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="godot-rust-engine-") as directory:
        script = Path(directory) / "verify_engine.gd"
        script.write_text(
            files(resources).joinpath("verify_engine.gd").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        try:
            result = subprocess.run(
                [
                    str(binary),
                    "--headless",
                    "--path",
                    directory,
                    "--script",
                    str(script),
                ],
                cwd=directory,
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError(
                f"Could not inspect Godot engine {binary}: {error}"
            ) from error
    prefix = "GODOT_RUST_SCAFFOLD:"
    for line in result.stdout.splitlines():
        if line.startswith(prefix):
            info = json.loads(line.removeprefix(prefix))
            break
    else:
        raise ValueError(
            f"Godot engine {binary} did not report its version and precision."
        )
    reported = info.get("version")
    status = info.get("status")
    is_double = info.get("double")
    if type(reported) is not str or type(is_double) is not bool:
        raise ValueError(
            f"Godot engine {binary} returned an incomplete version report."
        )
    if godot_version is not None:
        expected = (
            godot_version if godot_version.count(".") == 2 else godot_version + ".0"
        )
        if reported != expected or status != "stable":
            raise ValueError(
                f"Godot engine must match --godot-version {expected} (stable); "
                f"found {reported} ({status})."
            )
    elif status != "stable":
        raise ValueError(
            f"Godot engine must be a stable release (4.2+); found {reported} ({status})."
        )
    normalized = normalize_godot_version(reported)
    if double_precision and not is_double:
        raise ValueError("Custom Godot engine must be compiled with precision=double.")
    if not double_precision and is_double:
        raise ValueError(
            "Godot engine was compiled with precision=double; "
            "pass --double-precision or select a single-precision engine."
        )
    return binary, normalized


def _prompt_godot_binary(*, double_precision: bool, detected: Path | None) -> Path:
    if double_precision:
        raw = Prompt.ask("Custom Godot executable", console=console)
    elif detected is not None:
        raw = Prompt.ask("Godot executable", default=str(detected), console=console)
    else:
        raw = Prompt.ask("Godot executable", console=console)
    raw = raw.strip()
    if not raw:
        raise ValueError("Godot executable path cannot be empty.")
    return Path(raw)


def create_project(
    name: str,
    parent: Path,
    *,
    crate_version: str,
    godot_version: str,
    double_precision: bool,
    godot_bin: Path | None,
    renderer: Renderer,
) -> Path:
    """Create a new Godot + Rust project in a sibling godot/ and rust/ layout.

    Args:
        name: Project title; used for the Godot project and Rust crate.
        parent: Existing directory to create the project in.
        crate_version: Exact stable godot crate release on crates.io.
        godot_version: Godot API/minimum runtime version (4.MINOR or 4.MINOR.PATCH).
        double_precision: Use f64 real; requires --godot-bin for api-custom.
        godot_bin: Optional Godot executable for api-custom matching --godot-version.
        renderer: Godot rendering backend for the project.

    Raises:
        ValueError: on invalid arguments or missing commands.
    """
    slug, crate = project_slug(name)
    renderer_feature, rendering_method = {
        Renderer.FORWARD_PLUS: ("Forward Plus", "forward_plus"),
        Renderer.MOBILE: ("Mobile", "mobile"),
        Renderer.COMPATIBILITY: ("GL Compatibility", "gl_compatibility"),
    }[renderer]
    for tool in ("cargo", "git"):
        if shutil.which(tool) is None:
            raise ValueError(
                f"Required command not found: {tool}. Install it and retry."
            )
    if not parent.is_dir():
        raise ValueError(f"Parent directory does not exist: {parent}")

    use_custom_api = double_precision or godot_bin is not None
    root = parent / slug
    # Atomic mkdir: never reuse or overwrite an existing project, even a symlink.
    root.mkdir()
    try:
        console.rule("Step 4 · Create project files")
        run("git", "init", cwd=root)
        run(
            "cargo",
            "new",
            "rust",
            "--lib",
            "--name",
            crate,
            "--edition",
            "2021",
            "--vcs",
            "none",
            cwd=root,
        )
        godot = root / "godot"
        environment = Environment(
            undefined=StrictUndefined,
            autoescape=False,
            keep_trailing_newline=True,
            trim_blocks=True,
        )
        resource_root = files(resources)
        for resource_name, destination in (
            ("Cargo.toml.j2", "rust/Cargo.toml"),
            ("lib.rs", "rust/src/lib.rs"),
            ("config.toml.j2", "rust/.cargo/config.toml"),
            ("gitignore", ".gitignore"),
            ("project.godot.j2", "godot/project.godot"),
            ("main.tscn", "godot/main.tscn"),
            ("game.gdextension.j2", "godot/game.gdextension"),
            ("extension_list.cfg", "godot/.godot/extension_list.cfg"),
            ("rust_build/plugin.cfg", "godot/addons/rust_build/plugin.cfg"),
            ("rust_build/plugin.gd", "godot/addons/rust_build/plugin.gd"),
        ):
            content = resource_root.joinpath(resource_name).read_text(encoding="utf-8")
            if resource_name.endswith(".j2"):
                content = environment.from_string(content).render(
                    crate=crate,
                    project_name_literal=json.dumps(name, ensure_ascii=False),
                    crate_version=crate_version,
                    godot_version=godot_version,
                    godot_minor_version=".".join(godot_version.split(".")[:2]),
                    renderer_feature=renderer_feature,
                    rendering_method=rendering_method,
                    mobile_rendering_method=(
                        "mobile"
                        if renderer == Renderer.FORWARD_PLUS
                        else rendering_method
                    ),
                    api_feature=(
                        "api-custom"
                        if use_custom_api
                        else "api-" + godot_version.replace(".", "-")
                    ),
                    double_precision=double_precision,
                    godot_bin=godot_bin,
                    godot_bin_literal=json.dumps(str(godot_bin), ensure_ascii=False),
                    godot_bin_env=(
                        "GDRUST_GODOT_BIN"
                        if _crate_version_tuple(crate_version) >= (0, 5, 0)
                        else "GODOT4_BIN"
                    ),
                )
            path = root / destination
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        console.rule("Step 5 · Build Rust extension")
        run(
            "cargo",
            "build",
            "--target-dir",
            root / "rust" / "target",
            cwd=root / "rust",
        )
    except (OSError, subprocess.CalledProcessError, KeyboardInterrupt):
        errors.print(
            f"Setup did not finish. Files are preserved at {root}.", style="red"
        )
        errors.print(
            "Fix the reported error. If all files were generated, rebuild with "
            "cargo build from rust/.\n"
            "To regenerate, choose a new name or move the incomplete directory."
        )
        raise
    console.print(
        f"\nCreated {root}\n"
        f"Open {godot / 'project.godot'} in Godot {godot_version}+ and press F6/F5.\n"
        "The Output panel should say: Hello from Rust! Your GDExtension is running.\n\n"
        "Rebuild in Godot: click Build Rust; see the Rust Build bottom panel.\n"
        f"Rebuild: cd {shlex.quote(str(root / 'rust'))} && cargo build\n"
        "Release: cargo build --release (from rust/)\n"
        "Commit Cargo.lock; generated caches and build output are ignored.\n"
        "These paths use the native Cargo target. Custom targets/target directories\n"
        "require matching .gdextension paths. For export, move libraries inside godot/."
    )
    return root


@app.command()
def main(
    ctx: typer.Context,
    name: Annotated[
        str | None, typer.Argument(help="Project title; prompted when omitted.")
    ] = None,
    parent: Annotated[
        Path | None,
        typer.Option(
            "--parent", help="Existing destination directory; prompted when omitted."
        ),
    ] = None,
    godot_crate_version: Annotated[
        str,
        typer.Option(
            "--godot-crate-version",
            help="Exact stable godot crate release on crates.io.",
        ),
    ] = DEFAULT_CRATE_VERSION,
    godot_version: Annotated[
        str,
        typer.Option(
            "--godot-version",
            help="Godot API/minimum runtime version (4.MINOR or 4.MINOR.PATCH; 4.8 prompted by default).",
        ),
    ] = DEFAULT_GODOT_VERSION,
    double_precision: Annotated[
        bool,
        typer.Option(
            "--double-precision",
            help="Use f64 real; requires --godot-bin for api-custom.",
        ),
    ] = False,
    godot_bin: Annotated[
        Path | None,
        typer.Option(
            "--godot-bin",
            help="Godot executable for api-custom matching --godot-version exactly.",
        ),
    ] = None,
    renderer: Annotated[
        Renderer,
        typer.Option("--renderer", help="Godot rendering backend."),
    ] = Renderer.FORWARD_PLUS,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip prompts; requires NAME and --parent."),
    ] = False,
) -> None:
    """Create a Rust + Godot project, wire its extension, and build it."""
    console.print(
        Panel(
            "Godot + Rust project setup\n"
            "Sibling godot/ and rust/ directories · Godot 4.2–4.8 · Rust 1.94+\n"
            "Git and Cargo must be installed; the first build needs crates.io access.",
            title="godot-rust-scaffold",
            border_style="cyan",
        )
    )
    try:
        if yes and (name is None or parent is None):
            raise ValueError(
                "--yes requires NAME and --parent so setup never waits for input."
            )
        console.rule("Step 1 · Name your project")
        name = (
            name if name is not None else Prompt.ask("Project name", console=console)
        ).strip()
        if not name or any(ord(char) < 32 for char in name):
            raise ValueError("Use a nonempty project name without control characters.")
        slug, crate = project_slug(name)

        console.rule("Step 2 · Choose a destination")
        if parent is None:
            parent = Path(
                Prompt.ask("Parent directory", default=str(Path.cwd()), console=console)
            )
        parent = parent.expanduser().resolve()
        if not parent.is_dir():
            raise ValueError(f"Parent directory does not exist: {parent}")
        root = parent / slug
        if root.exists() or root.is_symlink():
            raise ValueError(f"Destination already exists; nothing was changed: {root}")

        if yes and double_precision and godot_bin is None:
            raise ValueError("--double-precision requires --godot-bin PATH.")

        features = None
        if not yes:
            console.rule("Choose project settings")
            source = ctx.get_parameter_source("renderer")
            if source is not None and source.name == "DEFAULT":
                renderer = Renderer(
                    questionary.select(
                        "Renderer",
                        choices=[choice.value for choice in Renderer],
                        default=renderer.value,
                    ).unsafe_ask()
                )
            source = ctx.get_parameter_source("double_precision")
            if source is not None and source.name == "DEFAULT":
                double_precision = (
                    questionary.select(
                        "Precision (f32 single / f64 double; double needs a custom engine)",
                        choices=["single", "double"],
                        default="single",
                    ).unsafe_ask()
                    == "double"
                )
            source = ctx.get_parameter_source("godot_version")
            if source is not None and source.name == "DEFAULT":
                features = _crate_features(godot_crate_version)
                prebuilt_versions = sorted(
                    (
                        feature.removeprefix("api-").replace("-", ".")
                        for feature in features
                        if re.fullmatch(r"api-4-\d+(?:-\d+)?", feature)
                        and int(feature.split("-")[2]) >= 2
                    ),
                    key=lambda version: tuple(map(int, version.split("."))),
                )
                has_custom = "api-custom" in features
                choices = [
                    questionary.Choice(title=version, value=version)
                    for version in prebuilt_versions
                ]
                if (
                    DEFAULT_INTERACTIVE_GODOT_VERSION not in prebuilt_versions
                    and has_custom
                ):
                    choices.append(
                        questionary.Choice(
                            title=(
                                f"{DEFAULT_INTERACTIVE_GODOT_VERSION} "
                                "(api-custom · local Godot binary)"
                            ),
                            value=DEFAULT_INTERACTIVE_GODOT_VERSION,
                        )
                    )
                if has_custom:
                    choices.append(
                        questionary.Choice(
                            title="custom (other local Godot binary)",
                            value=_CUSTOM_API_CHOICE,
                        )
                    )
                if not choices:
                    raise ValueError(
                        f"godot crate {godot_crate_version} has no supported Godot APIs."
                    )
                if (
                    DEFAULT_INTERACTIVE_GODOT_VERSION in prebuilt_versions
                    or has_custom
                ):
                    default_choice = DEFAULT_INTERACTIVE_GODOT_VERSION
                elif DEFAULT_GODOT_VERSION in prebuilt_versions:
                    default_choice = DEFAULT_GODOT_VERSION
                else:
                    default_choice = prebuilt_versions[-1]
                godot_version = questionary.select(
                    "Godot API version",
                    choices=choices,
                    default=default_choice,
                ).unsafe_ask()

        requested_version: str | None = (
            None
            if godot_version == _CUSTOM_API_CHOICE
            else normalize_godot_version(godot_version)
        )
        if features is None:
            features = _crate_features(godot_crate_version)
        prebuilt_feature = (
            None
            if requested_version is None
            else "api-" + requested_version.replace(".", "-")
        )
        has_prebuilt = prebuilt_feature is not None and prebuilt_feature in features
        use_custom_api = double_precision or godot_bin is not None or not has_prebuilt

        if use_custom_api:
            if (
                not double_precision
                and godot_bin is None
                and not has_prebuilt
                and requested_version is not None
                and "api-custom" not in features
            ):
                validate_versions(
                    godot_crate_version,
                    requested_version,
                    False,
                    features=features,
                    use_custom_api=False,
                )
            validate_versions(
                godot_crate_version,
                requested_version or DEFAULT_GODOT_VERSION,
                double_precision,
                features=features,
                use_custom_api=True,
            )

            if godot_bin is None:
                if (
                    not double_precision
                    and not has_prebuilt
                    and requested_version is not None
                ):
                    console.print(
                        f"Note: godot {godot_crate_version} does not publish "
                        f"{prebuilt_feature} yet; enabling api-custom with your local "
                        f"Godot {requested_version} executable until official "
                        f"{requested_version} support is released.",
                        style="yellow",
                    )
                if double_precision:
                    llvm_note = (
                        " and LLVM/libclang"
                        if _needs_llvm_for_custom_api(godot_crate_version)
                        else ""
                    )
                    console.print(
                        "Double precision requires Godot built with precision=double"
                        f"{llvm_note}. The engine must match the API version exactly."
                    )
                    godot_bin = _prompt_godot_binary(
                        double_precision=True, detected=None
                    )
                else:
                    detected = find_godot_binary()
                    if not yes:
                        godot_bin = _prompt_godot_binary(
                            double_precision=False, detected=detected
                        )
                    elif detected is not None:
                        godot_bin = detected
                    else:
                        supported = _supported_api_list(features)
                        raise ValueError(
                            f"godot crate {godot_crate_version} does not publish "
                            f"{prebuilt_feature}. Pass --godot-bin PATH (or install "
                            f"Godot {requested_version} on PATH) to build with "
                            f"api-custom, or choose a prebuilt API: "
                            f"{supported or 'none'}."
                        )

            godot_bin, godot_version = validate_engine(
                godot_bin, requested_version, double_precision=double_precision
            )
        else:
            assert requested_version is not None
            godot_version = validate_versions(
                godot_crate_version,
                requested_version,
                False,
                features=features,
                use_custom_api=False,
            )

        console.rule("Step 3 · Review")
        bindings_summary = f"godot {godot_crate_version} · API {godot_version}"
        if use_custom_api:
            bindings_summary += " (api-custom)"
        summary = Table(show_header=False, box=None)
        for label, value in (
            ("Project", name),
            ("Directory", str(root)),
            ("Rust crate", crate),
            ("Bindings", bindings_summary),
            ("Precision", "double (f64)" if double_precision else "single (f32)"),
            ("Renderer", renderer.value),
            (
                "Actions",
                "Initialize Git, create files, download dependencies, build extension",
            ),
        ):
            summary.add_row(label, value)
        console.print(summary)
        if use_custom_api:
            notes: list[str] = []
            if double_precision:
                notes.append(f"Custom double-precision engine: {godot_bin}")
                notes.append(
                    "Rebuilds use this engine; standard Godot downloads are incompatible."
                )
            else:
                notes.append(f"Using api-custom with Godot executable: {godot_bin}")
                if not has_prebuilt:
                    notes.append(
                        f"godot {godot_crate_version} does not publish prebuilt "
                        f"api-{godot_version.replace('.', '-')} yet; api-custom is "
                        f"enabled until official {godot_version} support is released."
                    )
                notes.append("Rebuilds use this engine.")
            if _needs_llvm_for_custom_api(godot_crate_version):
                notes.append(
                    "Building api-custom with godot < 0.5.3 requires LLVM/libclang."
                )
            console.print("\n".join(notes), style="yellow")
        if not yes and not Confirm.ask(
            "Create this project?", default=True, console=console
        ):
            console.print("Cancelled. No files were created.")
            raise typer.Exit()
        create_project(
            name,
            parent,
            crate_version=godot_crate_version,
            godot_version=godot_version,
            double_precision=double_precision,
            godot_bin=godot_bin,
            renderer=renderer,
        )
    except (ValueError, OSError, subprocess.CalledProcessError, EOFError) as error:
        errors.print(f"Error: {error}", style="red")
        raise typer.Exit(code=1) from None
    except KeyboardInterrupt:
        errors.print("\nCancelled.", style="yellow")
        raise typer.Exit(code=130) from None
    console.print(
        "Setup complete. Open godot/project.godot and press F5.", style="green"
    )
