"""Per-database desktop startup lease; does not open or create a database."""

import hashlib

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from workbox.projects.database import canonical_database_path


class DesktopDataSession:
    def __init__(self, path):
        self.path = canonical_database_path(path)
        self.lock = QLockFile(str(self.path) + '.session.lock')
        self.lock.setStaleLockTime(0)
        # Compatibility with installed builds and existing recovery tools.
        self.server_name = 'WorkBox-' + hashlib.sha256(str(self.path).casefold().encode()).hexdigest()[:24]
        self.server = None

    def try_acquire(self, *, activate_existing=False):
        # First-run data may not exist yet. Only the lock's parent directory
        # and the lock itself may be created before acquiring ownership.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.lock.tryLock(0):
            return True
        if self.lock.error() != QLockFile.LockError.LockFailedError:
            raise OSError('无法获取 WorkBox 本地数据会话锁，请检查数据目录权限。')
        if activate_existing:
            self._request_activation()
        return False

    def _request_activation(self):
        socket = QLocalSocket()
        socket.connectToServer(self.server_name)
        if socket.waitForConnected(1000):
            socket.write(b'activate')
            socket.waitForBytesWritten(1000)
            socket.disconnectFromServer()

    def listen(self):
        if not self.lock.isLocked():
            raise RuntimeError('只有持有数据会话锁的实例可以接受切换请求。')
        if self.server is None:
            server = QLocalServer()
            QLocalServer.removeServer(self.server_name)
            if not server.listen(self.server_name):
                raise OSError('无法建立本地单实例通信。')
            self.server = server
        return self.server

    def release(self):
        if self.server is not None:
            self.server.close()
            self.server = None
        if self.lock.isLocked():
            self.lock.unlock()
