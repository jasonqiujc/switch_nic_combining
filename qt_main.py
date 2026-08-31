# -*- coding: utf-8 -*-
"""Windows Qt 版入口。"""
import sys

from PySide6.QtWidgets import QApplication

from qt_gui import JointTesterQtWindow, MODERN_STYLE


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("NIC / Switch Joint Tester")
    app.setStyle("Fusion")
    app.setStyleSheet(MODERN_STYLE)
    window = JointTesterQtWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
