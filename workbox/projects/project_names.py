"""Comparison-only project names; never rewrite display names or source paths."""

import re
import unicodedata
from enum import IntEnum


_APP_SPACING = re.compile(r' +(?=APP(?:\s*v?\d+(?:\.\d+)*)?(?:$|_))', re.IGNORECASE)
_DOTTED_VERSION = r'[0-9]+(?:\.[0-9]+)+'
_BARE_VERSION = r'[0-9]{1,3}(?:\.[0-9]+)+'
_VERSION_SUFFIX = re.compile(
    rf'(?P<base>.+?)(?:[ _-]*v\s*{_DOTTED_VERSION}'
    rf'|[ _-]+(?:v\s*[0-9]+|{_BARE_VERSION})'
    rf'|[ _-]*\(\s*(?:v\s*[0-9]+(?:\.[0-9]+)*|{_BARE_VERSION})\s*\))',
    re.IGNORECASE,
)
_LIST_NUMBER = re.compile(r'^(?P<number>[0-9]{1,3})(?:\. |\.(?=[^\W\d_])|[)、] ?)(?P<title>\S.*)$')
_GLUED_LIST_NUMBER = re.compile(r'(?P<number>[1-9][0-9]{0,2})(?P<title>[\u3400-\u9fff].+)$')
_NUMBER_WIDTHS = str.maketrans('０１２３４５６７８９．）', '0123456789.)')
_MEANINGFUL_NUMBER_START = re.compile(r'^[号年月日台层栋期级组类型代式轴色相档轮维路线区段分秒元吨米寸度倍]|^(?:毫米|千米|厘米|微米|纳米|公里|千克|毫升|千瓦)|^万(?:吨|米|元|千瓦)|^键(?!盘)')


class OriginalSiteNameMatch(IntEnum):
    NONE = 0
    OMITTED_VERSION = 1
    OMITTED_NUMBER = 2
    FORMATTED_NUMBER = 3
    FULL = 4


def normalized_project_name(value: str) -> str:
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    # APP 结尾（含版本或下划线附注）前的空白无身份意义；其他词间空格保持。
    return _APP_SPACING.sub('', value)


def project_name_key(value: str) -> str:
    return normalized_project_name(value).casefold()


# Comparison alone may omit ONE trailing explicitly labelled abbreviation.
# NFKC handles full-width ASCII; paired brackets must be of the same kind.
_SHORT_LABEL_VALUE = r'\s*简称\s*:\s*[^\s()\[\]【】:][^()\[\]【】:\r\n]{0,79}\s*'
_SHORT_LABEL = re.compile(
    rf'(?P<base>.+?)\s*(?:\({_SHORT_LABEL_VALUE}\)|\[{_SHORT_LABEL_VALUE}\]|【{_SHORT_LABEL_VALUE}】)$'
)


def explicit_short_label_base(title: str) -> str | None:
    if '简称' not in title:
        return None
    key = project_name_key(title)
    match = _SHORT_LABEL.fullmatch(key)
    if not match:
        return None
    base = match['base'].rstrip()
    return base if base and '简称' not in base else None


def versionless_project_key(title: str) -> str | None:
    """Compare a Word stem to a task name with an explicit trailing version."""
    match = _VERSION_SUFFIX.fullmatch(normalized_project_name(title))
    return (project_name_key(match['base']) or None) if match else None


def numbered_project_key(title: str) -> tuple[str, str] | None:
    """Extract a list number and name for comparison without changing either title."""
    match = _LIST_NUMBER.fullmatch(normalized_project_name(title))
    return (match['number'], project_name_key(match['title'])) if match else None


def numberless_project_key(title: str) -> str | None:
    numbered = numbered_project_key(title)
    return numbered[1] if numbered else None


def possible_glued_number_key(title: str) -> str | None:
    """Suggest a manual choice, not a confirmed alias, when batch evidence is missing."""
    match = _GLUED_LIST_NUMBER.fullmatch(normalized_project_name(title))
    if match and not _MEANINGFUL_NUMBER_START.match(match['title']):
        return project_name_key(match['title'])
    return None


def original_batch_copy_names(rows):
    """Return aliases only for source identities with evidence of list numbering."""
    groups, aliases, packet_groups = {}, {}, set()
    for row in rows:
        full = row['title'].strip()
        current = row['available'] and project_name_key(row['name']) == project_name_key(full)
        normalized_prefix = full.translate(_NUMBER_WIDTHS)
        match = _LIST_NUMBER.fullmatch(normalized_prefix)
        if match and current:
            aliases[row['id']] = full[match.start('title'):]
        # A sync packet includes completed tasks that never become local cards.
        # NULL means pre-upgrade/unknown. Empty means observed without proof.
        if 'source_copy_alias' in row.keys() and row['source_copy_alias'] is not None:
            packet_groups.add((row['account'], row['batch']))
            if current and row['source_copy_alias']:
                aliases[row['id']] = row['source_copy_alias']
            continue
        if row['account'] and row['batch']:
            # A glued prefix can also be part of a name. Require a complete
            # locally-known consecutive series in the same source batch. A
            # punctuated ordinal is evidence too, not a gap in the series.
            if match is None:
                match = _GLUED_LIST_NUMBER.fullmatch(normalized_prefix)
                if match and _MEANINGFUL_NUMBER_START.match(match['title']):
                    match = None
            groups.setdefault((row['account'], row['batch']), []).append(
                (row['id'], current, int(match['number']) if match else 0,
                 full[match.start('title'):] if match else ''))
    for key, entries in groups.items():
        if key in packet_groups:
            continue  # Never infer from just the legacy subset of a migrated group.
        if len(entries) < 3 or sorted(entry[2] for entry in entries) != list(range(1, len(entries) + 1)):
            continue
        aliases.update((project_id, title) for project_id, current, _, title in entries if current)
    return aliases


def _list_number_match(local, other):
    local_numbered = numbered_project_key(local)
    other_numbered = numbered_project_key(other)
    if local_numbered and other_numbered:
        return OriginalSiteNameMatch.FORMATTED_NUMBER if local_numbered == other_numbered else OriginalSiteNameMatch.NONE
    if (local_numbered and local_numbered[1] == other) or (other_numbered and other_numbered[1] == local):
        return OriginalSiteNameMatch.OMITTED_NUMBER
    return OriginalSiteNameMatch.NONE


def original_site_name_match(local_name: str, title: str) -> OriginalSiteNameMatch:
    """Rank full names, omitted list numbers, and omitted source versions."""
    local = project_name_key(local_name)
    full = project_name_key(title)
    if local == full:
        return OriginalSiteNameMatch.FULL
    if number_match := _list_number_match(local, full):
        return number_match
    base = versionless_project_key(full)
    if not base or versionless_project_key(base) is not None or versionless_project_key(local) is not None:
        return OriginalSiteNameMatch.NONE
    if local == base or _list_number_match(local, base):
        return OriginalSiteNameMatch.OMITTED_VERSION
    return OriginalSiteNameMatch.NONE


def explicit_project_version_conflicts(material_title: str, source_title: str) -> bool:
    """Require a shared project name and two demonstrably different versions."""
    def split_version(title):
        name = project_name_key(title)
        if version := _VERSION_SUFFIX.fullmatch(name):
            return version, ''
        # An existing "(2)" after the version belongs to the project, not the copy counter.
        numbered = re.fullmatch(r'(?P<name>.+?)\s*(?P<number>\([0-9]+\))', name)
        if numbered:
            return _VERSION_SUFFIX.fullmatch(numbered['name']), numbered['number']
        return None, ''

    material, material_number = split_version(material_title)
    source, source_number = split_version(source_title)
    if not (material and source and material_number == source_number):
        return False
    if original_site_name_match(material['base'], source['base']) < OriginalSiteNameMatch.OMITTED_NUMBER:
        return False

    def version(match):
        return tuple(part.lstrip('0') for part in re.findall(r'[0-9]+', match.string[match.end('base'):]))

    return version(material) != version(source)
