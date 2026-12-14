import os
import re
import sys

def main():
    code = sys.stdin.readline().strip()
    if not re.fullmatch(r"[0-9]{4}", code):
        return 1
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    from PyQt6.QtCore import Qt, QTimer
    from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QVBoxLayout, QHBoxLayout
    app = QApplication(sys.argv)
    dialog = QDialog()
    dialog.setWindowTitle("AirPlay Code")
    dialog.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
    dialog.setFixedSize(410, 260)
    dialog.setStyleSheet("QDialog {background:#17191e;} QLabel {color:#ffffff;font-family:sans-serif;}")
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(26, 24, 26, 24)
    layout.setSpacing(14)
    def label(text, style):
        item = QLabel(text)
        item.setAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setStyleSheet(style)
        return item
    layout.addWidget(label("AirPlay Code", "font-size:25px;font-weight:600;"))
    layout.addWidget(label("Enter this code on your iPhone or iPad.", "font-size:14px;color:#aeb4bf;"))
    row = QHBoxLayout()
    row.setSpacing(10)
    for digit in code:
        item = label(digit, "font-size:38px;font-weight:600;background:#292c34;border-radius:12px;")
        item.setFixedSize(65, 76)
        row.addWidget(item)
    layout.addLayout(row)
    layout.addStretch()
    layout.addWidget(label("Waiting for connection…", "font-size:13px;color:#aeb4bf;"))
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    QTimer.singleShot(120000, dialog.close)
    return app.exec()

if __name__ == "__main__":
    sys.exit(main())
