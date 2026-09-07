from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from quack_yapper.speech import cuda as cuda_runtime


class _Distribution:
    def __init__(self, root: Path) -> None:
        self._root = root

    def locate_file(self, relative: Path) -> Path:
        return self._root / relative


class CudaRuntimeTests(unittest.TestCase):
    def tearDown(self) -> None:
        cuda_runtime._CONFIGURED = False
        cuda_runtime._DLL_HANDLES.clear()

    def test_discovers_installed_nvidia_library_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            expected = []
            for package_name in ("cuda_nvrtc", "cublas", "cudnn"):
                directory = root / "nvidia" / package_name / "bin"
                directory.mkdir(parents=True)
                expected.append(directory.resolve())

            with patch.object(cuda_runtime.metadata, "distribution", return_value=_Distribution(root)):
                self.assertEqual(cuda_runtime._library_directories("win32"), tuple(expected))

    def test_prepends_only_missing_library_directories(self) -> None:
        first = Path("first")
        second = Path("second")
        environment = {"PATH": os.pathsep.join((str(first), "existing"))}

        changed = cuda_runtime._prepend_path("PATH", (first, second), environment)

        self.assertTrue(changed)
        self.assertEqual(environment["PATH"].split(os.pathsep), [str(second), str(first), "existing"])
        self.assertFalse(cuda_runtime._prepend_path("PATH", (first, second), environment))

    def test_registers_windows_dll_directories(self) -> None:
        directories = (Path("cublas/bin"), Path("cudnn/bin"))
        add_directory = Mock(side_effect=(object(), object()))

        with (
            patch.object(cuda_runtime.sys, "platform", "win32"),
            patch.object(cuda_runtime, "_library_directories", return_value=directories),
            patch.object(cuda_runtime.os, "add_dll_directory", add_directory),
            patch.dict(cuda_runtime.os.environ, {}, clear=True),
        ):
            self.assertTrue(cuda_runtime.configure_cuda_libraries())
            self.assertEqual(cuda_runtime.os.environ["PATH"].split(os.pathsep), [str(path) for path in directories])

        self.assertEqual([call.args[0] for call in add_directory.call_args_list], [str(path) for path in directories])
        self.assertEqual(len(cuda_runtime._DLL_HANDLES), 2)

    def test_is_a_noop_without_optional_packages(self) -> None:
        with patch.object(cuda_runtime, "_library_directories", return_value=()):
            self.assertFalse(cuda_runtime.configure_cuda_libraries())


if __name__ == "__main__":
    unittest.main()
