# 经验记录

## 2026-11-17 · v0.3：QtCore 导入失败，查打包器的 DLL 来源

- **现象**：PyInstaller 打包的 `qt_probe` 在导入 `PySide6.QtCore` 时出现“DLL load failed…找不到指定的程序”；本机源码环境可正常导入 Qt 6.11.1。窗口版默认的异常对话框还让探针外部等待超时。
- **证据**：初版 `COLLECT-00.toc` 表明 `icuuc.dll` 来自 Codex 附带的 Poppler 目录。对比 PE 导入与导出表，包内 DLL 缺少 Qt6Core 所需的全部 20 个 ICU 导出名，Windows `System32` 的 DLL 提供全部 20 个。问题出在打包时收错依赖。
- **复验**：在独立 PowerShell 进程内将 `PATH` 限定到目标 Python 与 Windows 系统目录，使用相同 Qt 6.11.1 / PyInstaller 6.20.0 的 `--onedir --noconsole` 重新打包；新包无旁置 `icuuc.dll`，也无 WebEngine。启动 110.5 MiB 的最终探针后通过窗口创建、自启动子进程及 QProcess 回执。在原始启动环境中再跑一次，仍然通过。全部探针文件在 `build/pyside6-footprint/`；`checked.txt` 和 `normal-environment.txt` 为回执。此验证未覆盖产品转换与干净机启动。
- **沿用**：通过隔离的构建环境和包内依赖清单防止复发。比较实际 DLL 来源和导出表；发布前在干净 Windows 运行真正的 EXE，测试外部引擎时核对它使用的 DLL 搜索路径。

## 2026-11-18 · MVP v0.1.0

- 冻结进程树探针使用 `win32job.CreateJobObject(None, "")`。本机 pywin32 对第二参数 `None` 报类型错误。提前导入两种 Qt 绑定也曾导致 PyInstaller 拒绝构建。目录包明确选择 PySide6，实际探针再验证引擎子进程归属和终止。[进程树回执](../build/qa/p0/tree-run3/tree.json)
- 构建 #02 的 R2 嵌图失败。保留生成的 TeX，用同一个驱动分别在中文路径和纯 ASCII 路径打开测试 PNG，都得到图像 CRC 错误。改用可解码的 PNG 后打包复验通过，错误提示也将图像驱动失败和缺 ctex 分开。
- 构建 #03 的 EPUB 转 PDF 结果已发布，但两个任务遗留了 Edge 配置目录。当时遗留文件随后可独占打开，无法追溯删除时的共享状态。构建 #04 同时采用 CDP 正常关闭、Windows 长路径清理和短暂锁重试，取消与全批次都清理干净。复验覆盖了这些措施的组合。
- PyMuPDF 在 `get_links()` 中可能用一基数字字符串表示命名目标，用零基整数表示直接目标。basic EPUB 的目录链接实际指向第四至第六页，复用原先的目标下标规范化后断言通过。
