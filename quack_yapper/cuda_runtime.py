from __future__ import annotations

import os
import sys
from importlib import metadata
from pathlib import Path
from typing import Any, MutableMapping

_PACKAGES = (
    ("nvidia-cuda-nvrtc-cu12", "cuda_nvrtc"),
    ("nvidia-cublas-cu12", "cublas"),
    ("nvidia-cudnn-cu12", "cudnn"),
)
_REEXECUTED = "QUACK_YAPPER_CUDA_PATH_CONFIGURED"
_DLL_HANDLES: list[Any] = []
_CONFIGURED = False


def configure_cuda_libraries(reexec_linux: bool = True) -> bool:
    global _CONFIGURED
    if _CONFIGURED:
        return bool(_DLL_HANDLES or os.environ.get(_REEXECUTED))
    directories = _library_directories(sys.platform)
    if not directories:
        _CONFIGURED = True
        return False
    if sys.platform == "win32":
        _prepend_path("PATH", directories, os.environ)
        _DLL_HANDLES.extend(os.add_dll_directory(str(directory)) for directory in directories)
    elif sys.platform.startswith("linux"):
        changed = _prepend_path("LD_LIBRARY_PATH", directories, os.environ)
        if changed and reexec_linux and not os.environ.get(_REEXECUTED):
            environment = os.environ.copy()
            environment[_REEXECUTED] = "1"
            os.execve(
                sys.executable,
                [sys.executable, "-m", "quack_yapper", *sys.argv[1:]],
                environment,
            )
    _CONFIGURED = True
    return True


def _library_directories(platform_name: str) -> tuple[Path, ...]:
    directory_name = "bin" if platform_name == "win32" else "lib"
    directories: list[Path] = []
    for distribution_name, package_name in _PACKAGES:
        try:
            distribution = metadata.distribution(distribution_name)
        except metadata.PackageNotFoundError:
            continue
        directory = Path(distribution.locate_file(Path("nvidia") / package_name / directory_name)).resolve()
        if directory.is_dir() and directory not in directories:
            directories.append(directory)
    return tuple(directories)


def _prepend_path(
    name: str,
    directories: tuple[Path, ...],
    environment: MutableMapping[str, str],
) -> bool:
    existing = [entry for entry in environment.get(name, "").split(os.pathsep) if entry]
    additions = [str(directory) for directory in directories if str(directory) not in existing]
    if not additions:
        return False
    environment[name] = os.pathsep.join([*additions, *existing])
    return True
