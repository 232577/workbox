import json
import sys
from uuid import uuid4

import pytest


class _NativeError(OSError):
    def __init__(self, code):
        super().__init__('synthetic error text')
        self.winerror = code


class _FakeCredentialManager:
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    def __init__(self):
        self.entries = {}

    def CredRead(self, target, kind, flags):
        if (target, kind) not in self.entries:
            raise _NativeError(1168)
        return self.entries[target, kind]

    def CredWrite(self, entry, flags):
        self.entries[entry['TargetName'], entry['Type']] = {
            **entry, 'CredentialBlob': entry['CredentialBlob'].encode('utf-16-le'),
        }

    def CredDelete(self, target, kind, flags):
        if self.entries.pop((target, kind), None) is None:
            raise _NativeError(1168)


@pytest.fixture
def store_module():
    from workbox.team_delivery import original_login_store
    return original_login_store


@pytest.fixture
def fake_backend(monkeypatch, store_module):
    backend = _FakeCredentialManager()
    monkeypatch.setattr(store_module, 'win32cred', backend)
    return backend


def test_credentials_are_scoped_and_password_is_preserved(tmp_path, fake_backend, store_module):
    store = store_module.OriginalLoginStore(tmp_path, 'https://EXAMPLE.invalid:443/')
    credential = store_module.OriginalLoginCredential('匿名账号', ' 密码\t ')
    assert store.read() is None
    assert credential.password not in repr(credential)
    store.save(credential)
    assert store_module.OriginalLoginStore(tmp_path / 'folder' / '..', 'https://example.invalid').read() == credential
    assert store_module.OriginalLoginStore(tmp_path / 'different', 'https://example.invalid').read() is None
    assert store_module.OriginalLoginStore(tmp_path, 'https://another.invalid').read() is None

    entry, = fake_backend.entries.values()
    assert entry['Persist'] == fake_backend.CRED_PERSIST_LOCAL_MACHINE
    assert entry['Type'] == fake_backend.CRED_TYPE_GENERIC
    assert credential.username not in entry['TargetName']
    assert str(tmp_path) not in entry['TargetName']
    assert json.loads(entry['CredentialBlob'].decode('utf-16-le')) == {
        'version': 1, 'username': credential.username, 'password': credential.password,
    }

    store.remove()
    store.remove()
    assert store.read() is None


def test_errors_do_not_expose_native_details_or_stored_values(tmp_path, fake_backend, store_module, monkeypatch):
    store = store_module.OriginalLoginStore(tmp_path, 'https://example.invalid')
    credential = store_module.OriginalLoginCredential('anonymous-user', 'anonymous-marker')
    store.save(credential)
    entry, = fake_backend.entries.values()
    entry['CredentialBlob'] = '{"version":9,"username":"anonymous-user","password":"anonymous-marker"}'.encode('utf-16-le')
    with pytest.raises(store_module.OriginalLoginStoreError) as corrupt:
        store.read()
    assert 'anonymous-marker' not in str(corrupt.value)

    def fail(*args):
        raise _NativeError(5)

    for method, operation in [(store.read, 'CredRead'), (store.remove, 'CredDelete'),
                              (lambda: store.save(credential), 'CredWrite')]:
        monkeypatch.setattr(fake_backend, operation, fail)
        with pytest.raises(store_module.OriginalLoginStoreError) as denied:
            method()
        assert 'synthetic error text' not in str(denied.value)
        assert 'anonymous-marker' not in str(denied.value)


def test_oversize_payload_is_rejected_before_writing(tmp_path, fake_backend, store_module):
    store = store_module.OriginalLoginStore(tmp_path, 'https://example.invalid')
    with pytest.raises(store_module.OriginalLoginStoreError):
        store.save(store_module.OriginalLoginCredential('anonymous', '界' * 1300))
    assert not fake_backend.entries


def test_existing_credential_read_reports_missing_native_dependency(tmp_path, fake_backend, store_module, monkeypatch):
    store = store_module.OriginalLoginStore(tmp_path, 'https://example.invalid')
    store.save(store_module.OriginalLoginCredential('anonymous-user', 'anonymous-marker'))
    assert fake_backend.entries

    def read_with_missing_dependency(*args):
        raise ModuleNotFoundError("No module named 'win32timezone'", name='win32timezone')

    monkeypatch.setattr(fake_backend, 'CredRead', read_with_missing_dependency)
    with pytest.raises(store_module.OriginalLoginStoreError) as error:
        store.read()
    assert str(error.value) == '无法访问 Windows 凭据管理器。'
    assert error.value.__suppress_context__


@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows Credential Manager')
def test_windows_credential_manager_roundtrips_isolated_entry(tmp_path, store_module):
    store = store_module.OriginalLoginStore(tmp_path / uuid4().hex, 'https://example.invalid')
    first = store_module.OriginalLoginCredential('匿名测试', ' أ 空格保留🔒 ')
    replacement = store_module.OriginalLoginCredential('匿名更换', ' 备用 ')
    try:
        assert store.read() is None
        store.save(first)
        assert store.read() == first
        store.save(replacement)
        assert store.read() == replacement
    finally:
        store.remove()
    assert store.read() is None
