import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from workbox.team_delivery.original_login_settings import OriginalLoginSettings


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


def test_existing_account_prefills_only_username_and_can_be_replaced(qapp):
    dialog = OriginalLoginSettings('anonymous-previous')
    dialog.show()
    qapp.processEvents()
    try:
        assert dialog.username_edit.text() == 'anonymous-previous'
        assert dialog.password_edit.text() == ''
        assert dialog.password_edit.echoMode() == QLineEdit.EchoMode.Password
        assert dialog.remove_button.isVisible()

        dialog.username_edit.setText('  anonymous-next  ')
        dialog.password_edit.setText(' anonymous-password ')
        QTest.mouseClick(dialog.save_button, Qt.LeftButton)
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.credential.username == 'anonymous-next'
        assert dialog.credential.password == ' anonymous-password '
        assert dialog.password_edit.text() == ''
    finally:
        dialog.close()


@pytest.mark.parametrize('username,password,message', [
    ('  ', 'anonymous-password', '请输入账号。'),
    ('anonymous', '', '请输入密码。'),
])
def test_blank_fields_show_validation_without_saving(qapp, username, password, message):
    dialog = OriginalLoginSettings(None)
    dialog.show()
    qapp.processEvents()
    try:
        assert not dialog.remove_button.isVisible()
        dialog.username_edit.setText(username)
        dialog.password_edit.setText(password)
        QTest.mouseClick(dialog.save_button, Qt.LeftButton)
        assert dialog.isVisible() and dialog.credential is None
        assert dialog.error_label.isVisible() and dialog.error_label.text() == message
    finally:
        dialog.close()


@pytest.mark.parametrize('action,result', [
    ('cancel_button', QDialog.DialogCode.Rejected),
    ('remove_button', QDialog.DialogCode.Accepted),
])
def test_cancellation_is_distinct_from_removing_saved_credentials(qapp, action, result):
    dialog = OriginalLoginSettings('anonymous')
    dialog.show()
    qapp.processEvents()
    try:
        dialog.password_edit.setText('anonymous-unsaved')
        QTest.mouseClick(getattr(dialog, action), Qt.LeftButton)
        assert dialog.result() == result and dialog.credential is None
        assert dialog.password_edit.text() == ''
    finally:
        dialog.close()


def test_enter_from_password_field_saves_without_using_the_mouse(qapp):
    dialog = OriginalLoginSettings('anonymous')
    dialog.show()
    qapp.processEvents()
    try:
        dialog.password_edit.setText('anonymous-password')
        QTest.keyClick(dialog.password_edit, Qt.Key_Return)
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.credential.username == 'anonymous'
    finally:
        dialog.close()
