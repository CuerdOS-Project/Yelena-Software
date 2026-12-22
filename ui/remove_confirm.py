from __future__ import annotations
from typing import List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QVBoxLayout,
)

import core.settings as app_settings
from core.i18n import tr
from backend.models import Package, PackageSource


class _RemoveDialog(QDialog):
    def __init__(self, parent, pkg: Package, dependents: List[str],
                 orphans: List[str]):
        super().__init__(parent)
        self._dependents, self._orphans = dependents, orphans
        self.setWindowTitle(tr("remove"))
        self.setMinimumWidth(400)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(self._label(tr("confirm_remove_message", name=pkg.name)))
        if dependents:
            lay.addWidget(self._label(
                tr("remove_dialog_summary_dependents", count=len(dependents))))
        if orphans:
            lay.addWidget(self._label(
                tr("remove_dialog_summary_orphans", count=len(orphans))))

        self._list = QListWidget()
        self._list.setSelectionMode(QListWidget.NoSelection)
        self._list.setFixedHeight(170)
        self._list.hide()
        self._fill(tr("remove_dialog_dependents"), dependents)
        self._fill(tr("remove_dialog_orphans"), orphans)

        self._toggle = QPushButton(tr("remove_dialog_show"))
        self._toggle.setFlat(True)
        self._toggle.setCursor(Qt.PointingHandCursor)
        self._toggle.clicked.connect(self._toggle_list)
        self._toggle.setVisible(bool(dependents or orphans))
        lay.addWidget(self._toggle, 0, Qt.AlignLeft)
        lay.addWidget(self._list)

        self.check = QCheckBox(tr("remove_dialog_check"))
        self.check.setVisible(bool(orphans))
        lay.addWidget(self.check)

        cancel = QPushButton(tr("cancel"))
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("remove"))
        ok.clicked.connect(self.accept)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        return label

    def _fill(self, title: str, names: List[str]) -> None:
        if not names:
            return
        header = QListWidgetItem(title)
        header.setFlags(Qt.NoItemFlags)
        font = header.font()
        font.setBold(True)
        header.setFont(font)
        self._list.addItem(header)
        for name in names:
            item = QListWidgetItem("  " + name)
            item.setFlags(Qt.ItemIsEnabled)
            self._list.addItem(item)

    def _toggle_list(self) -> None:
        show = self._list.isHidden()
        self._list.setVisible(show)
        self._toggle.setText(tr("remove_dialog_hide" if show else "remove_dialog_show"))
        QTimer.singleShot(0, self.adjustSize)


def confirm_removal(parent, pkg: Package) -> Optional[List[str]]:
    """Confirma la eliminación en un único cuadro.

    Devuelve None si se cancela, o los paquetes adicionales a quitar.
    """
    plan = {"dependents": [], "orphans": []}
    if pkg.source == PackageSource.XBPS:
        from backend.xbps_backend import removal_plan
        plan = removal_plan(pkg.pkgname or pkg.name)
    dependents, orphans = plan["dependents"], plan["orphans"]

    if not (dependents or orphans) and not app_settings.get_bool("confirm_before_remove"):
        return []
    dlg = _RemoveDialog(parent, pkg, dependents, orphans)
    if dlg.exec() != QDialog.Accepted:
        return None
    return dependents + (orphans if dlg.check.isChecked() else [])
