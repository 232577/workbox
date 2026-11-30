"""用于配置「这是家」自动登录的本机对话框。"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout
from qfluentwidgets import FluentIcon

from workbox.desktop.dialog_chrome import InlineError, add_actions, add_header
from workbox.desktop.theme import apply_to
from workbox.desktop.ui import label
from workbox.desktop.ui_components import LineEdit, button
from workbox.team_delivery.original_login_store import OriginalLoginCredential


class OriginalLoginSettings(QDialog):
    def __init__(self, saved_username: str | None, parent=None):
        super().__init__(parent)
        self.credential: OriginalLoginCredential | None = None
        self.setWindowTitle('这是家自动登录')
        self.setMinimumWidth(370)

        layout = QVBoxLayout(self)
        add_header(layout, '这是家自动登录', icon=FluentIcon.PEOPLE, eyebrow='')
        layout.addWidget(label('保存后，工作箱启动时会自动登录。登录信息保存在 Windows 凭据管理器。', 'subtle', True))

        fields = QFormLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(10)
        fields.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.username_edit = LineEdit(saved_username or '')
        self.username_edit.setAccessibleName('这是家账号')
        self.password_edit = LineEdit()
        self.password_edit.setAccessibleName('这是家密码')
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setInputMethodHints(Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText)
        if saved_username:
            self.password_edit.setPlaceholderText('重新输入密码')
        for caption, field in (('账号', self.username_edit), ('密码', self.password_edit)):
            caption_label = label(caption)
            caption_label.setBuddy(field)
            fields.addRow(caption_label, field)
        layout.addLayout(fields)
        if saved_username:
            layout.addWidget(label('移除保存信息后，当前登录会话仍可使用。', 'subtle', True))

        self.error_label = InlineError()
        self.username_edit.textChanged.connect(self.error_label.clear)
        self.password_edit.textChanged.connect(self.error_label.clear)
        layout.addWidget(self.error_label)

        actions = QHBoxLayout()
        self.remove_button = button('移除保存信息')
        self.remove_button.setAutoDefault(False)
        self.remove_button.setVisible(bool(saved_username))
        self.remove_button.setEnabled(bool(saved_username))
        self.remove_button.clicked.connect(self._remove)
        self.cancel_button = button('取消')
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = button('保存并登录', True)
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.remove_button)
        actions.addStretch()
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.save_button)
        add_actions(layout, actions)
        apply_to(self)
        self.adjustSize()
        self.resize(456, self.height())
        (self.password_edit if saved_username else self.username_edit).setFocus()

    def _save(self):
        username = self.username_edit.text().strip()
        if not username:
            self.error_label.setText('请输入账号。')
            self.username_edit.setFocus()
            return
        password = self.password_edit.text()
        if not password:
            self.error_label.setText('请输入密码。')
            self.password_edit.setFocus()
            return
        self.credential = OriginalLoginCredential(username, password)
        self.accept()

    def _remove(self):
        self.credential = None
        self.accept()

    def done(self, result):
        self.password_edit.clear()
        if result != QDialog.DialogCode.Accepted:
            self.credential = None
        super().done(result)
