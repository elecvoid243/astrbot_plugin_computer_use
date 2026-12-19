"""Build a relocatable Windows x64 plugin containing its own Python runtime."""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON_VERSION = "3.14.0"
MCP_VERSION = "0.8.8"
DSH_RUNTIME_VERSION = "0.3.0rc2"
DSH_RUNTIME_WHEEL = (
    f"deepseek_harness_runtime_bin-{DSH_RUNTIME_VERSION}-py3-none-win_amd64.whl"
)
DSH_RUNTIME_WHEEL_URL = (
    "https://files.pythonhosted.org/packages/08/8b/"
    "14c50463b89eb3da57555e471ed0a1051a85d4bb48da967fe6538f5c1082/"
    f"{DSH_RUNTIME_WHEEL}"
)
DSH_RUNTIME_WHEEL_SHA256 = (
    "869fa6783aaf9034771276c6550729380be4cb2414c80a53f5443f076ee1884c"
)
DSH_CUA_WINDOWS_VERSION = "0.3.0-rc.2"
DSH_CUA_WINDOWS_TARBALL = f"dsh-cua-windows-{DSH_CUA_WINDOWS_VERSION}.tgz"
DSH_CUA_WINDOWS_URL = (
    "https://registry.npmjs.org/@deepseek-ai/dsh-cua-windows/-/"
    f"{DSH_CUA_WINDOWS_TARBALL}"
)
DSH_CUA_WINDOWS_SHA256 = (
    "0c4e1d3676b1525791ae664994c01075ef81a27215df8cbba37a381c3ef415f1"
)
SOURCE_FILES = (
    "__init__.py",
    "main.py",
    "runtime.py",
    "mcp_entry.py",
    "dsh_entry.py",
    "control_indicator_entry.py",
    "dsh_indicator_plugin.mjs",
    "metadata.yaml",
    "_conf_schema.json",
    "requirements.txt",
    "README.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
    "pyproject.toml",
)


def prepare_dsh_runtime(cache: Path, runtime: Path) -> dict[str, str]:
    """Install the DSH CUA runtime and its helper into the offline runtime tree.

    Args:
        cache: Build download cache directory.
        runtime: Offline runtime directory next to the plugin sources.

    Returns:
        File-name to SHA-256 map for the downloaded build inputs.

    Raises:
        RuntimeError: A downloaded input does not match its pinned SHA-256.
        OSError: A required bundle member is missing or cannot be written.
    """
    wheel = cache / DSH_RUNTIME_WHEEL
    if not wheel.exists() or (
        hashlib.sha256(wheel.read_bytes()).hexdigest() != DSH_RUNTIME_WHEEL_SHA256
    ):
        wheel.write_bytes(fetch_bytes(DSH_RUNTIME_WHEEL_URL))
    if hashlib.sha256(wheel.read_bytes()).hexdigest() != DSH_RUNTIME_WHEEL_SHA256:
        raise RuntimeError(f"DSH runtime wheel checksum mismatch: {wheel.name}")
    tarball = cache / DSH_CUA_WINDOWS_TARBALL
    if not tarball.exists() or (
        hashlib.sha256(tarball.read_bytes()).hexdigest() != DSH_CUA_WINDOWS_SHA256
    ):
        tarball.write_bytes(fetch_bytes(DSH_CUA_WINDOWS_URL))
    if hashlib.sha256(tarball.read_bytes()).hexdigest() != DSH_CUA_WINDOWS_SHA256:
        raise RuntimeError(f"dsh-cua-windows checksum mismatch: {tarball.name}")
    dsh_dir = runtime / "dsh"
    if dsh_dir.exists():
        shutil.rmtree(dsh_dir)
    (dsh_dir / "helper").mkdir(parents=True)
    (dsh_dir / "licenses").mkdir(parents=True)
    wheel_members = {
        "deepseek_harness_runtime/runtime/deepseek-harness-sdk-runtime-win-x64.exe": (
            "deepseek-harness-sdk-runtime-win-x64.exe"
        ),
        "deepseek_harness_runtime/runtime/"
        "deepseek-harness-sdk-runtime-win-x64-rg.exe": (
            "deepseek-harness-sdk-runtime-win-x64-rg.exe"
        ),
        "deepseek_harness_runtime/deepseek-harness-runtime.json": (
            "deepseek-harness-runtime.json"
        ),
    }
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for member, destination in wheel_members.items():
            if member not in names:
                raise RuntimeError(f"DSH runtime wheel member missing: {member}")
            (dsh_dir / destination).write_bytes(archive.read(member))
        for member in archive.namelist():
            if member.startswith(
                f"deepseek_harness_runtime_bin-{DSH_RUNTIME_VERSION}."
                "dist-info/licenses/"
            ):
                target = dsh_dir / "licenses" / Path(member).name
                target.write_bytes(archive.read(member))
    with tarfile.open(tarball, "r:gz") as archive:
        marker = "package/native/bin/win-x64/"
        for member in archive.getmembers():
            if not member.isfile():
                continue
            if member.name.startswith(marker):
                relative = member.name[len(marker) :]
                destination = dsh_dir / "helper" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise RuntimeError(f"Unreadable helper member: {member.name}")
                destination.write_bytes(source.read())
            elif member.name == "package/LICENSE":
                (dsh_dir / "licenses" / "dsh-cua-windows-LICENSE.txt").write_bytes(
                    archive.extractfile(member).read()
                )
    if not (dsh_dir / "helper" / "dsh-cua-windows.exe").is_file():
        raise RuntimeError("The dsh-cua-windows helper was not extracted.")
    return {
        wheel.name: DSH_RUNTIME_WHEEL_SHA256,
        tarball.name: DSH_CUA_WINDOWS_SHA256,
    }


def fetch_bytes(url: str) -> bytes:
    """Read an HTTPS build input with bounded retries for transient failures.

    Args:
        url: Official CPython, PyPI metadata, or PyPI source-archive URL.

    Returns:
        The complete response bytes.

    Raises:
        OSError: All three download attempts fail.
    """
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                return response.read()
        except (OSError, urllib.error.URLError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    raise RuntimeError("Unreachable download retry state.")


def main() -> None:
    """Download build inputs, install locked wheels, and create the offline ZIP.

    Raises:
        RuntimeError: The builder is not running on Windows x64.
        OSError: A download, package install, or archive write fails.
        subprocess.CalledProcessError: A dependency build or validation fails.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-only", action="store_true")
    args = parser.parse_args()
    if sys.platform != "win32" or platform.machine().lower() not in {"amd64", "x86_64"}:
        raise RuntimeError("Build the offline runtime on Windows x64.")
    cache = ROOT / ".build" / "downloads"
    cache.mkdir(parents=True, exist_ok=True)
    runtime = ROOT / "runtime"
    python_dir = runtime / "python"
    site_packages = python_dir / "Lib" / "site-packages"
    site_packages.mkdir(parents=True, exist_ok=True)
    python_zip = cache / f"python-{PYTHON_VERSION}-embed-amd64.zip"
    if not python_zip.exists():
        url = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/{python_zip.name}"
        print(f"Downloading {url}", flush=True)
        partial = python_zip.with_suffix(".zip.part")
        partial.write_bytes(fetch_bytes(url))
        partial.replace(python_zip)
    if not (python_dir / "python.exe").exists():
        with zipfile.ZipFile(python_zip) as archive:
            archive.extractall(python_dir)
    next(python_dir.glob("python*._pth")).write_text(
        "python314.zip\n.\nLib/site-packages\nimport site\n", encoding="utf-8"
    )
    environment = {
        **os.environ,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PYTHONUTF8": "1",
    }
    environment["PIP_INDEX_URL"] = "https://pypi.org/simple"
    # Bootstrap pip only in the isolated runtime; never install into AstrBot.
    if not (site_packages / "pip").exists():
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--dest",
                str(cache),
                "pip==26.2.2",
            ],
            check=True,
            env=environment,
        )
        with zipfile.ZipFile(cache / "pip-26.2.2-py3-none-any.whl") as archive:
            archive.extractall(site_packages)
    executable = str(python_dir / "python.exe")
    wheelhouse = ROOT / ".build" / "wheels"
    wheelhouse.mkdir(exist_ok=True)
    vendor_wheels = ROOT / "scripts" / "wheels"
    vendor_wheels.mkdir(exist_ok=True)
    for wheel in vendor_wheels.glob("*.whl"):
        shutil.copy2(wheel, wheelhouse / wheel.name)
    lock_path = ROOT / "scripts" / "requirements-win-x64.lock"
    if not lock_path.exists():
        subprocess.run(
            [
                executable,
                "-m",
                "pip",
                "wheel",
                "--wheel-dir",
                str(wheelhouse),
                f"windows-mcp=={MCP_VERSION}",
            ],
            check=True,
            env=environment,
        )
        packages = {}
        for wheel in sorted(wheelhouse.glob("*.whl")):
            with zipfile.ZipFile(wheel) as archive:
                name = next(
                    name
                    for name in archive.namelist()
                    if name.endswith(".dist-info/METADATA")
                )
                metadata = email.parser.BytesParser().parsebytes(archive.read(name))
            package = metadata["Name"].lower().replace("_", "-")
            if package in packages:
                raise RuntimeError(
                    f"Multiple wheels found for {package}; use a fresh build directory."
                )
            packages[package] = (
                f"{package}=={metadata['Version']} --hash=sha256:"
                f"{hashlib.sha256(wheel.read_bytes()).hexdigest()}"
            )
        lock_path.write_text("\n".join(packages.values()) + "\n", encoding="utf-8")
    else:
        subprocess.run(
            [
                executable,
                "-m",
                "pip",
                "download",
                "--require-hashes",
                "--only-binary=:all:",
                "--find-links",
                str(wheelhouse),
                "--dest",
                str(wheelhouse),
                "-r",
                str(lock_path),
            ],
            check=True,
            env=environment,
        )
    # Pyperclip currently has only an sdist upstream. Retain the locally built
    # wheel so a clean rebuild can satisfy the exact artifact hash in the lock.
    for wheel in wheelhouse.glob("pyperclip-*.whl"):
        shutil.copy2(wheel, vendor_wheels / wheel.name)
    subprocess.run(
        [
            executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(wheelhouse),
            "--require-hashes",
            "--no-compile",
            "--upgrade",
            "--target",
            str(site_packages),
            "-r",
            str(lock_path),
        ],
        check=True,
        env=environment,
    )
    subprocess.run([executable, "-m", "pip", "check"], check=True, env=environment)
    shutil.copy2(lock_path, runtime / "requirements.lock")
    source_dir = runtime / "third_party_sources"
    source_dir.mkdir(exist_ok=True)
    for package, version in (
        ("Levenshtein", "0.27.5"),
        ("python-Levenshtein", "0.27.5"),
        ("fuzzywuzzy", "0.18.0"),
    ):
        metadata_path = cache / f"{package}-{version}.json"
        if not metadata_path.exists():
            metadata_path.write_bytes(
                fetch_bytes(f"https://pypi.org/pypi/{package}/{version}/json")
            )
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        source = next(
            item for item in metadata["urls"] if item["packagetype"] == "sdist"
        )
        destination = source_dir / source["filename"]
        if not destination.exists():
            destination.write_bytes(fetch_bytes(source["url"]))
        if (
            hashlib.sha256(destination.read_bytes()).hexdigest()
            != source["digests"]["sha256"]
        ):
            raise RuntimeError(f"Source archive checksum mismatch: {destination.name}")
    dsh_inputs = prepare_dsh_runtime(cache, runtime)
    inputs = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (python_zip, cache / "pip-26.2.2-py3-none-any.whl")
    }
    inputs.update(
        {
            wheel.name: hashlib.sha256(wheel.read_bytes()).hexdigest()
            for wheel in sorted(wheelhouse.glob("*.whl"))
        }
    )
    inputs.update(
        {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in source_dir.iterdir()
            if path.is_file()
        }
    )
    inputs.update(dsh_inputs)
    manifest = {
        "platform": "windows-x64",
        "python": PYTHON_VERSION,
        "windows_mcp": MCP_VERSION,
        "dsh_runtime": DSH_RUNTIME_VERSION,
        "dsh_cua_windows": DSH_CUA_WINDOWS_VERSION,
        "inputs_sha256": inputs,
    }
    (runtime / "manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    if args.runtime_only:
        print(f"Runtime ready: {runtime}", flush=True)
        return
    output_dir = ROOT / "dist"
    output_dir.mkdir(exist_ok=True)
    plugin_version = next(
        line.split(":", 1)[1].strip().removeprefix("v")
        for line in (ROOT / "metadata.yaml").read_text(encoding="utf-8").splitlines()
        if line.startswith("version:")
    )
    for kind in ("source", "win-x64"):
        output = output_dir / f"{ROOT.name}-{plugin_version}-{kind}.zip"
        paths = [ROOT / name for name in SOURCE_FILES]
        paths += sorted((ROOT / "scripts").glob("*.py")) + [lock_path]
        paths += sorted(vendor_wheels.glob("*.whl"))
        paths += sorted((ROOT / "tests").glob("*.py"))
        if kind == "win-x64":
            paths += [
                path
                for path in runtime.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            ]
        with zipfile.ZipFile(
            output, "w", zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for path in paths:
                archive.write(path, Path(ROOT.name) / path.relative_to(ROOT))
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        output.with_suffix(".zip.sha256").write_text(
            f"{digest}  {output.name}\n", encoding="ascii"
        )
        print(
            f"Created {output} ({output.stat().st_size / 1024 / 1024:.1f} MiB)",
            flush=True,
        )


if __name__ == "__main__":
    main()
