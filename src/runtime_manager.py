#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动检测/安装自动钓鱼所需的 Python 运行环境。

这个模块只依赖 Python 标准库，会被打包进 GUI exe，也能被命令行直接调用：

- 已找到可用的 Python（torch/ultralytics/cv2/mss/pydirectinput 都能导入）：直接使用；
- 第一次运行且没有可用环境：自动下载并静默安装 Python 3.13，再安装依赖；
- 安装位置：%LOCALAPPDATA%\\AutoFish\\python313；
- 检测到的 Python 路径写入同目录的 python_path.txt，后续启动直接复用。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


PYTHON_VERSION = "3.13.16"
PYTHON_INSTALLER_NAME = f"python-{PYTHON_VERSION}-amd64.exe"
PYTHON_INSTALLER_URLS = [
    f"https://mirrors.huaweicloud.com/python/{PYTHON_VERSION}/{PYTHON_INSTALLER_NAME}",
    f"https://registry.npmmirror.com/-/binary/python/{PYTHON_VERSION}/{PYTHON_INSTALLER_NAME}",
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/{PYTHON_INSTALLER_NAME}",
]
# 官方 Python 3.13.16 amd64 安装包的 SHA256（下载后校验）。
PYTHON_INSTALLER_SHA256 = "FB4F9F5D438B2396DA0086DC70B935C530CB578E37ADC6D354F7AD2037FEE83B"

TORCH_VERSION = "2.9.1"
TORCHVISION_VERSION = "0.24.1"
TORCH_CUDA_INDEXES = [
    "https://mirror.sjtu.edu.cn/pytorch-wheels/cu128/",
    "https://download.pytorch.org/whl/cu128",
]
TORCH_CPU_INDEXES = [
    "https://mirror.sjtu.edu.cn/pytorch-wheels/cpu/",
    "https://download.pytorch.org/whl/cpu",
]
PYPI_INDEXES = [
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://pypi.org/simple",
]

# 与当前已验证环境一致的版本，优先保证行为不变。
REQUIRED_PACKAGES = [
    "ultralytics==8.4.239",
    "opencv-python==5.1.0.95",
    "mss==10.2.0",
    "PyDirectInput==1.0.4",
    "numpy==2.5.5",
    "pillow==13.0.0",
    "onnxruntime==1.32.0",
]

LogCallback = Callable[[str], None]
ProgressCallback = Callable[[str, str], None]


@dataclass(frozen=True)
class RuntimeInfo:
    python: Path
    python_version: str
    torch_version: str
    cuda_available: bool
    installed_now: bool = False

    @property
    def display(self) -> str:
        device = "CUDA" if self.cuda_available else "CPU"
        return f"Python {self.python_version} / torch {self.torch_version} / {device}"


def _log(log: LogCallback | None, message: str) -> None:
    if log is not None:
        try:
            log(message)
        except Exception:
            pass


def _progress(progress: ProgressCallback | None, stage: str, detail: str) -> None:
    if progress is not None:
        try:
            progress(stage, detail)
        except Exception:
            pass


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env["PIP_NO_INPUT"] = "1"
    env["PIP_DEFAULT_TIMEOUT"] = "120"
    env["PIP_RETRIES"] = "3"
    return env


def runtime_dir() -> Path:
    """固定的每用户安装目录；换电脑后会重新安装。"""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "AutoFish" / "python313"


def _read_override_paths(base_dir: Path) -> list[Path]:
    paths: list[Path] = []
    override = base_dir / "python_path.txt"
    if override.exists():
        try:
            for line in override.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip().strip('"')
                if line:
                    paths.append(Path(line))
        except OSError:
            pass
    env_path = os.environ.get("AUTOFISH_PYTHON")
    if env_path:
        paths.append(Path(env_path))
    return paths


def candidate_pythons(base_dir: Path) -> list[Path]:
    """按优先级列出可能可用的 Python；存在不代表依赖齐全，仍要做导入校验。"""
    candidates: list[Path] = []
    candidates.extend(_read_override_paths(base_dir))
    candidates.append(runtime_dir() / "python.exe")
    candidates += [
        base_dir / "python_env" / "Scripts" / "python.exe",
        base_dir / "python313" / "python.exe",
    ]
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    candidates += [
        home / "yolo_fish_env" / "venv" / "Scripts" / "python.exe",
        home / "yolo_fish_env" / "Scripts" / "python.exe",
    ]
    for name in ("python.exe", "python3.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    result: list[Path] = []
    seen: set[str] = set()
    for p in candidates:
        try:
            key = str(p.resolve()).lower()
        except OSError:
            key = str(p).lower()
        if key not in seen:
            seen.add(key)
            result.append(p)
    return result


def _validation_code() -> str:
    return (
        "import sys\n"
        "import torch, torchvision, ultralytics, cv2, mss, pydirectinput\n"
        "print('AUTOFISH_ENV_OK|' + sys.version.split()[0] + '|' + "
        "torch.__version__ + '|' + ('1' if torch.cuda.is_available() else '0'))\n"
    )


def validate_python(python: Path, timeout: float = 90.0) -> RuntimeInfo:
    """实际导入依赖，而不只是看 python.exe 是否存在。"""
    python = Path(python)
    if not python.exists():
        raise RuntimeError(f"python.exe 不存在：{python}")
    try:
        proc = subprocess.run(
            [str(python), "-c", _validation_code()],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_subprocess_env(),
            creationflags=_creation_flags(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"检查 Python 环境超时：{python}") from exc
    except OSError as exc:
        raise RuntimeError(f"无法启动 Python：{python}（{exc}）") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = " | ".join(detail[-3:]) if detail else f"返回码 {proc.returncode}"
        raise RuntimeError(f"Python 依赖不完整：{python}（{tail}）")
    line = next(
        (ln for ln in (proc.stdout or "").splitlines() if ln.startswith("AUTOFISH_ENV_OK|")),
        "",
    )
    if not line:
        raise RuntimeError(f"无法确认 Python 环境：{python}")
    parts = line.split("|")
    if len(parts) < 4:
        raise RuntimeError(f"Python 环境版本信息异常：{line}")
    return RuntimeInfo(
        python=python,
        python_version=parts[1],
        torch_version=parts[2],
        cuda_available=(parts[3] == "1"),
    )


def save_python_path(base_dir: Path, python: Path) -> None:
    try:
        (base_dir / "python_path.txt").write_text(str(python), encoding="utf-8")
    except OSError:
        pass


def find_working_python(
    base_dir: Path,
    log: LogCallback | None = None,
) -> RuntimeInfo | None:
    """检查现有路径；有可用环境就返回，没有返回 None。"""
    for py in candidate_pythons(base_dir):
        if not py.exists():
            continue
        _log(log, f"检查 Python 环境：{py}")
        try:
            info = validate_python(py)
        except RuntimeError as exc:
            _log(log, f"  不可用：{exc}")
            continue
        _log(log, f"已找到可用环境：{info.display}（{py}）")
        save_python_path(base_dir, py)
        return info
    return None


def _download_file(
    url: str,
    destination: Path,
    log: LogCallback | None,
    timeout: float = 120.0,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".part")
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "AutoFishRuntimeBootstrap/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp, tmp.open("wb") as fh:
            total = int(resp.headers.get("Content-Length", "0") or 0)
            done = 0
            last_report = 0
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
                done += len(chunk)
                if done - last_report >= 8 * 1024 * 1024:
                    last_report = done
                    if total:
                        _log(log, f"下载 Python 安装包：{done / 1048576:.0f}/{total / 1048576:.0f} MB")
                    else:
                        _log(log, f"下载 Python 安装包：{done / 1048576:.0f} MB")
            fh.flush()
        if total and tmp.stat().st_size != total:
            raise OSError(f"下载大小不对：{tmp.stat().st_size}/{total}")
        if PYTHON_INSTALLER_SHA256:
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest().lower()
            if digest != PYTHON_INSTALLER_SHA256.lower():
                raise OSError("Python 安装包 SHA256 校验失败")
        tmp.replace(destination)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _download_installer(
    destination: Path,
    log: LogCallback | None,
) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and destination.stat().st_size > 20 * 1024 * 1024:
        if not PYTHON_INSTALLER_SHA256:
            _log(log, f"复用已下载的安装包：{destination}")
            return destination
        try:
            digest = hashlib.sha256(destination.read_bytes()).hexdigest().lower()
            if digest == PYTHON_INSTALLER_SHA256.lower():
                _log(log, f"复用已下载的安装包：{destination}")
                return destination
        except OSError:
            pass
        destination.unlink(missing_ok=True)
    last_error: Exception | None = None
    for url in PYTHON_INSTALLER_URLS:
        try:
            _log(log, f"下载 Python {PYTHON_VERSION}：{url}")
            _download_file(url, destination, log)
            _log(log, f"Python 安装包已下载：{destination}（{destination.stat().st_size / 1048576:.1f} MB）")
            return destination
        except Exception as exc:
            last_error = exc
            _log(log, f"下载失败，换下一个地址：{exc}")
    raise RuntimeError(f"无法下载 Python 安装包：{last_error}")


def _install_python(
    target: Path,
    log: LogCallback | None,
    progress: ProgressCallback | None,
) -> Path:
    python_exe = target / "python.exe"
    if python_exe.exists():
        _log(log, f"复用已安装的 Python：{python_exe}")
        return python_exe
    temp_dir = Path(tempfile.gettempdir()) / "AutoFishBootstrap"
    installer = temp_dir / PYTHON_INSTALLER_NAME
    _progress(progress, "安装环境", f"首次使用，正在下载/安装 Python {PYTHON_VERSION}（需要联网）……")
    installer = _download_installer(installer, log)
    _log(log, f"开始静默安装 Python {PYTHON_VERSION} 到 {target}")
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True, exist_ok=True)
    args = [
        str(installer),
        "/quiet",
        "InstallAllUsers=0",
        f"TargetDir={target}",
        "Include_pip=1",
        "Include_test=0",
        "Include_doc=0",
        "Include_tcltk=0",
        "Include_launcher=0",
        "Shortcuts=0",
        "AssociateFiles=0",
        "PrependPath=0",
        "Include_symbols=0",
        "Include_debug=0",
    ]
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            env=_subprocess_env(),
            creationflags=_creation_flags(),
        )
    except Exception as exc:
        raise RuntimeError(f"Python 安装程序启动失败：{exc}") from exc
    if proc.returncode not in (0, 3010):
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = " | ".join(detail[-3:]) if detail else f"返回码 {proc.returncode}"
        raise RuntimeError(f"Python 安装失败（{tail}）")
    if not python_exe.exists():
        raise RuntimeError(f"Python 安装后仍未找到：{python_exe}")
    _log(log, "Python 安装完成。")
    return python_exe


def _run_pip(
    python: Path,
    args: list[str],
    log: LogCallback | None,
    index_url: str | None = None,
    force_reinstall: bool = False,
) -> int:
    cmd = [str(python), "-m", "pip", "install", "--progress-bar", "off"]
    if force_reinstall:
        cmd.append("--force-reinstall")
    if index_url:
        cmd += ["--index-url", index_url]
    cmd += args
    _log(log, "运行：" + " ".join(cmd))
    env = _subprocess_env()
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=_creation_flags(),
        )
    except OSError as exc:
        _log(log, f"无法执行 pip：{exc}")
        return 1
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                _log(log, "  " + line)
        return proc.wait()
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:
            pass


def has_nvidia_gpu() -> bool:
    candidates = [
        shutil.which("nvidia-smi"),
        r"C:\Windows\System32\nvidia-smi.exe",
        r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
    ]
    for name in candidates:
        if not name:
            continue
        exe = Path(name)
        if not exe.exists():
            continue
        try:
            proc = subprocess.run(
                [str(exe), "-L"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                creationflags=_creation_flags(),
            )
            if proc.returncode == 0 and (proc.stdout or "").strip():
                return True
        except Exception:
            pass
    return False


def _install_packages(
    python: Path,
    log: LogCallback | None,
    progress: ProgressCallback | None,
) -> None:
    use_gpu = has_nvidia_gpu()
    _log(log, "检测到 NVIDIA 显卡，将安装 CUDA 版 PyTorch。" if use_gpu else "未检测到 NVIDIA 显卡，将安装 CPU 版 PyTorch。")
    _progress(progress, "安装环境", "正在安装 PyTorch（可能需要几分钟，CUDA 版体积较大）……")
    torch_args = [f"torch=={TORCH_VERSION}", f"torchvision=={TORCHVISION_VERSION}"]
    torch_indexes = TORCH_CUDA_INDEXES if use_gpu else TORCH_CPU_INDEXES
    rc = 1
    for i, index in enumerate(torch_indexes):
        rc = _run_pip(
            python,
            torch_args,
            log,
            index_url=index,
            force_reinstall=(i > 0),
        )
        if rc == 0:
            break
        _log(log, f"从该地址安装 PyTorch 失败，换下一个地址：{index}")
    if rc != 0 and use_gpu:
        _log(log, "CUDA 版 PyTorch 安装失败，改用 CPU 版重试。")
        for i, index in enumerate(TORCH_CPU_INDEXES):
            rc = _run_pip(
                python,
                torch_args,
                log,
                index_url=index,
                force_reinstall=True,
            )
            if rc == 0:
                break
            _log(log, f"从该地址安装 CPU 版 PyTorch 失败，换下一个地址：{index}")
    if rc != 0:
        raise RuntimeError("PyTorch 安装失败（请检查网络后重试）")
    _progress(progress, "安装环境", "正在安装鱼影识别依赖（ultralytics、OpenCV、mss 等）……")
    rc = 1
    for i, index in enumerate(PYPI_INDEXES):
        rc = _run_pip(
            python,
            REQUIRED_PACKAGES,
            log,
            index_url=index,
        )
        if rc == 0:
            break
        _log(log, f"从该 PyPI 地址安装依赖失败，换下一个地址：{index}")
    if rc != 0:
        raise RuntimeError("鱼影识别依赖安装失败（请检查网络后重试）")


def ensure_runtime(
    base_dir: Path,
    log: LogCallback | None = None,
    progress: ProgressCallback | None = None,
) -> RuntimeInfo:
    """确保有可用 Python；已有就返回，没有就自动安装到用户目录。"""
    base_dir = Path(base_dir)
    info = find_working_python(base_dir, log)
    if info is not None:
        _progress(progress, "就绪", "已检测到可用的 Python 运行环境")
        return info
    _log(log, "未检测到可用的 Python 环境，开始首次使用自动安装。")
    _progress(progress, "检查环境", "未找到完整环境，准备自动安装（首次使用需要联网）……")
    target = runtime_dir()
    python = _install_python(target, log, progress)
    _install_packages(python, log, progress)
    _progress(progress, "验证环境", "安装完成，正在验证依赖……")
    info = validate_python(python)
    save_python_path(base_dir, python)
    _log(log, f"运行环境已就绪：{info.display}（{python}）")
    _progress(progress, "就绪", "Python 运行环境安装完成")
    return RuntimeInfo(
        python=info.python,
        python_version=info.python_version,
        torch_version=info.torch_version,
        cuda_available=info.cuda_available,
        installed_now=True,
    )


def _main() -> int:
    """开发者/排错用命令行：--detect 只检测，--ensure 检测并必要时安装。"""
    args = set(sys.argv[1:])
    base = Path(__file__).resolve().parent
    log = lambda s: print(s, flush=True)
    if "--ensure" in args:
        try:
            info = ensure_runtime(base, log)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
    else:
        try:
            info = find_working_python(base, log)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        if info is None:
            print("未找到可用 Python 环境。")
            return 2
    print(f"Python 路径：{info.python}")
    print(f"版本：{info.display}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
