# yl-soft — Traducción de los botones estándar de Qt (Sí/No/Aceptar/Cancelar…)
#
# Qt trae esos textos en inglés si no hay QTranslator cargado, lo que dejaba
# mezcla de idiomas (p. ej. "Next >" con "Cancelar"). Este filtro de eventos
# reetiqueta los botones estándar de cualquier QDialogButtonBox (QMessageBox,
# diálogos, etc.) con el idioma activo de la aplicación.

from __future__ import annotations

from PySide6.QtCore import QObject, QEvent
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWizard

from core.i18n import tr


def _standard_texts() -> dict:
    SB = QDialogButtonBox.StandardButton
    return {
        SB.Yes: tr("dlg_yes"),
        SB.No: tr("dlg_no"),
        SB.Ok: tr("dlg_ok"),
        SB.Cancel: tr("cancel"),
        SB.Close: tr("close"),
        SB.Abort: tr("cancel"),
    }


def localize_button_box(box: QDialogButtonBox) -> None:
    texts = _standard_texts()
    for btn in box.buttons():
        std = box.standardButton(btn)
        text = texts.get(std)
        if text and btn.text() != text:
            btn.setText(text)


def localize_wizard(wizard: QWizard) -> None:
    """Siguiente / Atrás / Cancelar del asistente en el idioma activo."""
    wizard.setButtonText(QWizard.NextButton, tr("wiz_btn_next"))
    wizard.setButtonText(QWizard.BackButton, tr("wiz_btn_back"))
    wizard.setButtonText(QWizard.CancelButton, tr("cancel"))


class _ButtonBoxLocalizer(QObject):
    def eventFilter(self, obj, event):  # noqa: N802 (Qt override)
        if event.type() == QEvent.Show:
            if isinstance(obj, QDialogButtonBox):
                localize_button_box(obj)
            elif isinstance(obj, QWizard):
                localize_wizard(obj)
        return False


_filter: _ButtonBoxLocalizer | None = None


def install(app: QApplication) -> None:
    """Instala el filtro una sola vez en la aplicación."""
    global _filter
    if _filter is None:
        _filter = _ButtonBoxLocalizer(app)
        app.installEventFilter(_filter)
