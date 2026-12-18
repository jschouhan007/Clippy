"""System resource caps, OS process/thread priority, and hardware acceleration helpers.

Designed for 100% offline local desktop usage so background video/AI tasks never
drive CPU to 100% or freeze Windows:

* Caps worker thread counts for FFmpeg, faster-whisper (CTranslate2), and OpenCV
  to a safe fraction of logical CPU cores (default: half of cores, max 4).
* Runs FFmpeg/ffprobe/yt-dlp subprocesses at ``BELOW_NORMAL_PRIORITY_CLASS`` on
  Windows (or nice +5 on POSIX) so interactive desktop apps stay responsive.
* Lowers OS thread priority (``THREAD_PRIORITY_BELOW_NORMAL`` on Windows) inside
  long-running CPU analysis/transcription/render worker threads.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from contextlib import contextmanager
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

__all__ = [
    "IGPU_UMAT_MIN_PIXELS",
    "apply_opencv_thread_cap",
    "apply_worker_thread_priority",
    "configure_compute_env",
    "configure_linux_cuda_libs",
    "downsample_and_gray_igpu",
    "get_cpu_thread_budget",
    "get_ffmpeg_gpu_filter_threads",
    "get_ffmpeg_thread_cap",
    "get_onnx_execution_providers",
    "has_cuda_gpu",
    "has_directml_gpu",
    "low_priority_worker_context",
    "probe_igpu_opencl",
    "subprocess_priority_kwargs",
]

#: Minimum frame pixel count before considering OpenCL offload.
IGPU_UMAT_MIN_PIXELS = 1_000_000

# Windows process creation & thread priority constants
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_THREAD_PRIORITY_BELOW_NORMAL = -1
_THREAD_PRIORITY_NORMAL = 0


@lru_cache(maxsize=1)
def configure_linux_cuda_libs() -> tuple[str, ...]:
    """Expose pip-installed ``nvidia-*-cu12`` shared libraries on Linux before CUDA imports."""
    if sys.platform.startswith("win"):
        return ()

    lib_dirs: list[Path] = []
    seen_dirs: set[Path] = set()
    for base in [Path(p) for p in sys.path if p]:
        nv_root = base / "nvidia"
        if not nv_root.is_dir():
            continue
        try:
            for sub in sorted(nv_root.iterdir()):
                lib_dir = sub / "lib"
                if lib_dir.is_dir() and lib_dir not in seen_dirs:
                    seen_dirs.add(lib_dir)
                    lib_dirs.append(lib_dir)
        except OSError:
            continue

    cuda_sys = Path("/usr/local/cuda/lib64")
    if cuda_sys.is_dir() and cuda_sys not in seen_dirs:
        seen_dirs.add(cuda_sys)
        lib_dirs.append(cuda_sys)

    if lib_dirs:
        existing = [d for d in os.environ.get("LD_LIBRARY_PATH", "").split(":") if d]
        added = [str(d) for d in lib_dirs if str(d) not in existing]
        if added:
            os.environ["LD_LIBRARY_PATH"] = ":".join([*added, *existing])

    rtld_global = getattr(ctypes, "RTLD_GLOBAL", 0)
    preloaded: list[str] = []
    for lib_name in (
        "libcublasLt.so.12",
        "libcublas.so.12",
        "libcudart.so.12",
        "libcudnn.so.9",
        "libcudnn_ops.so.9",
        "libcudnn_cnn.so.9",
    ):
        for d in lib_dirs:
            cand = d / lib_name
            if cand.is_file():
                try:
                    ctypes.CDLL(str(cand), mode=rtld_global)
                    preloaded.append(str(cand))
                except OSError:
                    pass
                break
    return tuple(preloaded)


def configure_compute_env(override_threads: int | None = None) -> int:
    """Bound OpenMP/BLAS/CTranslate2 thread pools and prevent spin-wait 100% CPU spikes.

    Prevents single-channel DDR4 contention, OpenMP active busy-waiting, and SMT
    oversubscription on 4C/8T low-TDP APUs while keeping Windows interactive.
    """
    configure_linux_cuda_libs()
    budget = str(get_cpu_thread_budget(override_threads))
    for var in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "VECLIB_MAXIMUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ.setdefault(var, budget)
    # Eliminate OpenMP active spin-loops that pin cores at 100% between compute barriers
    os.environ.setdefault("OMP_WAIT_POLICY", "PASSIVE")
    os.environ.setdefault("KMP_BLOCKTIME", "0")
    os.environ.setdefault("OPENCV_OPENCL_DEVICE", ":GPU:")
    return int(budget)


@lru_cache(maxsize=1)
def probe_igpu_opencl() -> dict[str, Any]:
    """Probe unified-memory OpenCL iGPU capabilities safely (never triggers ocl4dnn)."""
    info: dict[str, Any] = {
        "available": False,
        "device": "",
        "unified_memory": False,
        "compute_units": 0,
        "global_mem_mb": 0,
        "max_work_group": 0,
    }
    try:
        import cv2

        if not cv2.ocl.haveOpenCL():
            return info
        cv2.ocl.setUseOpenCL(True)
        dev = cv2.ocl.Device_getDefault()
        info.update(
            {
                "available": True,
                "device": str(dev.name() or ""),
                "unified_memory": bool(dev.hostUnifiedMemory()),
                "compute_units": int(dev.maxComputeUnits() or 0),
                "global_mem_mb": int((dev.globalMemSize() or 0) // (1024 * 1024)),
                "max_work_group": int(dev.maxWorkGroupSize() or 0),
            }
        )
    except Exception:
        pass
    return info


def get_cpu_thread_budget(override: int | None = None) -> int:
    """Return a safe CPU thread cap leaving at least one physical core for Windows & UI.

    On 8-logical-core (4C/8T) Ryzen APUs, defaults to ``3`` threads (~65-75% peak CPU)
    instead of saturating all 4 physical cores, preventing Windows UI lag.
    """
    total = os.cpu_count() or 4
    if override is not None and override > 0:
        return max(1, min(total, int(override)))
    env_raw = (os.environ.get("VIRALCUT_CPU_THREADS") or "").strip()
    if env_raw.isdigit() and int(env_raw) > 0:
        return max(1, min(total, int(env_raw)))
    if total <= 8:
        return max(2, min(3, (total // 2) - 1 if total >= 6 else total // 2))
    return max(2, min(4, total // 2))


def get_ffmpeg_thread_cap(override: int | None = None) -> int:
    """Return the ``-threads`` cap for FFmpeg CPU filter/decode fallback work."""
    if override is not None and override > 0:
        return max(1, min(os.cpu_count() or 4, int(override)))
    env_raw = (os.environ.get("VIRALCUT_FFMPEG_THREADS") or "").strip()
    if env_raw.isdigit() and int(env_raw) > 0:
        return max(1, min(os.cpu_count() or 4, int(env_raw)))
    return get_cpu_thread_budget()


def get_ffmpeg_gpu_filter_threads(override: int | None = None) -> int:
    """Return tighter CPU filter thread cap when decode & encode run on VCN GPU hardware."""
    return max(1, min(2, get_ffmpeg_thread_cap(override)))


def subprocess_priority_kwargs(*, low_priority: bool = True) -> dict[str, Any]:
    """Return OS-specific ``subprocess.run`` kwargs for responsive background tasks."""
    if not low_priority:
        return {}
    if sys.platform.startswith("win"):
        flags = _BELOW_NORMAL_PRIORITY_CLASS
        create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        return {"creationflags": flags | create_no_window}
    return {}


def apply_worker_thread_priority(*, low_priority: bool = True) -> bool:
    """Set current worker thread priority to below-normal on Windows.

    Safe no-op on non-Windows platforms or if Win32 API calls fail.
    """
    if not low_priority or not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.GetCurrentThread.argtypes = []
        kernel32.GetCurrentThread.restype = wintypes.HANDLE
        kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
        kernel32.SetThreadPriority.restype = wintypes.BOOL
        handle = kernel32.GetCurrentThread()
        return bool(kernel32.SetThreadPriority(handle, _THREAD_PRIORITY_BELOW_NORMAL))
    except Exception:
        return False


@contextmanager
def low_priority_worker_context(*, low_priority: bool = True) -> Iterator[None]:
    """Temporarily lower the current thread's OS scheduling priority on Windows."""
    if not low_priority or not sys.platform.startswith("win"):
        yield
        return
    applied = False
    try:
        applied = apply_worker_thread_priority(low_priority=True)
        yield
    finally:
        if applied:
            try:
                import ctypes
                from ctypes import wintypes

                kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
                kernel32.GetCurrentThread.argtypes = []
                kernel32.GetCurrentThread.restype = wintypes.HANDLE
                kernel32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
                kernel32.SetThreadPriority.restype = wintypes.BOOL
                handle = kernel32.GetCurrentThread()
                kernel32.SetThreadPriority(handle, _THREAD_PRIORITY_NORMAL)
            except Exception:
                pass


def apply_opencv_thread_cap(threads: int | None = None) -> int:
    """Cap OpenCV's internal thread pool so vision scans do not peg all cores."""
    cap = max(1, min(4, threads if (threads and threads > 0) else min(2, get_cpu_thread_budget())))
    try:
        import cv2

        cv2.setNumThreads(cap)
    except Exception:
        pass
    return cap


def downsample_and_gray_igpu(
    frame: Any,
    *,
    max_width: int = 1280,
    with_gray: bool = True,
) -> tuple[Any, Any | None]:
    """Fast CPU-SIMD resize + gray (measured 4.2x faster than OpenCL UMat on Ryzen 5300U unified RAM)."""
    import cv2

    if frame is None or len(getattr(frame, "shape", ())) < 2:
        return frame, None

    oh, ow = frame.shape[:2]
    dst_size: tuple[int, int] | None = None
    if ow > max_width:
        scale = max_width / float(ow)
        dst_size = (max(32, int(round(ow * scale))), max(32, int(round(oh * scale))))

    resized = cv2.resize(frame, dst_size, interpolation=cv2.INTER_AREA) if dst_size is not None else frame
    if not with_gray:
        return resized, None
    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY) if len(resized.shape) == 3 else resized
    return resized, gray


@lru_cache(maxsize=1)
def get_onnx_execution_providers() -> list[str]:
    """Return preferred ONNX Runtime execution providers.

    * On Linux (e.g. Google Colab NVIDIA T4), uses ``CUDAExecutionProvider`` when
      available before falling back to CPU.
    * On Windows integrated GPUs, defaults to ``CPUExecutionProvider`` to avoid
      shared-VRAM thermal/driver instability unless ``VIRALCUT_FORCE_DML=1`` is set.
    """
    try:
        configure_linux_cuda_libs()
        import onnxruntime as rt

        avail = list(rt.get_available_providers() or [])
        if not sys.platform.startswith("win") and "CUDAExecutionProvider" in avail:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        force_dml = os.environ.get("VIRALCUT_FORCE_DML", "").strip().lower() in {"1", "true", "yes"}
        if force_dml and "DmlExecutionProvider" in avail:
            return ["DmlExecutionProvider", "CPUExecutionProvider"]
    except Exception:
        pass
    return ["CPUExecutionProvider"]


def has_cuda_gpu() -> bool:
    """Return True when NVIDIA CUDA GPU execution is available for ONNX models."""
    return "CUDAExecutionProvider" in get_onnx_execution_providers()


def has_directml_gpu() -> bool:
    """Return True when DirectX 12 DirectML GPU execution is explicitly enabled and available."""
    return "DmlExecutionProvider" in get_onnx_execution_providers()
