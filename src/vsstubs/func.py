import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime
from logging import getLogger
from os import PathLike
from pathlib import Path
from types import NoneType
from typing import IO, Any

from rich.console import Console

from .stubs import (
    construct_implementation,
    get_implementations_from_input,
    load_plugins,
    retrieve_plugins,
    write_implementations,
    write_plugins_bound,
)
from .template import get_template
from .types import Implementation, parse_type
from .utils import _get_cores, _get_default_stubs_path, _index_by_namespace, register_destroy_cbs, running_via_cli

log, console = getLogger(__name__), Console(stderr=True)


@register_destroy_cbs()
def output_stubs(
    input_file: str | PathLike[str] | IO[str] | None,
    output: str | PathLike[str] | IO[str] | None,
    wheel: bool = False,
    template: bool = False,
    load: Sequence[str | PathLike[str]] | None = None,
    update: bool = False,
    add: set[str] | None = None,
    remove: set[str] | None = None,
) -> None:
    """
    Generate or update VapourSynth stub output.

    This function creates a `.pyi` stub file based on an existing stub, a blank template,
    or additional plugin definitions.
    It can also validate stubs against newly detected plugins or signatures.
    When `wheel` is enabled, the generated stubs are packaged as an installable
    `vapoursynth-stubs` wheel instead of being written as a standalone `.pyi` file.

    Args:
        input_file: Optional path to an existing `.pyi` file to use as the base for generating stubs.
            If None, a new stub is created from scratch.
        output: Path where generated output should be written.
            Without `wheel`, this is the target `.pyi` file,
            or the default installed `vapoursynth-stubs/__init__.pyi` when omitted.
            With `wheel`, this is the directory where the wheel should be built;
            if omitted, a temporary directory is created.
        template: If True, generate a blank template with no existing plugins
            unless explicitly provided via `load` or `add`.
        wheel: If True, build an installable `vapoursynth-stubs` wheel and print its path to stdout.
            This is intended for callers that want to pass the generated wheel directly to `pip`.
        load: One or more paths to plugin definitions (either directories or individual library files)
            to be included in the stubs.
        update: If True, only update the current stubs from the input_file.
        add: A set of plugin names to add or update in the stubs.
        remove: A set of plugin names to remove from the stubs.
    """
    if not running_via_cli():
        console.quiet = True

    if load:
        console.print(f"Loading plugins from: {load}")
        plugins_to_add = load_plugins(load)
        add = plugins_to_add if not add else add | plugins_to_add

    cores = _get_cores()
    pinters = retrieve_plugins(cores)

    if input_file:
        tmpl = (
            Path(input_file).read_text()
            if isinstance(input_file, (str, PathLike)) and not isinstance(input_file, IO)
            else input_file.read()
        )
        if isinstance(tmpl, bytes):
            raise NotImplementedError
        implementations = get_implementations_from_input(tmpl)

        if update:
            impl_ns = [i.namespace for i in implementations]
            console.print(f"Found {len(impl_ns)} plugins to update: {impl_ns}")
            implementations = [construct_implementation(pinter) for pinter in pinters if pinter.namespace in impl_ns]

    elif template:
        tmpl = get_template()
        implementations = list[Implementation]()
    elif update:
        raise ValueError("You must provide a input file when checking or updating the stubs")
    else:
        tmpl = get_template()
        implementations = [construct_implementation(pinter) for pinter in pinters]

    if add or remove:
        impl_map = _index_by_namespace(implementations)

        log.debug("add: %s", add)
        log.debug("remove: %s", remove)

        warn_msg = '[yellow]"{ns}" isn\'t a valid plugin namespace.[/yellow]'

        if add:
            pinters_map = _index_by_namespace(pinters)

            for ns in add:
                if ns not in pinters_map:
                    console.print(warn_msg.format(ns=ns))
                    continue

                impl_map[ns] = construct_implementation(pinters_map[ns])

        if remove:
            for ns in remove:
                if ns not in impl_map:
                    console.print(warn_msg.format(ns=ns))
                    continue

                del impl_map[ns]

        implementations = list(impl_map.values())

    log.debug("parse_type: %s", parse_type.cache_info())

    tmpl = write_implementations(implementations, tmpl)
    tmpl = write_plugins_bound(implementations, tmpl)

    log.debug("output: %r", output)

    if isinstance(output, (str, PathLike, NoneType)) and not isinstance(output, IO):
        if wheel:
            output_dir = Path(output or tempfile.mkdtemp(prefix="vsstubs_"))

            if output_dir.exists() and not output_dir.is_dir():
                console.print(f"[red]Error: Output path '{output_dir}' is not a directory.[/red]")
                return

            try:
                wheel_path = build_wheel(output_dir, tmpl)
                print(wheel_path, file=sys.stdout)
                console.print(f"[green]Wheel built successfully at:[/green] {wheel_path}")
            except Exception as e:  # ruff: ignore[catch-exception-or-base-exception]
                console.print(f"[red]Error building wheel: {e}[/red]")
                return
        else:
            output_path = Path(output) if output else _get_default_stubs_path()
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(tmpl)
            console.print("[green]Done![/green]")
            console.print(f"Stub written to {output_path}")
    elif isinstance(output, IO) and not isinstance(output, (str, PathLike, NoneType)):
        output.write(tmpl)
        console.print("[green]Done![/green]")
    else:
        raise NotImplementedError


@register_destroy_cbs()
def check_stubs(input_file: str | PathLike[str] | IO[str]) -> dict[str, list[str]]:
    """
    Check VapourSynth stubs.

    Args:
        input_file: Existing `.pyi` file to use as the base for checking stubs.
    """
    if not running_via_cli():
        console.quiet = True

    cores = _get_cores()
    pinters = retrieve_plugins(cores)

    tmpl = (
        Path(input_file).read_text()
        if isinstance(input_file, (str, PathLike)) and not isinstance(input_file, IO)
        else input_file.read()
    )
    if isinstance(tmpl, bytes):
        raise NotImplementedError
    implementations = get_implementations_from_input(tmpl)

    old_impl = _index_by_namespace(implementations)
    new_impl = _index_by_namespace(construct_implementation(pinter) for pinter in pinters)

    old_keys, new_keys = set(old_impl), set(new_impl)

    only_old = old_keys - new_keys
    only_new = new_keys - old_keys

    if only_old or only_new:
        if only_old:
            console.print(f"[yellow]Plugin(s) only in input file: {', '.join(sorted(only_old))}[/yellow]")
        if only_new:
            console.print(f"[yellow]New plugin(s) to be added: {' '.join(sorted(only_new))}[/yellow]")
    else:
        console.print("[green]Stubs are up to date![/green]")

    modified = [ns for ns in sorted(old_keys & new_keys) if _compare_plugins(old_impl[ns], new_impl[ns], ns)]

    return {"old": list(only_old), "new": list(only_new), "modified": modified}


@register_destroy_cbs()
def list_plugins(
    input_file: str | PathLike[str] | IO[str] | None = None, load: Sequence[str | PathLike[str]] | None = None
) -> list[dict[str, str]]:
    """
    List available VapourSynth plugins or plugin stubs present in an input file.

    Args:
        input_file: Optional path to an existing `.pyi` file. If provided, lists installed stub namespaces.
        load: Optional plugin directory or library paths to load before listing available plugins.
    """
    if not running_via_cli():
        console.quiet = True

    if input_file:
        tmpl = (
            Path(input_file).read_text()
            if isinstance(input_file, (str, PathLike)) and not isinstance(input_file, IO)
            else input_file.read()
        )
        if isinstance(tmpl, bytes):
            raise NotImplementedError
        implementations = get_implementations_from_input(tmpl)
        return [
            {"namespace": impl.namespace, "description": impl.description}
            for impl in sorted(implementations, key=lambda i: i.namespace)
        ]

    if load:
        load_plugins(load)

    cores = _get_cores()
    pinters = retrieve_plugins(cores)
    return [
        {"namespace": pinter.namespace, "description": pinter.description}
        for pinter in sorted(pinters, key=lambda p: p.namespace)
    ]


def _compare_plugins(old: Implementation, new: Implementation, ns: str) -> bool:
    checks: list[tuple[str, Any, Any]] = [
        ("functions", dict(old.functions), dict(new.functions)),
        ("description", old.description, new.description),
        ("extra types", old.extra_types, new.extra_types),
    ]
    has_diff = False
    for field, old_val, new_val in checks:
        if old_val != new_val:
            console.print(f'For the plugin {ns}, the "{field}" differ.')
            has_diff = True
    return has_diff


_PYPROJECT_TOML = """
[build-system]
requires = ["uv_build>=0.11.7,<0.12.0"]
build-backend = "uv_build"

[project]
name = "vapoursynth-stubs"
version = "{version}"
"""


def build_wheel(path: Path, tmpl: str) -> str:
    import importlib.metadata
    import shutil

    import build
    import packaging.version

    src = path / "build_src"
    if src.exists():
        shutil.rmtree(src)
    src.mkdir(parents=True)

    try:
        v = packaging.version.parse(importlib.metadata.version("vsstubs"))
        d = datetime.now().astimezone()
        pyproject = _PYPROJECT_TOML.format(version=f"{v.base_version}.{d.strftime('%Y%m%d%H%M%S')}")
        (src / "pyproject.toml").write_text(pyproject)

        module = src / "src" / "vapoursynth-stubs"
        module.mkdir(parents=True)

        (module / "__init__.pyi").write_text(tmpl)

        return build.ProjectBuilder(src).build("wheel", path)
    finally:
        shutil.rmtree(src, ignore_errors=True)
