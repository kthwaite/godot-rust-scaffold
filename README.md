# godot-rust-scaffold

CLI for creating a Rust + Godot project using the [godot-rust book’s recommended layout](https://godot-rust.github.io/book/intro/hello-world.html).

## Requirements

- [uv](https://docs.astral.sh/uv/) and Python 3.12+
- Git and Rust 1.94+ (including Cargo)
- Internet access to the crates.io index for version verification and dependencies
- Godot at least as new as the selected API version (Godot 4.8 supported; `4.7` prebuilt default in `--yes` mode, `4.8` prompted by default interactively)

## Install and run

Install from local clone:

```sh
uv tool install .
```

Or directly from git:

```sh
uv tool install git+https://github.com/kthwaite/godot-rust-scaffold
```

By default the CLI runs interactively, prompting for a name, destination, renderer,
precision, API version, and confirmation; existing project directories won't be
overwritten.

```sh
godot-rust-scaffold
```

Use the ↑/↓ arrow keys to highlight a choice, then Enter to select it. Each picker
starts on its default; Ctrl+C cancels setup before any project files are created.

- **Renderer:** `forward+` (default), `mobile`, or `compatibility`.
- **Precision:** `single` (f32, default) or `double` (f64).
- **Godot API version:** published prebuilt API versions supported by the selected
  `godot` crate (fetched from crates.io), plus `4.8 (api-custom · local Godot binary)`
  when `api-4-8` is not yet published and `custom (other local Godot binary)`. Defaults
  to `4.8` when prompted (using `api-custom` until an official `godot` crate release
  publishes `api-4-8`, then switching to prebuilt `api-4-8` automatically).

Explicit `--renderer`, `--double-precision`, and `--godot-version` options skip
their respective selection prompts. Whenever `api-custom` is used (including Godot 4.8
before prebuilt `api-4-8` is published, or double precision), the CLI verifies the
local Godot executable before creating any files. For single precision, it auto-detects
`godot4` / `godot` on `PATH` (or `/Applications/Godot.app/Contents/MacOS/Godot` on
macOS) unless `--godot-bin` is supplied.

Noninteractive mode skips all prompts and keeps the defaults for omitted settings
(`forward+`, `godot 0.5.6`, prebuilt `api-4-7` so no local Godot binary is required;
parent dir must already exist):

```sh
godot-rust-scaffold "My Game" --parent ~/Projects --yes
```

To target Godot 4.8 noninteractively:

```sh
godot-rust-scaffold "My Game" --parent ~/Projects --yes --godot-version 4.8
```

## Rendering backend

Use `--renderer` in either interactive or noninteractive mode, or choose from the
interactive list. Forward+ is the default; unknown choices are rejected before setup
starts.

```sh
godot-rust-scaffold "My Game" --parent ~/Projects --yes --renderer compatibility
```

| Choice          | Desktop renderer                   | Mobile override                    |
| --------------- | ---------------------------------- | ---------------------------------- |
| `forward+`      | Forward+ (`forward_plus`)          | Mobile (`mobile`)                  |
| `mobile`        | Mobile (`mobile`)                  | Mobile (`mobile`)                  |
| `compatibility` | Compatibility (`gl_compatibility`) | Compatibility (`gl_compatibility`) |

The selection sets the feature tag and both rendering-method settings in
`godot/project.godot`. Forward+ keeps Godot's standard Mobile override for mobile
devices; choosing Mobile explicitly also selects it on desktop.

## Versions and precision

Options work in both interactive and noninteractive mode:

```sh
godot-rust-scaffold "My Game" --parent ~/Projects --yes \
  --godot-crate-version 0.5.6 --godot-version 4.8
```

| Option                  | Default    | Meaning                                                                                                                                      |
| ----------------------- | ---------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `--godot-crate-version` | `0.5.6`    | Exact stable release of the `godot` Rust crate; pinned with `=` in Cargo.toml.                                                               |
| `--godot-version`       | `4.7` (`4.8` prompted) | Godot API level and minimum runtime version; sets the Cargo `api-*` feature, project version, and `.gdextension` compatibility minimum.      |
| `--double-precision`    | Off        | Enables the crate's `double-precision` feature, making `godot::builtin::real` an `f64` instead of `f32`.                                     |
| `--godot-bin`           | Auto/Unset | Godot executable for `api-custom` matching the selected version and precision exactly (required with `--double-precision --yes`).            |

Before creating files, the CLI checks the [crates.io index](https://index.crates.io/go/do/godot)
for a published, non-yanked crate release and the requested features. Invalid or
unsupported combinations, or a failed registry lookup, stop setup without creating
the project. Cargo version ranges and prereleases are not accepted.

Godot versions use `4.MINOR` or `4.MINOR.PATCH`, with a minimum of 4.2. Patch zero
is normalized to the minor API (`4.8.0` becomes `4.8`). The project's feature tag uses
the minor version, while `.gdextension` retains any requested nonzero patch minimum.
See [godot-rust's API version guidance](https://godot-rust.github.io/book/toolchain/godot-version.html).

### Godot 4.8 and `api-custom`

**Until a published `godot` crate release includes `api-4-8`, targeting Godot 4.8
enables `godot`'s `api-custom` feature** using your local Godot 4.8 executable:

- In interactive mode, Godot `4.8` is the default API choice and prompts for your
  local Godot executable (pre-filled when `godot4`/`godot` is on `PATH` or installed at
  `/Applications/Godot.app` on macOS).
- In `--yes` mode, `--godot-version 4.7` (the default) uses prebuilt `api-4-7`—which
  runs cleanly in Godot 4.8 with hot reload and requires no local Godot binary at
  scaffold time. Passing `--godot-version 4.8` enables `api-custom` with your local
  Godot 4.8 executable (auto-detected or via `--godot-bin`).
- Once a newer `godot` crate release publishes `api-4-8` on crates.io, passing that
  `--godot-crate-version` automatically uses prebuilt `api-4-8` without `api-custom`.

When `api-custom` is used, the CLI runs a bundled headless script in the engine before
creating any files to verify its exact stable version (`--godot-version 4.8` expects
`4.8.0`; use `4.8.1` for a `4.8.1` engine) and precision (`single` vs `double`), then
saves the absolute engine path in `rust/.cargo/config.toml` (`GDRUST_GODOT_BIN`, or
`GODOT4_BIN` for crates `< 0.5.0`) so subsequent builds and the in-editor plugin reuse
it. Update `rust/.cargo/config.toml` when moving the project or sharing it with another
developer.

Starting with `godot` `0.5.3` (including the default `0.5.6`), `api-custom` uses
JSON-based code generation and **no longer requires LLVM/libclang**. Older crate
overrides (`< 0.5.3`) still require [LLVM/libclang for `api-custom`](https://godot-rust.github.io/book/intro/setup.html#llvm).

### Double precision

**Double precision requires a Godot editor compiled with `precision=double`.**
Standard Godot downloads are incompatible. The bindings
[require `api-custom` for double precision](https://github.com/godot-rust/gdext/blob/v0.5.6/godot/src/lib.rs),
so the CLI selects `api-custom` alongside `double-precision`:

```sh
godot-rust-scaffold "Large World" --parent ~/Projects --yes \
  --godot-version 4.8 --double-precision --godot-bin /path/to/godot-double
```

The CLI verifies that the supplied engine matches `--godot-version` exactly (stable)
and was compiled with `precision=double`, and saves its path in
`rust/.cargo/config.toml`. Use the same double-precision engine to run the project.
See also the [crate's precision documentation](https://docs.rs/godot/0.5.6/godot/#cargo-features).

Crate overrides may require a newer Rust toolchain or changes to the starter Rust
code; the final Cargo build checks compilation.

## Build Rust inside Godot

New projects include an enabled GDScript editor plugin in
`godot/addons/rust_build/`. No Python process is needed after scaffolding.

1. Save your Rust source files in your code editor and stop any running game.
2. Click **Build Rust** in Godot's top toolbar.
3. Open the **Rust Build** bottom dock/panel for the result and compiler output.
4. Run the game again to use the rebuilt library.

The plugin uses Godot's `EditorDock` API on Godot 4.6–4.8+ and falls back to
`add_control_to_bottom_panel` on Godot 4.2–4.5. Cargo runs on a worker thread so the
editor stays responsive. Output, including compiler errors, appears when the process
finishes, not as a live stream. Overlapping builds and starting a game during a build
are blocked. This is a manual debug build; pressing Play does not automatically
compile Rust.

The plugin builds the sibling `rust/Cargo.toml`, explicitly loads
`rust/.cargo/config.toml` when present, and writes to `rust/target`. This preserves
the selected API/precision features and any Godot executable configured for
`api-custom` (such as Godot 4.8 or double precision). Custom Cargo targets still need
matching `.gdextension` paths.

The **Cargo executable** field accepts an executable name or an absolute path,
without shell quotes or arguments. It defaults to Cargo under `CARGO_HOME` or
the usual `~/.cargo/bin` location when available, otherwise `cargo` on `PATH`.
The value is saved when building, in Godot's local project metadata under
`.godot/`, not in the shared project configuration.

**A successful build does not mean the editor has reloaded the extension.**
When supported by the engine/bindings combination (including `api-4-7` and
`api-custom` 4.8 in Godot 4.8), Godot's normal hot reload runs after switching away
from the editor and back. Otherwise use **Save & Restart Editor** in the panel to save
scenes and refresh editor classes (for example, older `api-4-2` extensions disable
hot reload in Godot 4.7/4.8). Restarting the game loads the new library independently.
See [godot-rust's reload guidance](https://godot-rust.github.io/book/intro/hello-world.html#the-gdextension-file).

There is no build cancellation: closing the editor or disabling the plugin
while a build is active waits for Cargo to finish. Wait for completion first.
Existing generated projects are not modified by upgrading the CLI; to add the
plugin, copy `addons/rust_build/` from a newly generated project's `godot/`
directory and enable **Rust Build** under **Project → Project Settings → Plugins**.

## Development

Install the project and development dependencies (including pytest and pytest-cov),
then run the test suite:

```sh
uv sync
uv run pytest
```

Measure statement and branch coverage, including uncovered line numbers:

```sh
uv run pytest --cov=godot_rust_scaffold --cov-branch --cov-report=term-missing
```

Tests exercise CLI prompts, validation, generated project settings, destination
protection, and failure recovery using temporary directories. Registry responses
and external commands are mocked; the suite needs no network, Git, Cargo, or Godot.
It does not replace building and running a generated project with the real tools.
