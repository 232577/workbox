"""Original-site window and worker gateway for the shared Qt browser runtime."""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Event, Lock
from time import monotonic, time
from unicodedata import normalize
from urllib.parse import urlsplit
from uuid import uuid4

from PySide6.QtCore import QObject, QSize, QThread, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineSettings, QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget
from shiboken6 import delete

from workbox.team_delivery.contracts import (
    Account, ActionUncertain, GatewayError, SITE_LOCAL_CLOCK_PREFIX, Snapshot, Stage, Task,
)
from workbox.team_delivery.qt_site_login_script import SAVED_LOGIN
from workbox.team_delivery.qt_site_script import OBSERVE, OPERATE


_ORIGINAL = 'https://zheshijia.dpdns.org'
_WORLD = QWebEngineScript.ScriptWorldId.ApplicationWorld.value
_TIMEOUT = 23
_WRITES = frozenset({'start-material', 'complete-material'})
_AUTH = frozenset({'/api/login', '/api/logout', '/api/change-password', '/api/setup'})
_STAGES = {stage.value: stage for stage in (Stage.READY, Stage.WORKING, Stage.RETURNED, Stage.COMPLETED)}
_STAGES['已完成'] = Stage.COMPLETED
_URGENCIES = frozenset({'非常紧急', '比较紧急', '紧急', '正常'})
_MESSAGES = {
    'account': '原站登录已变化，请重新核对账号。',
    'target': '原站项目的编号、全名、负责人或工序发生变化，请重新核对。',
    'busy': '原站正在编辑、筛选或处理选中项目，请结束当前操作后再交件。',
    'not-visible': '请在原站本人材料清单按此项目编号查找。',
    'read': '暂时不能核对原站项目或登录状态，请稍后重试。',
    'origin': '原站窗口未就绪，请在工具箱内重新打开。',
    'closed': '原站窗口已退出，请重新核对。',
    'expired': '原站未收到可核对的结果，请稍后重试。',
}


def _approved_origin(value):
    parsed = urlsplit(value)
    if value.rstrip('/') == _ORIGINAL:
        return _ORIGINAL
    if (parsed.scheme == 'http' and parsed.hostname == '127.0.0.1' and parsed.port and
            parsed.netloc == f'127.0.0.1:{parsed.port}' and parsed.path in ('', '/') and
            not parsed.query and not parsed.fragment):
        return f'http://127.0.0.1:{parsed.port}'
    raise ValueError('请选择受信的原站地址。')


def _normalized(value):
    return normalize('NFC', value).strip().lower()


def _metadata_text(value):
    text = value.strip() if isinstance(value, str) else ''
    return text if len(text) <= 200 and text.isprintable() else ''


def _site_timestamp(value, *, explicit_operation=False):
    try:
        moment = datetime.fromisoformat(value)
        if moment.tzinfo is not None:
            return moment.astimezone(timezone.utc).isoformat(timespec='microseconds')
        if explicit_operation and value == moment.isoformat(sep=' ', timespec='seconds'):
            return SITE_LOCAL_CLOCK_PREFIX + value
    except (TypeError, ValueError, OverflowError):
        pass
    return ''


def _origin_key(url):
    scheme = url.scheme()
    if not url.isValid() or scheme not in ('http', 'https') or not url.host() or '@' in url.authority():
        return None
    return scheme, url.host().lower(), url.port(443 if scheme == 'https' else 80)


@dataclass(eq=False)
class _Request:
    operation: str
    expected: dict | None
    expected_epoch: int | None
    write_token: str | None
    personal: bool = False
    ready: Event = field(default_factory=Event)
    key: str = field(default_factory=lambda: 'workboxSite' + uuid4().hex)
    deadline: float = field(default_factory=lambda: monotonic() + _TIMEOUT)
    utc_deadline: int = field(default_factory=lambda: int((time() + _TIMEOUT) * 1000))
    started: bool = False
    result: dict | None = None
    error: str = ''
    epoch: int = 0


@dataclass(frozen=True, slots=True)
class _PersonalPermit:
    path: str
    epoch: int
    deadline: float
    check_local: Callable[[], bool] | None


class _OriginRequests(QWebEngineUrlRequestInterceptor):
    auth_changed = Signal()

    def __init__(self, origin, parent, pair_guard, session):
        super().__init__(parent)
        self._key = _origin_key(QUrl(origin))
        self._pair_guard = pair_guard
        self._session = session

    def interceptRequest(self, request):
        url = request.requestUrl()
        if _origin_key(url) != self._key:
            request.block(True)
            return
        try:
            if request.requestMethod() == b'POST' and url.path() in _AUTH:
                if self._pair_guard is not None:
                    self._pair_guard.invalidate()
                self._session._mark_original_auth_change()
                self.auth_changed.emit()
            if (not self._session._accept_personal_write(request) or
                    self._pair_guard is not None and not self._pair_guard.accept_request(request)):
                request.block(True)
        except Exception:
            request.block(True)


class _OriginalPage(QWebEnginePage):
    def __init__(self, profile, view, origin):
        super().__init__(profile, view)
        self._key = _origin_key(QUrl(origin))
        settings = self.settings()
        settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
        for feature in ('LocalContentCanAccessFileUrls', 'LocalContentCanAccessRemoteUrls', 'JavascriptCanOpenWindows',
                        'JavascriptCanAccessClipboard', 'JavascriptCanPaste', 'PluginsEnabled', 'DnsPrefetchEnabled'):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, feature), False)
        self.permissionRequested.connect(lambda permission: permission.deny())

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        return _origin_key(url) == self._key

    def chooseFiles(self, mode, old_files, accepted_mime_types):
        return []


class QtSiteSession(QObject):
    """Own the GUI-side window and release waiting readers before destroying its page."""

    requested = Signal(object)
    cancelled = Signal(object)
    identity_invalidated = Signal()
    restored = Signal(bool)
    saved_login_finished = Signal(str)

    def __init__(self, origin=_ORIGINAL, parent=None, *, pair_guard=None, profile_directory: Path | None = None):
        super().__init__(parent)
        self.origin = _approved_origin(origin)
        self._profile_directory = profile_directory
        self._restore_failed = False
        self._initial_load_pending = False
        self.page = self.window = self._profile = self._requests = None
        self._pair_guard = pair_guard
        self._lock = Lock()
        self._pending = set()
        self._opened = self._closed = False
        self._epoch = 0
        self._personal_enabled = False
        self._personal_permits = {}
        self._personal_sent = set()
        self._saved_login_key = None
        self._saved_login_running = False
        self._saved_login_expiring = False
        self.requested.connect(self._run, Qt.ConnectionType.QueuedConnection)
        self.cancelled.connect(self._cancel_script, Qt.ConnectionType.QueuedConnection)

    def set_personal_writes_enabled(self, enabled):
        with self._lock:
            self._personal_enabled = bool(enabled) and not self._closed and self._saved_login_key is None
            if not self._personal_enabled:
                self._personal_permits.clear()

    def _issue_personal_write(self, operation, epoch, check_local):
        with self._lock:
            if (not self._personal_enabled or self._closed or epoch != self._epoch
                    or operation not in _WRITES):
                raise GatewayError('原站登录或个人办理方式已变化，本次请求未发送。')
            token = uuid4().hex
            self._personal_permits[token] = _PersonalPermit('/api/' + operation, epoch, monotonic() + _TIMEOUT,
                                                           check_local)
            return token

    def _accept_personal_write(self, request):
        for name, value in request.httpHeaders().items():
            if bytes(name).lower() != b'x-workbox-personal':
                continue
            token = bytes(value).decode('ascii', errors='replace')
            with self._lock:
                permit = self._personal_permits.get(token)
            if (permit is None or request.requestMethod() != b'POST' or request.requestUrl().path() != permit.path
                    or permit.check_local is not None and permit.check_local() is not True):
                return False
            with self._lock:
                if (self._personal_permits.pop(token, None) is not permit or not self._personal_enabled or self._closed
                        or permit.epoch != self._epoch or monotonic() >= permit.deadline):
                    return False
                self._personal_sent.add(token)
                return True
        return True

    def _finish_personal_write(self, token):
        with self._lock:
            self._personal_permits.pop(token, None)
            sent = token in self._personal_sent
            self._personal_sent.discard(token)
            return sent

    def request(self, operation, expected=None, *, expected_epoch=None, personal=False, check_local=None):
        with self._lock:
            if self._closed:
                raise GatewayError(_MESSAGES['closed'])
            if self._saved_login_key is not None and operation != 'open':
                raise GatewayError(_MESSAGES['account'])
            if not self._opened and operation != 'open':
                return self._epoch, {'account': None, 'rows': []}
        guard = self._pair_guard
        token = (self._issue_personal_write(operation, expected_epoch, check_local) if personal else
                 guard.write_token() if guard is not None and operation in _WRITES else None)
        job = _Request(operation, expected, expected_epoch, token, personal)
        dispatched = None
        try:
            with self._lock:
                if self._closed:
                    raise GatewayError(_MESSAGES['closed'])
                if self._saved_login_key is not None and operation != 'open':
                    raise GatewayError(_MESSAGES['account'])
                self._pending.add(job)
            self.requested.emit(job)
            if not job.ready.wait(_TIMEOUT + 1):
                self._finish(job, error='expired')
                self.cancelled.emit(job)
        finally:
            if token is not None:
                dispatched = self._finish_personal_write(token) if personal else guard.finish_write(token)
        if dispatched is False and (job.error == 'uncertain' or (job.result or {}).get('target')):
            raise GatewayError('原站请求未发送，请重新核对账号和页面。')
        if dispatched is True and job.error:
            raise ActionUncertain('原站请求已发送，请先回读核对，工具箱不会重发。')
        if job.error == 'uncertain':
            raise ActionUncertain('原站操作可能已执行，请先回读确认，工具箱不会重发。')
        if job.error:
            raise GatewayError(_MESSAGES.get(job.error, _MESSAGES['read']))
        return job.epoch, job.result

    def _finish(self, job, result=None, error='', *, interrupted=False):
        with self._lock:
            if job in self._pending:
                self._pending.remove(job)
                if job.operation in _WRITES and job.started and (interrupted or error == 'expired'):
                    error = 'uncertain'
                job.result, job.error = result, error
                job.ready.set()

    @Slot()
    def _identity_changed(self):
        self._invalidate_pair()
        self._mark_original_auth_change()
        self._cancel_obsolete_identity_jobs()
        if self._saved_login_running:
            self._expire_saved_login(self._saved_login_key)

    def _mark_original_auth_change(self):
        # The interceptor runs before login/logout is sent. Revoke old permits
        # under its own lock even if the GUI notification has not arrived yet.
        with self._lock:
            self._epoch += 1
            self._personal_permits.clear()

    @Slot()
    def _cancel_obsolete_identity_jobs(self):
        with self._lock:
            aged = [job for job in self._pending
                    if job.started and job.operation != 'open' and job.epoch != self._epoch]
        for job in aged:
            self._finish(job, error='account', interrupted=True)
            self._cancel_script(job)
        self.identity_invalidated.emit()

    def _invalidate_pair(self):
        if self._pair_guard is not None:
            self._pair_guard.invalidate()

    @Slot(object)
    def _cancel_script(self, job):
        if self.page is not None:
            key = json.dumps(job.key)
            self.page.runJavaScript(f'globalThis.workboxSitePending?.get({key})?.abort(); '
                                    f'delete globalThis[{key}];', _WORLD)

    def _new_profile(self):
        directory = self._profile_directory
        cookies = QWebEngineProfile.PersistentCookiesPolicy
        if directory is None:
            profile = QWebEngineProfile(self)
            profile.setPersistentCookiesPolicy(cookies.NoPersistentCookies)
        else:
            directory.mkdir(parents=True, exist_ok=True)
            path = str(directory.resolve())
            scope = sha256(f'{self.origin}\n{path}'.encode('utf-8')).hexdigest()
            profile = QWebEngineProfile('workbox-original-' + scope, self)
            profile.setPersistentStoragePath(path)
            profile.setCachePath(str(Path(path) / 'cache'))
            profile.setPersistentCookiesPolicy(cookies.ForcePersistentCookies)
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
        profile.setPersistentPermissionsPolicy(QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime)
        return profile

    def resume_from_profile(self) -> bool:
        """Load the existing profile in the GUI thread without showing the window."""
        directory = self._profile_directory
        if self._closed or self.window is not None or directory is None:
            return False
        try:
            if not directory.is_dir():
                return False
            self._new_window(restoring=True)
        except (OSError, RuntimeError):
            return False
        return True

    @Slot(bool)
    def _restore_finished(self, loaded):
        self._remember_initial_load(loaded)
        if not self._closed and self.page is not None:
            self.restored.emit(not self._restore_failed)

    @Slot(bool)
    def _remember_initial_load(self, loaded):
        self._initial_load_pending = False
        page = self.page
        if page is not None and not self._closed:
            self._restore_failed = not loaded or _origin_key(page.url()) != _origin_key(QUrl(self.origin))
            self._show_load_status('原站加载失败。请重试，或暂时用浏览器打开原站。'
                                   if self._restore_failed else '', retry=self._restore_failed)

    def _show_load_status(self, message, *, retry=False):
        if self.window is None:
            return
        bar = self.window.findChild(QWidget, 'originalSiteStatusBar')
        status = bar.findChild(QLabel, 'originalSiteStatus')
        status.setText(message)
        status.setVisible(bool(message))
        button = bar.findChild(QPushButton, 'originalSiteRetry')
        button.setText('重试' if retry else '重新加载')
        button.setEnabled(not self._initial_load_pending)

    @Slot()
    def _reload_original_home(self):
        if self._closed or self.page is None or self._initial_load_pending:
            return
        self._restore_failed = False
        self._initial_load_pending = True
        self._show_load_status('正在重新加载原站…')
        self.page.loadFinished.connect(self._restore_finished, Qt.ConnectionType.SingleShotConnection)
        self.page.load(QUrl(self.origin + '/'))

    def _original_renderer_terminated(self, *_args):
        if self._closed or self.page is None:
            return
        self._initial_load_pending = False
        self._restore_failed = True
        self._identity_changed()
        self._show_load_status('原站网页渲染已停止。请重试，或暂时用浏览器打开原站。', retry=True)

    def _new_window(self, *, restoring=False):
        profile = self._new_profile()
        window = QWidget(None, Qt.WindowType.Window | Qt.WindowType.WindowMinMaxButtonsHint
                         | Qt.WindowType.WindowCloseButtonHint)
        window.setWindowTitle('这是家 · 原站')
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        initial = QSize(1060, 720)
        if window.screen() is not None:
            initial = initial.boundedTo(window.screen().availableGeometry().size() * 0.95)
        window.resize(initial)
        layout = QVBoxLayout(window)
        layout.setContentsMargins(0, 0, 0, 0)
        view = QWebEngineView(window)
        view.setAccessibleName('这是家原站')
        self._add_original_site_toolbar(window, layout, view)
        layout.addWidget(view, 1)

        interceptor = _OriginRequests(self.origin, profile, self._pair_guard, self)
        interceptor.auth_changed.connect(self._cancel_obsolete_identity_jobs, Qt.ConnectionType.QueuedConnection)
        profile.setUrlRequestInterceptor(interceptor)
        profile.downloadRequested.connect(lambda download: download.cancel())
        page = _OriginalPage(profile, view, self.origin)
        observer = QWebEngineScript()
        observer.setName('workbox original-site account and interaction')
        observer.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        observer.setRunsOnSubFrames(False)
        observer.setWorldId(_WORLD)
        observer.setSourceCode(OBSERVE)
        page.scripts().insert(observer)
        page.loadStarted.connect(self._identity_changed)
        finish_load = self._restore_finished if restoring else self._remember_initial_load
        page.loadFinished.connect(finish_load, Qt.ConnectionType.SingleShotConnection)
        page.renderProcessTerminated.connect(self._original_renderer_terminated)
        view.setPage(page)
        self.page, self.window, self._profile, self._requests = page, window, profile, interceptor
        with self._lock:
            self._opened = True
        self._initial_load_pending = True
        self._show_load_status('正在加载原站…')
        page.load(QUrl(self.origin + '/'))

    def _add_original_site_toolbar(self, window, layout, view):
        bar = QWidget(window)
        bar.setObjectName('originalSiteStatusBar')
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        status_layout = QHBoxLayout(bar)
        status = QLabel(bar)
        status.setObjectName('originalSiteStatus')
        status.setWordWrap(True)
        retry = QPushButton('重试', bar)
        retry.setObjectName('originalSiteRetry')
        retry.clicked.connect(self._reload_original_home)
        status_layout.addWidget(status)
        status_layout.addStretch(1)
        label = QLabel('页面缩放(&Z)', bar)
        zoom = QComboBox(bar)
        zoom.setObjectName('originalSiteZoom')
        zoom.setAccessibleName('原站页面缩放')
        zoom.setToolTip('窄窗口下可缩小页面查看右侧内容。选择 100% 恢复原始大小。')
        for percent in (50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200):
            zoom.addItem(f'{percent}%', percent / 100)
        zoom.setCurrentText('100%')
        zoom.currentIndexChanged.connect(lambda index: view.setZoomFactor(zoom.itemData(index)))
        label.setBuddy(zoom)
        status_layout.addWidget(label)
        status_layout.addWidget(zoom)
        status_layout.addWidget(retry)
        layout.addWidget(bar)

    def _show_window(self):
        if self.window.isMinimized():
            self.window.setWindowState(self.window.windowState() & ~Qt.WindowState.WindowMinimized)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def start_saved_login(self, username: str, password: str) -> bool:
        """Start one same-origin login attempt on the GUI thread."""
        if (QThread.currentThread() != self.thread() or not isinstance(username, str) or not username.strip()
                or not isinstance(password, str) or not password):
            return False
        with self._lock:
            if self._closed or self._saved_login_key is not None:
                return False
            key = 'workboxSavedLogin' + uuid4().hex
            self._saved_login_key = key
            self._personal_enabled = False
        self._identity_changed()
        deadline = monotonic() + _TIMEOUT
        utc_deadline = int((time() + _TIMEOUT) * 1000)

        def launch():
            if self._saved_login_key != key:
                return
            try:
                if self.page is None:
                    self._new_window()
                elif self._restore_failed:
                    self._reload_original_home()
                wait_for_page(self.page)
            except (OSError, RuntimeError):
                self._finish_saved_login(key, 'unavailable')

        def wait_for_page(page):
            if self._saved_login_key != key:
                return
            if self.page is not page or monotonic() >= deadline:
                self._finish_saved_login(key, 'unavailable')
            elif self._initial_load_pending or page.isLoading():
                QTimer.singleShot(40, self, lambda: wait_for_page(page))
            elif self._restore_failed or _origin_key(page.url()) != _origin_key(QUrl(self.origin)):
                self._finish_saved_login(key, 'unavailable')
            else:
                self._run_saved_login(page, key, username.strip(), password, utc_deadline)

        QTimer.singleShot(0, self, launch)
        QTimer.singleShot(_TIMEOUT * 1000, self, lambda: self._expire_saved_login(key))
        return True

    def _run_saved_login(self, page, key, username, password, utc_deadline):
        # Authentication requests revoke the normal identity epoch. This isolated
        # job belongs to the same page, rather than carrying the pre-login epoch.
        self._saved_login_running = True
        arguments = json.dumps(dict(origin=self.origin, username=username, password=password,
                                    deadline=utc_deadline, requestKey=key))
        quoted_key = json.dumps(key)
        start = (f'(()=>{{const state=globalThis[{quoted_key}]={{started:false,result:null}};'
                 f'({SAVED_LOGIN})({arguments},state).then(result=>{{state.result=result;}});return true;}})()')
        inspect = (f'(()=>{{const state=globalThis[{quoted_key}];'
                   'return state?.result ? JSON.stringify(state) : "";})()')

        def poll():
            if self._saved_login_key != key or self._saved_login_expiring:
                return
            if self.page is not page or _origin_key(page.url()) != _origin_key(QUrl(self.origin)):
                self._finish_saved_login(key, 'unavailable', discard=True)
                return
            try:
                page.runJavaScript(inspect, _WORLD, received)
            except RuntimeError:
                self._finish_saved_login(key, 'unavailable', discard=True)

        def received(raw):
            if self._saved_login_key != key or self._saved_login_expiring or self.page is not page:
                return
            if not raw:
                QTimer.singleShot(40, self, poll)
                return
            try:
                state = json.loads(raw)
                result, started = state['result'], state['started']
                if result not in ('ready', 'unavailable', 'manual-required') or type(started) is not bool:
                    raise ValueError
            except (TypeError, ValueError, KeyError):
                result, started = 'unavailable', True
            # Release the page outside the WebEngine script callback.
            discard = started and result != 'ready'

            def finish():
                if not self._saved_login_expiring and self.page is page:
                    self._finish_saved_login(key, result, discard=discard)

            QTimer.singleShot(0, self, finish)

        try:
            page.runJavaScript(start, _WORLD, lambda _: poll())
        except RuntimeError:
            self._finish_saved_login(key, 'unavailable')

    def _expire_saved_login(self, key):
        if self._saved_login_key != key or self._saved_login_expiring:
            return
        page = self.page
        if not self._saved_login_running or page is None:
            self._finish_saved_login(key, 'unavailable')
            return
        self._saved_login_expiring = True
        quoted_key = json.dumps(key)
        # Stop the probe and observe the native action marker in the same
        # renderer turn. A responsive, untouched form can stay open.
        probe = (f'(()=>{{globalThis.workboxSitePending?.get({quoted_key})?.abort();'
                 f'return globalThis[{quoted_key}]?.started ?? null;}})()')

        def finish(started):
            QTimer.singleShot(0, self, lambda: self._finish_saved_login(
                key, 'unavailable', discard=started is not False))

        try:
            page.runJavaScript(probe, _WORLD, finish)
        except RuntimeError:
            self._finish_saved_login(key, 'unavailable', discard=True)
            return
        QTimer.singleShot(500, self, lambda: self._finish_saved_login(key, 'unavailable', discard=True))

    def _finish_saved_login(self, key, result, *, discard=False):
        with self._lock:
            if key is None or self._saved_login_key != key:
                return
            self._saved_login_key = None
            if discard:
                self._opened = False
        was_running, self._saved_login_running = self._saved_login_running, False
        self._saved_login_expiring = False
        if discard:
            # The native submit/logout handler has its own async requests.
            # Aborting the observation script cannot stop those requests.
            self._dispose_original_window()
        elif was_running and self.page is not None:
            quoted_key = json.dumps(key)
            try:
                self.page.runJavaScript(f'globalThis.workboxSitePending?.get({quoted_key})?.abort(); '
                                        f'delete globalThis[{quoted_key}];', _WORLD)
            except RuntimeError:
                pass
        self.saved_login_finished.emit(result)

    @Slot(object)
    def _run(self, job):
        with self._lock:
            if self._closed or job not in self._pending:
                return
            active = monotonic() < job.deadline
            authorized = ((job.expected_epoch is None or job.expected_epoch == self._epoch)
                          and (self._saved_login_key is None or job.operation == 'open'))
            if active and authorized:
                job.started, job.epoch = True, self._epoch
        if not active:
            self._finish(job, error='expired')
            return
        if not authorized:
            self._finish(job, error='account')
            return
        if job.operation == 'open':
            try:
                if self.window is None:
                    self._new_window()
                elif self._restore_failed:
                    self._reload_original_home()
            except (OSError, RuntimeError):
                self._finish(job, error='origin')
                return
            self._show_window()
            self._finish(job, result={})
            return

        page = self.page
        if page is None or _origin_key(page.url()) != _origin_key(QUrl(self.origin)):
            self._finish(job, result={'account': None, 'rows': []})
            return
        arguments = json.dumps(dict(origin=self.origin, operation=job.operation, expected=job.expected,
                                    deadline=job.utc_deadline, remaining=max(0, (job.deadline - monotonic()) * 1000),
                                    requestKey=job.key, writeToken=job.write_token, personal=job.personal))
        key = json.dumps(job.key)
        start = f'Promise.resolve(({OPERATE})({arguments})).then(r=>globalThis[{key}]=r); true'
        inspect = (f'(()=>{{const result=globalThis[{key}]; delete globalThis[{key}];'
                   f'return result?JSON.stringify(result):"";}})()')

        def poll():
            if job.ready.is_set():
                return
            if self.page is not page or self._epoch != job.epoch or monotonic() >= job.deadline:
                self._finish(job, error='expired', interrupted=True)
                self._cancel_script(job)
                return
            try:
                page.runJavaScript(inspect, _WORLD, received)
            except RuntimeError:
                self._finish(job, error='closed', interrupted=True)

        def received(raw):
            if job.ready.is_set():
                return
            if not raw:
                QTimer.singleShot(40, self, poll)
                return
            if self.page is not page or self._epoch != job.epoch:
                self._finish(job, error='account', interrupted=True)
                return
            try:
                result = json.loads(raw)
            except (TypeError, ValueError):
                self._finish(job, error='read', interrupted=True)
                return
            error = result.get('error', '')
            if not error and job.operation == 'reveal' and result.get('target'):
                self._show_window()
            self._finish(job, result=result, error=error)

        try:
            page.runJavaScript(start, _WORLD, lambda _: poll())
        except RuntimeError:
            self._finish(job, error='closed', interrupted=True)

    @Slot()
    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed, self._opened = True, False
            self._personal_permits.clear()
            pending = tuple(self._pending)
            saved_login_key = self._saved_login_key
        self._invalidate_pair()
        for job in pending:
            self._finish(job, error='closed', interrupted=True)
        self._dispose_original_window()
        self._finish_saved_login(saved_login_key, 'unavailable')

    def _dispose_original_window(self):
        page, window, profile = self.page, self.window, self._profile
        self.page = self.window = self._profile = self._requests = None
        self._restore_failed = self._initial_load_pending = False
        if page is not None:
            page.runJavaScript('globalThis.workboxSiteClosed=true; '
                               'globalThis.workboxSitePending?.forEach(entry => entry.abort());', _WORLD)
            page.triggerAction(QWebEnginePage.WebAction.Stop)
            delete(page)
        if window is not None:
            window.close()
            window.deleteLater()
        if profile is not None:
            profile.setUrlRequestInterceptor(None)
            # 退出时 Qt 事件循环可能已停止。先销毁页，再关闭配置以写回登录状态。
            delete(profile)


@dataclass(frozen=True, slots=True)
class SiteSubmissionReceipt:
    task_id: str
    account: str
    submitted_now: bool


class QtSiteGateway:
    """Present verified material facts to the worker without exposing the browser session."""

    provides_fresh_completion_readback = True

    def __init__(self, session):
        self._session = session
        self.base_url = session.origin
        self._account = self._observation = self._epoch = None
        self._unresolved = set()

    def close(self):
        self._account = self._observation = self._epoch = None

    def open_login(self):
        self._session.request('open')

    def _observe(self, epoch, identity):
        if self._observation is not None and (self._observation != identity or self._epoch != epoch):
            self._session._invalidate_pair()
        if not identity:
            self._account = self._observation = self._epoch = None
        elif self._observation != identity or self._epoch != epoch:
            identifier = uuid4().hex
            role = 'material' if identity['role'] == '材料' else 'code'
            self._account = Account('live-' + identifier, identity['name'], role, identifier, identity['username'])
            self._observation, self._epoch = identity, epoch
        return self._account

    def current_account(self):
        epoch, result = self._session.request('identity')
        return self._observe(epoch, result.get('account'))

    @staticmethod
    def _task(account, row):
        identifier, title = row.get('id'), row.get('title')
        if (not isinstance(identifier, str) or not identifier.isascii() or not identifier.isdecimal() or
                identifier.startswith('0') or len(identifier) > 16 or int(identifier) > 2**53 - 1 or
                not isinstance(title, str) or not title):
            raise GatewayError('原站项目编号或全名不完整，请在原站核对。')
        owner, updated, status = row.get('owner'), row.get('updated'), row.get('status')
        if not all(isinstance(value, str) for value in (owner, updated, status)) or not owner or not status:
            raise GatewayError('原站项目负责人或工序不完整，请在原站核对。')
        basis = (identifier, title, _normalized(account.username), owner, updated, status)
        digest = sha256(json.dumps(basis, ensure_ascii=False).encode()).hexdigest()
        urgency = _metadata_text(row.get('urgency'))
        return Task(identifier, title, account.id, _STAGES.get(status, Stage.UNKNOWN), 'observed-' + digest,
                    original_batch_id=_metadata_text(row.get('batchId')),
                    original_batch_name=_metadata_text(row.get('batchName')),
                    original_urgency=urgency if urgency in _URGENCIES else '')

    def snapshot(self):
        epoch, result = self._session.request('snapshot')
        account = self._observe(epoch, result.get('account'))
        rows = result['rows'] if account else ()
        tasks = tuple(self._task(account, row) for row in rows)
        if len({task.id for task in tasks}) != len(tasks):
            raise GatewayError('原站本人材料有重复编号，请在原站核对。')
        if (result.get('completeRead') is True and all(
                isinstance(row.get('ownerAccount'), str) and
                _normalized(row['ownerAccount']) == _normalized(account.username) for row in rows)):
            def observation_time(task, row):
                completion = row.get('completionObservedAt')
                stamp = completion if task.stage is Stage.COMPLETED else row['updated']
                # OPERATE's two fallback paths never populate both fields. Only an
                # explicit, nonempty lastOperatedAt can prove a site-local timestamp.
                explicit = (row.get('timestampUnavailable') is False and
                            bool(completion) and completion == row['updated'])
                return _site_timestamp(stamp, explicit_operation=explicit)

            tasks = tuple(replace(task, website_verified_revision=task.revision, website_observed_at=stamp)
                          if task.stage is not Stage.UNKNOWN and ((stamp := observation_time(task, row)) or (
                              task.stage is Stage.COMPLETED and row.get('timestampUnavailable') is True
                              and row.get('completionObservedAt') == row['updated'] == ''))
                          else task for row, task in zip(rows, tasks))
        return Snapshot(account, tasks)

    def poll_snapshot(self):
        return self.snapshot()

    def refresh_snapshot(self):
        return self.snapshot()

    def task(self, task_id):
        return next((item for item in self.snapshot().tasks if item.id == task_id), None)

    def _request_target(self, account, task, operation, known=None, *, personal=False, check_local=None):
        if (account is None or account.role != 'material' or account != self._account or task.owner_id != account.id or
                not isinstance(task.id, str) or not task.id.isascii() or not task.id.isdecimal() or
                task.id.startswith('0') or len(task.id) > 16 or int(task.id) > 2**53 - 1 or not task.title):
            raise GatewayError('请先核对原站材料账号以及本人项目编号。')
        expected = {**(known or {}), 'account': self._observation, 'id': task.id, 'title': task.title}
        options = {'personal': True, 'check_local': check_local} if personal else {}
        epoch, result = self._session.request(operation, expected, expected_epoch=self._epoch, **options)
        if self._observe(epoch, result.get('account')) != account or not result.get('target'):
            raise GatewayError(_MESSAGES['account'])
        return result['target']

    def reveal_task(self, account, task):
        row = self._request_target(account, task, 'target')
        if self._task(account, row) != task:
            raise GatewayError(_MESSAGES['target'])
        self._request_target(account, task, 'reveal', known=row)

    def refresh_personal_worklist(self, account, task) -> bool:
        """Refresh the current materials view after verifying a completion."""
        if task.stage is not Stage.COMPLETED:
            return False
        try:
            row = self._request_target(account, task, 'target')
            if self._task(account, row) != task:
                return False
            refreshed = self._request_target(account, task, 'refresh-personal-worklist', known=row)
        except GatewayError:
            return False
        return refreshed.get('refreshed') is True

    def read_material_task(self, account, task):
        return self._task(account, self._request_target(account, task, 'target'))

    def read_submission(self, account, task):
        stage = self.read_material_task(account, task).stage
        if stage is Stage.COMPLETED:
            self._clear_task_uncertainty(account, task)
            return True
        if stage not in (Stage.READY, Stage.WORKING, Stage.RETURNED):
            raise GatewayError(_MESSAGES['target'])
        return False

    def start_verified(self, account, task, *, check_accounts=None, phase_observer=None, personal=False,
                       check_local=None):
        return self._apply_phase(account, task, 'start', (Stage.READY, Stage.RETURNED), Stage.WORKING,
                                 check_accounts, phase_observer, personal, check_local)

    def complete_verified(self, account, task, *, check_accounts=None, phase_observer=None, personal=False,
                          check_local=None):
        completed = self._apply_phase(account, task, 'complete', (Stage.WORKING,), Stage.COMPLETED,
                                      check_accounts, phase_observer, personal, check_local)
        self._clear_task_uncertainty(account, task)
        return completed

    def _clear_task_uncertainty(self, account, task):
        key = (_normalized(account.username), task.id)
        self._unresolved.difference_update((*key, phase) for phase in ('start', 'complete'))

    def _apply_phase(self, account, task, phase, allowed, desired, check_accounts, phase_observer, personal, check_local):
        if check_accounts is not None:
            check_accounts()
        row = self._request_target(account, task, 'target')
        key = (_normalized(account.username), task.id, phase)
        if key in self._unresolved:
            raise ActionUncertain('上次原站请求尚未核实，请在原站核对状态。')
        current = self._task(account, row)
        if current != task or current.stage not in allowed:
            raise GatewayError(_MESSAGES['target'])

        # The observer must finish its durable reservation before requesting a network permit.
        if phase_observer is not None:
            phase_observer(phase, 'before_dispatch')
        try:
            verified = self._request_target(account, task, phase + '-material', known=row, personal=personal,
                                            check_local=check_local)
        except ActionUncertain:
            self._unresolved.add(key)
            self._record_phase(phase_observer, phase, 'uncertain')
            raise
        except GatewayError:
            self._record_phase(phase_observer, phase, 'not_sent')
            raise
        try:
            result = self._task(account, verified)
            if result.stage is not desired:
                self._record_phase(phase_observer, phase, 'uncertain')
                raise ActionUncertain('原站响应后的材料工序未确认，请回读核对。')
            self._record_phase(phase_observer, phase, 'verified')
        except GatewayError as error:
            self._unresolved.add(key)
            raise ActionUncertain(str(error)) from error
        if check_accounts is not None:
            try:
                check_accounts()
            except GatewayError as error:
                raise ActionUncertain('原站已核实该工序，请恢复账号确认后再核对。') from error
        return result

    @staticmethod
    def _record_phase(observer, phase, event):
        if observer is not None:
            try:
                observer(phase, event)
            except Exception as error:
                raise ActionUncertain('未能保存原站阶段记录，请回读核对。') from error

    def submit_verified(self, account, task, *, check_accounts=None, phase_observer=None):
        if check_accounts is not None:
            check_accounts()
        current = self.read_material_task(account, task)
        if current.stage is Stage.COMPLETED:
            self._clear_task_uncertainty(account, task)
            return SiteSubmissionReceipt(task.id, account.username, False)
        key = (_normalized(account.username), task.id)
        if any((*key, phase) in self._unresolved for phase in ('start', 'complete')):
            raise ActionUncertain('上次原站请求尚未核实，请在原站核对状态。')
        if current != task:
            raise GatewayError(_MESSAGES['target'])
        progressed = current.stage in (Stage.READY, Stage.RETURNED)
        if progressed:
            current = self.start_verified(account, current, check_accounts=check_accounts,
                                          phase_observer=phase_observer)
        try:
            self.complete_verified(account, current, check_accounts=check_accounts,
                                   phase_observer=phase_observer)
        except ActionUncertain:
            raise
        except GatewayError as error:
            if progressed:
                raise ActionUncertain('原站已有工序变化，请回读核对后再处理。') from error
            raise
        return SiteSubmissionReceipt(task.id, account.username, True)

    def begin(self, account, task, request_id):
        raise GatewayError('请完成办公室交件核对，再办理原站材料。')

    def submit(self, account, task, request_id, material):
        raise GatewayError('请完成办公室交件核对，再办理原站材料。')
