"""Run a single conversion under an owned Windows job object."""

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

import win32api
import win32con
import win32job
from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from formatdesk.tasks import JobError, JobRequest, JobResult, ResolvedTools


class WorkerProcess(QObject):
    progressed = Signal(str, object)
    logged = Signal(str)
    stopped = Signal(object, object, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = QProcess(self)
        self.proc.started.connect(self._started)
        self.proc.finished.connect(self._finished)
        self.proc.errorOccurred.connect(self._error)
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._poll)
        self.handle = None
        self.offset = 0
        self.exit_code = None
        self.cancelled = False
        self.launch_error = None

    def start(self, request: JobRequest, tools: ResolvedTools):
        self.stage = request.stage_dir
        self.offset = 0
        self.exit_code = None
        self.cancelled = False
        self.launch_error = None
        values = asdict(request) | {"tools": asdict(tools)}
        (self.stage / "request.json").write_text(
            json.dumps(values, default=str, ensure_ascii=False), encoding="utf-8"
        )
        self.handle = win32job.CreateJobObject(None, "")
        limits = win32job.QueryInformationJobObject(self.handle, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        try:
            win32job.SetInformationJobObject(self.handle, win32job.JobObjectExtendedLimitInformation, limits)
        except Exception:
            self.handle.Close()
            self.handle = None
            raise
        args = ["--worker", str(self.stage)]
        if not getattr(sys, "frozen", False):
            args = ["-B", "-m", "formatdesk.main", *args]
            self.proc.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        self.timer.start()
        self.proc.start(sys.executable, args)

    def cancel(self):
        if self.handle is None or self.cancelled:
            return
        self.cancelled = True
        win32job.TerminateJobObject(self.handle, 9)
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.kill()

    def _started(self):
        if self.cancelled:
            self.proc.kill()
            return
        try:
            proc = win32api.OpenProcess(
                win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                False, self.proc.processId(),
            )
            try:
                win32job.AssignProcessToJobObject(self.handle, proc)
            finally:
                proc.Close()
            (self.stage / "start").touch()
        except Exception as exc:
            self.launch_error = JobError(f"无法安全启动转换进程。{exc}", "process")
            self.proc.kill()

    def _error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.launch_error = JobError(f"无法启动转换进程。{self.proc.errorString()}", "process")
            self.exit_code = -1
            self._poll()

    def _finished(self, code, status):
        self.exit_code = code if status == QProcess.ExitStatus.NormalExit else -1
        if self.handle is not None:
            # Browsers may leave children after the worker itself exits.
            win32job.TerminateJobObject(self.handle, 9)
        self._poll()

    def _poll(self):
        if self.handle is None:
            return
        events = self.stage / "events.jsonl"
        if events.is_file():
            with events.open("rb") as stream:
                stream.seek(self.offset)
                while line := stream.readline():
                    if not line.endswith(b"\n"):
                        break
                    self.offset = stream.tell()
                    event = json.loads(line)
                    if event.get("kind") == "log":
                        self.logged.emit(str(event.get("text", "")))
                    else:
                        self.progressed.emit(event["label"], event["progress"])
        if self.exit_code is None or self.proc.state() != QProcess.ProcessState.NotRunning:
            return
        active = win32job.QueryInformationJobObject(self.handle, win32job.JobObjectBasicAccountingInformation)
        if active["ActiveProcesses"]:
            return
        self.timer.stop()
        self.handle.Close()
        self.handle = None
        if self.cancelled:
            self.stopped.emit(None, None, True)
            return
        if self.launch_error:
            self.stopped.emit(None, self.launch_error, False)
            return
        try:
            receipt = json.loads((self.stage / "receipt.json").read_text(encoding="utf-8"))
            if "error" in receipt:
                raise JobError(receipt["error"], receipt["kind"], receipt.get("page"))
            if self.exit_code:
                raise JobError("转换进程异常退出。请重试此任务。", "process")
            result = JobResult(Path(receipt["main"]), tuple(receipt["warnings"]))
        except JobError as exc:
            self.stopped.emit(None, exc, False)
        except (OSError, KeyError, ValueError) as exc:
            self.stopped.emit(None, JobError(f"转换进程没有返回有效回执。{exc}", "process"), False)
        else:
            self.stopped.emit(result, None, False)
