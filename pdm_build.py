from __future__ import annotations

import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import requests
from pdm.backend.hooks import Context

PROJECT_ROOT = Path(__file__).resolve().parent
NAME = "flex"
VERSION = json.loads((PROJECT_ROOT / "flex.json").read_text(encoding="utf-8"))[
    "version"
]
TARBALL_URL = (
    f"https://github.com/westes/flex/releases/download/v{VERSION}/flex-{VERSION}.tar.gz"
)
TARBALL_NAME = f"{NAME}-{VERSION}.tar.gz"
TARGET_PREFIX = "prefix"
CONFIG_ARGS = [
    # `-Wno-implicit-function-declaration` keeps clang>=16 (shipped with zig
    # 0.16+) from upgrading the C99 implicit-declaration warning to an error
    # when building cross-compiled code.
    "CFLAGS=-D_GNU_SOURCE -Wno-implicit-function-declaration",
    "--disable-nls",
    "--disable-shared",
    "--enable-static",
]

# When cross-compiling, autoconf cannot run the AC_FUNC_MALLOC / AC_FUNC_REALLOC
# tests and assumes the target's malloc/realloc are broken. It then `#define`s
# them to `rpl_malloc` / `rpl_realloc`, which flex does not provide, leading to
# link/compile failures. Pre-populate the cache so the tests are skipped.
CONFIG_CACHE_ENV = {
    "ac_cv_func_malloc_0_nonnull": "yes",
    "ac_cv_func_realloc_0_nonnull": "yes",
}


def _zig_target_for_arch(arch: str) -> tuple[str, str] | tuple[None, None]:
    print(f"[flex-bin]: getting targets for {arch!r}", file=sys.stderr)
    print(f"[flex-bin]: uname {platform.uname()!r}", file=sys.stderr)

    if arch in {"x86_64", "amd64"}:
        return "x86_64-linux-musl", "x86_64"
    if arch in {"aarch64", "arm64"}:
        return "aarch64-linux-musl", "aarch64"
    if arch in {"i386", "i486", "i586", "i686", "x86"}:
        return "x86-linux-musl", "i686"
    if arch in {"s390x"}:
        return "s390x-linux-musl", "s390x"
    if arch in {"ppc64le"}:
        return "powerpc64le-linux-musl", "ppc64le"
    if arch in {"riscv64"}:
        return "riscv64-linux-musl", "riscv64"

    # if arch in {"armv7l", "armv7"}:
    #     return "arm-linux-musleabi", "armv7l"
    # if arch in {"armv8l", "armv8"}:
    #     return "arm-linux-musleabi", "armv7l"

    return None, None


ZIG_TARGET, PYPI_ARCH = _zig_target_for_arch(
    platform.machine().strip().lower().replace("-", "_")
)


def _default_linux_plat_name() -> list[str] | None:
    if not sys.platform.startswith("linux"):
        return None

    if PYPI_ARCH is None:
        return None

    if PYPI_ARCH in {"x86_64", "i686"}:
        templates = [
            "manylinux_2_5_{0}",
            "manylinux1_{0}",
            "musllinux_1_1_{0}",
        ]
    elif PYPI_ARCH == "riscv64":
        templates = [
            "manylinux_2_31_{0}",
            "manylinux_2_39_{0}",
            "musllinux_1_2_{0}",
        ]
    else:
        templates = [
            "manylinux_2_17_{0}",
            "manylinux2014_{0}",
            "musllinux_1_1_{0}",
        ]

    return [x.format(PYPI_ARCH) for x in templates]


def pdm_build_hook_enabled(context: Context):
    return True


def pdm_build_finalize(context: Context, artifact: Path) -> None:
    pass


def pdm_build_initialize(context: Context) -> None:
    try:
        shutil.rmtree(context.build_dir)
    except FileNotFoundError:
        pass

    build_dir = context.ensure_build_dir()
    tarball_path = _ensure_tarball(build_dir)

    if context.target == "sdist":
        return

    config_settings: dict[str, Any] = {
        "--python-tag": "py3",
        "--py-limited-api": "none",
        **context.builder.config_settings,
    }

    linux_plat_name = _default_linux_plat_name()
    if linux_plat_name is not None:
        config_settings["--plat-name"] = linux_plat_name

    context.builder.config_settings = config_settings

    output_path = build_dir.joinpath(TARGET_PREFIX)
    build_tar(build_dir, tarball_path, output_path)


def build_tar(
    build_dir: Path,
    tarball_path: Path,
    output: Path,
) -> None:
    env = os.environ.copy()

    if sys.platform == "linux" and ZIG_TARGET is not None:
        env["CC"] = f"python-zig cc -target {ZIG_TARGET}"
        env.update(CONFIG_CACHE_ENV)

    build_dir = build_dir.joinpath("build")
    src_root = _extract(tarball_path, build_dir)

    configure = src_root / "configure"
    if not configure.exists():
        raise RuntimeError(f"Missing configure script for {NAME}")

    config_args = list(CONFIG_ARGS)
    if PYPI_ARCH == "riscv64":
        config_args.append("--build=riscv64-unknown-linux-gnu")

    _run_cmd(
        ["bash", "./configure", f"--prefix={output}", *config_args],
        cwd=src_root,
        env=env,
    )
    _run_cmd(["make"], cwd=src_root, env=env)
    _run_cmd(["make", "install"], cwd=src_root, env=env)


def _run_cmd(cmd: list[str], *, cwd: Path, env: dict[str, str]) -> None:
    print("run: ", shlex.join(cmd))
    subprocess.check_call(cmd, cwd=cwd, env=env)


def _ensure_tarball(build_dir: Path) -> Path:
    build_dir.mkdir(parents=True, exist_ok=True)
    destination = build_dir / TARBALL_NAME

    if destination.exists():
        return destination

    bundled = PROJECT_ROOT / TARBALL_NAME
    if bundled.exists():
        shutil.copy2(bundled, destination)
        return destination

    print("downloading", TARBALL_URL)
    response = requests.get(TARBALL_URL, timeout=600)
    response.raise_for_status()

    bundled.write_bytes(response.content)
    destination.write_bytes(response.content)

    return destination


def _extract(archive: Path, target: Path) -> Path:
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:*") as tf:
        tf.extractall(target)
        tops = {Path(member.name).parts[0] for member in tf.getmembers() if member.name}
    roots = [target / name for name in tops if (target / name).exists()]
    if len(roots) == 1:
        return roots[0]

    raise Exception(f"Multiple root directory in tar: {roots}")
