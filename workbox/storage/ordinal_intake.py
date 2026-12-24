"""Use normal filename rules to detect ambiguity, never to assign a project ID."""
from pathlib import Path
import re
import unicodedata

from workbox.projects.project_names import (
    project_name_key, explicit_short_label_base, versionless_project_key,
    explicit_project_version_conflicts,
)
from workbox.storage.bundle_analyzer import bundle_hint
from workbox.storage.file_matcher import (
    match_work_file_projects, _CODE_SUFFIX, _DOCUMENT_SUFFIX, _DOWNLOAD_COPY,
    _RELEASE_SUFFIX, _EDITION_SUFFIX,
)
from workbox.storage.zip_manager import CODE, match_zip_project_names


def needs_numeric_check(filename):
    path = Path(filename)
    return bool(re.match(r"^[0-9]{1,3}[\u3400-\u9fff]", project_name_key(path.stem))) and not (
        path.suffix.casefold() == ".zip" and (CODE.search(path.stem) or bundle_hint(path.name)))


def material_matches(filename, title):
    if not title:
        return False
    # Evaluate a single title, not all projects together: exact-before-alias ordering
    # would silently drop the weaker *distinct* ID in the presence of a namesake.
    rows = [{"id": 0, "name": title}]
    path = Path(filename)
    def matches(name):
        if path.suffix.casefold() == ".zip":
            return bool(match_zip_project_names(name, rows)[0])
        return bool(match_work_file_projects(name, rows)["candidates"])
    if matches(path.name):
        return True
    # A bare terminal (n) may be a delivery copy OR part of a genuine title.
    # It only adds a reason to stop; normal routing still sees the original name.
    copy = re.fullmatch(r"(.+?)\s*\([1-9][0-9]*\)", unicodedata.normalize("NFKC", path.stem))
    return bool(copy and matches(copy[1] + path.suffix))


# No source edits, persisted aliases, project merges or filename rewriting.
# This is a bounded ambiguity detector for the reported number-dot-number+CJK form.
_DECIMAL = re.compile(r"([1-9][0-9]{0,2})\.([0-9]{1,3}[\u3400-\u9fff].*)\Z")


def possible_decimal_tail(title):
    match = _DECIMAL.fullmatch(project_name_key(title))
    return match[2] if match else None


def _title_forms(title):
    """At most one explicit short label and one version, solely for review.
    Never turn the abbreviation value or an ordinary bracket into a title.
    """
    if not title:
        return ()
    full = project_name_key(title)
    forms = [full]
    short = explicit_short_label_base(full)
    versionless = versionless_project_key(full)
    if short:
        forms += [short, versionless_project_key(short)]
    if versionless:
        unlabelled = explicit_short_label_base(versionless)
        forms += [versionless, unlabelled]
        # If a version follows an explicitly labelled abbreviation, also keep
        # that exact version beside the unlabelled base. No version invention.
        if unlabelled and full.startswith(versionless):
            forms.append(unlabelled + full[len(versionless):])
    return tuple(dict.fromkeys(form for form in forms if form))


def review_material_matches(filename, title):
    return any(material_matches(filename, form) for form in _title_forms(title))


def decimal_review_matches(filename, title):
    return review_material_matches(filename, possible_decimal_tail(title))


def _material_forms(filename):
    """Retain intermediate recognized material stems, including actual versions.

    The existing matcher allows an arbitrary underscore annotation after a
    complete project name. Consider its prefixes for version veto only; do
    not add any automatic alias or independently recognize new projects.
    """
    todo = [project_name_key(Path(filename).stem)]
    seen = set()
    while todo:
        stem = todo.pop()
        if not stem or stem in seen:
            continue
        seen.add(stem)
        prefix, sep, annotation = stem.rpartition('_')
        if sep and prefix and annotation.strip():
            todo.append(prefix)
        counter = re.fullmatch(r"(.+?)\s*\([1-9][0-9]*\)", stem)
        if counter:
            todo.append(counter[1].rstrip())
        note = re.fullmatch(r'(.+?)_(?:备注|修订稿|修改稿)',stem)
        if note:
            todo.append(note[1])
        for rule in (_CODE_SUFFIX, _DOCUMENT_SUFFIX, _DOWNLOAD_COPY, _RELEASE_SUFFIX, _EDITION_SUFFIX):
            if match := rule.fullmatch(stem):
                todo.append(project_name_key(match['name']))
    return tuple(seen)


def review_version_conflict(filename, source_title):
    """An explicit different version is not permission to receive the weak candidate."""
    titles = (*_title_forms(source_title), *_title_forms(possible_decimal_tail(source_title)))
    return any(explicit_project_version_conflicts(stem, title)
               for stem in _material_forms(filename) for title in titles)


REVIEW_HINT = ('数字标题可能有两种读法，本次未收录。请核对原站任务编号；'
               '如目标是带点的标题，可复制原件，以原站完整标题命名副本再拖入。')
