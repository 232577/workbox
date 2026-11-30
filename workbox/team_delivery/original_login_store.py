"""用 Windows 凭据管理器保存本机配置的原站账号。"""

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

try:
    from pywintypes import error as _WindowsError
    import win32cred
except ImportError:
    _WindowsError = OSError
    win32cred = None


_NOT_FOUND = 1168
_MAX_BLOB_BYTES = 5 * 512
_UNAVAILABLE = '无法访问 Windows 凭据管理器。'
_INVALID_CREDENTIAL = '这是家登录凭据格式无效或超出长度限制。'


class OriginalLoginStoreError(ValueError):
    """凭据操作失败，错误文本不包含账号或密码。"""


@dataclass(frozen=True)
class OriginalLoginCredential:
    username: str
    password: str = field(repr=False)


def _target_name(data_root: Path, origin: str) -> str:
    try:
        address = urlsplit(origin)
        host = address.hostname
        default_ports = {'http': 80, 'https': 443}
        if (address.scheme not in default_ports or not host or address.username is not None
                or address.path not in ('', '/') or address.query or address.fragment):
            raise ValueError
        port = address.port
        if port is None:
            port = default_ports[address.scheme]
        root = os.path.normcase(str(data_root.resolve()))
        scope = json.dumps((address.scheme, host, port, root), ensure_ascii=False).encode('utf-8')
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        raise OriginalLoginStoreError('无法确定这是家登录凭据的保存范围。') from None
    return 'WorkBox/OriginalLogin/' + hashlib.sha256(scope).hexdigest()


def _validate(credential: OriginalLoginCredential) -> None:
    if (not isinstance(credential, OriginalLoginCredential) or type(credential.username) is not str
            or not credential.username.strip() or type(credential.password) is not str
            or not credential.password):
        raise OriginalLoginStoreError(_INVALID_CREDENTIAL)


def _backend():
    if win32cred is None:
        raise OriginalLoginStoreError(_UNAVAILABLE)
    return win32cred


class OriginalLoginStore:
    def __init__(self, data_root: Path, origin: str) -> None:
        self._target = _target_name(data_root, origin)

    def read(self) -> OriginalLoginCredential | None:
        backend = _backend()
        try:
            entry = backend.CredRead(self._target, backend.CRED_TYPE_GENERIC, 0)
        except (ImportError, OSError, TypeError, _WindowsError) as error:
            if getattr(error, 'winerror', None) == _NOT_FOUND:
                return None
            raise OriginalLoginStoreError(_UNAVAILABLE) from None
        try:
            blob = entry['CredentialBlob']
            if type(blob) is not bytes or len(blob) > _MAX_BLOB_BYTES:
                raise ValueError
            data = json.loads(blob.decode('utf-16-le'))
            if (type(data) is not dict or set(data) != {'version', 'username', 'password'}
                    or type(data['version']) is not int or data['version'] != 1):
                raise ValueError
            credential = OriginalLoginCredential(data['username'], data['password'])
            _validate(credential)
        except (KeyError, TypeError, ValueError):
            raise OriginalLoginStoreError(_INVALID_CREDENTIAL) from None
        return credential

    def save(self, credential: OriginalLoginCredential) -> None:
        _validate(credential)
        try:
            blob = json.dumps({'version': 1, 'username': credential.username, 'password': credential.password},
                              ensure_ascii=False, separators=(',', ':'))
            size = len(blob.encode('utf-16-le'))
        except UnicodeError:
            raise OriginalLoginStoreError(_INVALID_CREDENTIAL) from None
        if size > _MAX_BLOB_BYTES:
            raise OriginalLoginStoreError(_INVALID_CREDENTIAL)
        backend = _backend()
        try:
            backend.CredWrite({
                'Type': backend.CRED_TYPE_GENERIC,
                'TargetName': self._target,
                'CredentialBlob': blob,
                'Persist': backend.CRED_PERSIST_LOCAL_MACHINE,
            }, 0)
        except (ImportError, OSError, TypeError, ValueError, _WindowsError):
            raise OriginalLoginStoreError(_UNAVAILABLE) from None

    def remove(self) -> None:
        backend = _backend()
        try:
            backend.CredDelete(self._target, backend.CRED_TYPE_GENERIC, 0)
        except (ImportError, OSError, TypeError, _WindowsError) as error:
            if getattr(error, 'winerror', None) != _NOT_FOUND:
                raise OriginalLoginStoreError(_UNAVAILABLE) from None
