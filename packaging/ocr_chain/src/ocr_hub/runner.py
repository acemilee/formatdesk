"""适配器子进程执行器。

每个引擎都在自己的虚拟环境里跑一个独立的适配器进程：编排层只负责拼命令行、
注入环境变量（模型缓存目录等）、限时等待，并把适配器写入的 JSON 结果读回来。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .paths import ROOT, resolve, venv_python
from .registry import EngineSpec


def _no_window_kwargs() -> dict[str, Any]:
    """Windows 下不给子进程创建控制台窗口。

    GUI（pythonw.exe）拉起 venv 里的 python.exe（console 子系统）时，默认会弹一个
    黑框；CREATE_NO_WINDOW 让子进程仍然有 stdout/stderr 管道，只是不显示窗口。
    """
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


class EngineNotReadyError(RuntimeError):
    """引擎环境缺失（还没执行 bootstrap）或解释器不可用。"""


def _format_env(spec: EngineSpec) -> dict[str, str]:
    """把 registry 里的环境变量模板展开成实际值（``{root}`` -> 仓库根）。"""
    out: dict[str, str] = {}
    for key, value in spec.env.items():
        out[key] = str(value).replace("{root}", str(ROOT))
    return out


def _tail(text: str | None, limit: int = 4000) -> str:
    """截取日志尾部，避免把整段 Paddle 下载进度条塞进结果。"""
    if not text:
        return ""
    return text if len(text) <= limit else "..." + text[-limit:]


def run_adapter_command(
    venv: str,
    adapter: str,
    argv: list[str],
    *,
    env_extra: dict[str, str] | None = None,
    timeout_s: float = 1800.0,
) -> dict[str, Any]:
    """运行任意适配器模块，返回它写出的结果字典。

    ``argv`` 是除 ``--result-json`` 之外的命令行参数。用于不在 registry 里的
    辅助适配器（例如版面检测 ``formula_regions``），与 :func:`run_engine`
    共用同一套环境注入、超时和结果读取约定。
    """
    python = venv_python(venv)
    if not python.is_file():
        raise EngineNotReadyError(
            f"虚拟环境不存在: {python}\n请先运行 scripts/bootstrap/setup-{venv}.ps1。"
        )

    with tempfile.TemporaryDirectory(prefix="ocr_hub_") as tmp_dir:
        result_json = Path(tmp_dir) / "result.json"
        cmd = [str(python), "-m", f"ocr_hub.adapters.{adapter}", *argv, "--result-json", str(result_json)]

        env = os.environ.copy()
        env.update(
            {
                "PYTHONPATH": str(ROOT / "src"),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        for key, value in (env_extra or {}).items():
            env[key] = str(value).replace("{root}", str(ROOT))

        started = time.perf_counter()
        timed_out = False
        stdout = stderr = ""
        returncode: int | None
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                **_no_window_kwargs(),
            )
            returncode = proc.returncode
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            returncode = None
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
        wall_ms = round((time.perf_counter() - started) * 1000.0, 1)

        run_info = {
            "returncode": returncode,
            "timed_out": timed_out,
            "timeout_s": timeout_s,
            "stdout_tail": _tail(stdout),
            "stderr_tail": _tail(stderr),
        }
        if result_json.is_file():
            payload = json.loads(result_json.read_text(encoding="utf-8"))
            payload.setdefault("schema_version", SCHEMA_VERSION)
            payload.setdefault("adapter", adapter)
            payload["wall_ms"] = wall_ms
            payload["run"] = run_info
            return payload

        error = "适配器超时" if timed_out else f"适配器未产出结果文件（exit={returncode}）"
        return {
            "schema_version": SCHEMA_VERSION,
            "adapter": adapter,
            "ok": False,
            "error": error,
            "run": run_info,
        }


def run_engine(
    spec: EngineSpec,
    image: str | Path,
    *,
    timeout_s: float = 1800.0,
) -> dict[str, Any]:
    """运行一个引擎，返回统一结构的结果字典。

    结果形如::

        {
          "schema_version": "1.0",
          "engine": "texo",
          "kind": "formula",
          "model": "alephpi/FormulaNet",
          "image": "E:/.../sample.png",
          "ok": true,
          "elapsed_ms": 1234.5,
          "wall_ms": 2345.6,
          "items": [{"type": "formula", "latex": "..."}],
          "latex": "...",
          "run": {"returncode": 0, "stderr_tail": "..."}
        }

    子进程异常退出时，``ok`` 为 False 并带上 ``error``/``run`` 细节，不抛异常，
    方便 smoke 测试逐个引擎汇报。
    """
    image_path = Path(image)
    if not image_path.is_absolute():
        image_path = (ROOT / image_path).resolve()
    if not image_path.is_file():
        return {
            "schema_version": SCHEMA_VERSION,
            "engine": spec.engine_id,
            "kind": spec.kind,
            "ok": False,
            "image": str(image_path),
            "error": f"图片不存在: {image_path}",
            "run": {"returncode": None},
        }

    python = venv_python(spec.venv)
    if not python.is_file():
        raise EngineNotReadyError(
            f"引擎 {spec.engine_id} 的虚拟环境不存在: {python}\n"
            f"请先运行 scripts/bootstrap/setup-{spec.venv}.ps1（或 setup-all.ps1）。"
        )

    with tempfile.TemporaryDirectory(prefix="ocr_hub_") as tmp_dir:
        result_json = Path(tmp_dir) / "result.json"
        cmd = [
            str(python),
            "-m",
            f"ocr_hub.adapters.{spec.adapter}",
            "--image",
            str(image_path),
            "--result-json",
            str(result_json),
        ]
        for flag, value in spec.adapter_args:
            cmd.extend([flag, str(value).replace("{root}", str(ROOT))])

        env = os.environ.copy()
        env.update(
            {
                "PYTHONPATH": str(ROOT / "src"),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
        )
        env.update(_format_env(spec))

        started = time.perf_counter()
        timed_out = False
        stdout = stderr = ""
        returncode: int | None
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s,
                **_no_window_kwargs(),
            )
            returncode = proc.returncode
            stdout, stderr = proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            returncode = None
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", "replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", "replace")
        wall_ms = round((time.perf_counter() - started) * 1000.0, 1)

        run_info = {
            "returncode": returncode,
            "timed_out": timed_out,
            "timeout_s": timeout_s,
            "stdout_tail": _tail(stdout),
            "stderr_tail": _tail(stderr),
        }

        if result_json.is_file():
            payload = json.loads(result_json.read_text(encoding="utf-8"))
            payload.setdefault("schema_version", SCHEMA_VERSION)
            payload.setdefault("engine", spec.engine_id)
            payload.setdefault("kind", spec.kind)
            payload["image"] = str(image_path)
            payload["wall_ms"] = wall_ms
            payload["run"] = run_info
            return payload

        error = "适配器超时" if timed_out else f"适配器未产出结果文件（exit={returncode}）"
        return {
            "schema_version": SCHEMA_VERSION,
            "engine": spec.engine_id,
            "kind": spec.kind,
            "model": spec.display_name,
            "image": str(image_path),
            "ok": False,
            "elapsed_ms": None,
            "error": error,
            "run": run_info,
        }
