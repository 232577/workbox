# FL05: anonymous local material check trial (read-only)

This is one deliberately bounded FL05 interaction, not the complete Python
checklist workflow or production authorization. The standard Qt Widgets
project window exposes "材料检查…" for the selected stable project ID, with
a current-project rule table and a file-evidence table. An explicit check
runs on a cancellable worker; cancellation, selection/scope change and
closing clear stale results.

**Source of behavior.** Python baseline
`c4609427f0ec9668d44ffa27f3e22c2ea609f786`:
`material_matching.py` (6701888e1294c6c484b87f93d2e4f703436ed10c),
`material_check_store.py` (49212917500e4406885ba64d0c427aa4816ef29d),
`project_documents.py` (6eee61b268ca8656946ad95243735235e4f826a9);
the original material-check UI, checklist-reader and checklist-review
tests establish matching, per-project storage and explicit-rule semantics.
The trial reads the existing `desktop_settings.material_check_v1:<id>`
JSON through the existing ProjectStore snapshot and uses actual registered
workspace/file metadata. No rule is inferred or defaulted when none
exists. Rule counts require a uniquely matching extension family and all
normalized filename keywords; supported software-name placeholders use
the selected project's registered title. Ambiguous filenames never count
toward multiple rules. Current registered/missing and unregistered
present files are separately displayed; superseded/history and
registered archives are excluded. It does not inspect file contents,
validate document format or confirm actual PDF quality.

**Authorization and boundary.** Build option
`WORKBOX_CPP_MATERIAL_CHECK_TRIAL` is OFF by default and separate from
the optional performance/XLSX/ZIP/WebEngine trials. The opening path is
limited to an explicit complete anonymous marker in
`cpp-material-check-fixture-*/fixture.sqlite`, and its exact registered
`work/WB-<id>` private work directory. It is unavailable for real
accounts/site bindings, inactive/history/deleted/merged or otherwise
unverified cases. No production identity contract is asserted. It
enumerates at most 500 immediate entries; a non-excluded subdirectory
requires further review, never recursive traversal. It refuses overlapping
registered roots, unsafe paths, links/reparse points, hard links,
uncertain metadata and concurrent observed changes. Private POSIX root
checks and Windows fixed-local-NTFS/no-reparse handling are distinct.
No business file or database write, content hash/read, external upload,
original site request, checklist import or rule saving is performed.
"收齐" means only the explicit name-based rules are satisfied for this
bounded snapshot; it does not certify material contents. Unavailable,
ambiguous or incomplete evidence is not a complete result.

**Verification.** The actual ordinary-window regression
`cpp_local_material_check_trial` uses anonymous Python-layout SQLite
and real temporary files; it rejects a no-op application and an optimized
Python test driver. The trial had a genuine Qt Linux 6.8.3 RED on the
missing entry, then GREEN for the same ordinary interaction with
same-name/different-ID rows, empty/malformed/ambiguous/complete rules,
missing and unregistered files, history/archive exclusion, hard/symbolic
link rejection, unscanned child directory, cancellation, and account
restriction. The database and all fixture file bytes remain unchanged.
The preceding cross-lane selection, two-process delivery history, and
original 876-row window regressions also ran against the enabled
combined source on Linux Qt. The test uses isolated QSettings; no
installed application profile. Windows/MSVC/CMake/NTFS-specific
behavior still requires the actual hosted native build and test.
