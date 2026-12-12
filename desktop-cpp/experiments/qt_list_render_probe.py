"""Same-data Qt Widgets/Quick offscreen probe. This is not a product FPS benchmark."""
from pathlib import Path
import json
import math
import sys
from time import perf_counter_ns

from PySide6.QtCore import QAbstractListModel, QModelIndex, QSize, Qt, QUrl
from PySide6.QtGui import QFont
from PySide6.QtQuick import QQuickView
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWidgets import QApplication, QListView


class Records(QAbstractListModel):
    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 876

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and index.isValid():
            stem = '匿名项目' if index.row() % 3 else '匿名测量与质量资料协同复核管理平台'
            return f'{index.row():04d} {stem}   待交付'
        return None


def p95(data):
    return round(sorted(data)[math.ceil(len(data)*.95)-1], 2)


def run():
    app = QApplication([])
    model = Records()
    classic = QListView()
    classic.setModel(model)
    classic.setUniformItemSizes(True)
    classic.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
    classic.resize(900, 602)
    chosen = model.index(19, 0)
    classic.setCurrentIndex(chosen)
    classic.show()

    QQuickStyle.setStyle("FluentWinUI3")
    quick = QQuickView()
    quick.rootContext().setContextProperty("rowModel", model)
    quick.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    quick.setSource(QUrl.fromLocalFile(str(Path(__file__).with_name("qt_list_render_probe.qml").resolve())))
    if quick.status() != QQuickView.Status.Ready:
        raise RuntimeError([error.toString() for error in quick.errors()])
    quick.resize(QSize(900, 602))
    quick.show()
    qml = quick.rootObject()
    qml.setProperty("currentIndex", 19)

    def move_classic(row):
        classic.scrollTo(model.index(row, 0), QListView.ScrollHint.PositionAtTop)

    def size_classic(px):
        font = QFont(classic.font())
        font.setPixelSize(px)
        classic.setFont(font)
        classic.scrollTo(chosen, QListView.ScrollHint.EnsureVisible)

    def size_quick(px):
        qml.setProperty("labelPixels", px)
        qml.setProperty("jumpTo", 19)

    def frame(name, action, value):
        start = perf_counter_ns()
        action(value)
        app.processEvents()
        image = classic.grab().toImage() if name == "Widgets" else quick.grabWindow()
        if image.isNull():
            raise RuntimeError("Offscreen image unavailable")
        return (perf_counter_ns() - start) / 1_000_000

    actions = {
        "Widgets": (move_classic, size_classic),
        "Quick": (lambda row: qml.setProperty("jumpTo", row), size_quick),
    }
    results = {name: {"scroll": [], "zoom": []} for name in actions}
    for i in range(96):
        ordered = list(actions) if i % 2 == 0 else list(reversed(actions))
        for name in ordered:
            move, zoom = actions[name]
            scroll = frame(name, move, (i*37+11) % 830)
            resize = frame(name, zoom, 11+i % 6)
            if i >= 12:
                results[name]["scroll"].append(scroll)
                results[name]["zoom"].append(resize)
    assert classic.currentIndex().row() == qml.property("currentIndex") == 19
    print(json.dumps({name: {kind + "_p95_ms": p95(values) for kind, values in series.items()}
                      for name, series in results.items()}))


if __name__ == '__main__':
    sys.exit(run())
