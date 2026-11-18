"""Single Windows entry point for the workbench and its worker."""

import argparse
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(prog="FormatDesk")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--verify-batch", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.worker is not None:
        from formatdesk.worker import worker_main

        return worker_main(args.worker)

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from formatdesk.ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName("文档转换台")
    asset_root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).parent
    app.setWindowIcon(QIcon(str(asset_root / "assets" / "formatdesk.ico")))
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    if args.verify_batch is not None:
        from formatdesk.verify_batch import start_verification

        start_verification(window, args.verify_batch)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
