"""Versioned, data-only controls for WorkBox's approved original-site workflow."""
from dataclasses import dataclass
import json
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping

CONFIG_NAME = '原站操作配置.json'
MAX_BYTES = 8192
_ACTIONS = frozenset({'reveal', 'refresh-personal-worklist', 'start-material', 'complete-material'})
_LOCATORS = MappingProxyType({
    'materialList': 'matList', 'materialPager': 'matPager', 'personalOnly': 'matMine',
    'completedToggle': 'matCompletedToggle', 'refreshButton': 'refreshApp', 'refreshStatus': 'refreshStatus',
})
_ID = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,63}')


class SiteOperationProfileError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class SiteOperationProfile:
    locators: Mapping[str, str]
    allowed_actions: frozenset[str]

    def permits(self, operation: str) -> bool:
        return operation in {'open', 'identity', 'snapshot', 'target'} or operation in self.allowed_actions


def default_profile():
    return SiteOperationProfile(_LOCATORS, _ACTIONS)


def _pairs(entries):
    found = {}
    for key, value in entries:
        if key in found:
            raise SiteOperationProfileError('原站操作配置有重复字段。')
        found[key] = value
    return found


def parse_profile(data: bytes) -> SiteOperationProfile:
    """No scripts, network locations, headers or arbitrary actions."""
    if not 0 < len(data) <= MAX_BYTES:
        raise SiteOperationProfileError('原站操作配置为空或过大。')
    try:
        root = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_pairs)
    except SiteOperationProfileError:
        raise
    except (ValueError, UnicodeError, RecursionError):
        raise SiteOperationProfileError('原站操作配置不是有效的 JSON。') from None
    if (type(root) is not dict or set(root) - {'version', 'locators', 'allowed_actions'} or
            type(root.get('version')) is not int or root['version'] != 1):
        raise SiteOperationProfileError('原站操作配置的版本或字段不受支持。')
    locators = root.get('locators', {})
    if type(locators) is not dict or set(locators) - _LOCATORS.keys() or any(
        not isinstance(value, str) or not _ID.fullmatch(value) for value in locators.values()
    ):
        raise SiteOperationProfileError('原站定位只能使用已支持的控件名称和单一 HTML ID。')
    merged = dict(_LOCATORS, **locators)
    if len(set(merged.values())) != len(merged):
        raise SiteOperationProfileError('原站定位不能将不同控件指向同一个 ID。')
    actions = root.get('allowed_actions', list(_ACTIONS))
    if (type(actions) is not list or
            any(not isinstance(action, str) or action not in _ACTIONS for action in actions) or
            len(set(actions)) != len(actions)):
        raise SiteOperationProfileError('原站配置包含重复或不支持的动作。')
    return SiteOperationProfile(MappingProxyType(merged), frozenset(actions))


def load_profile(path: Path | None) -> SiteOperationProfile:
    if path is None:
        return default_profile()
    try:
        with path.open('rb') as stream:
            return parse_profile(stream.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return default_profile()
    except OSError:
        raise SiteOperationProfileError('无法读取本机原站操作配置。') from None
