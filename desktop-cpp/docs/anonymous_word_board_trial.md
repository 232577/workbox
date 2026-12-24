# Anonymous same-window Word intake trial (IN09)

This test-only seam extends IN08 to the *existing* C++ PrototypeWindow. It
does not modify the release or normal main entry, add another imitation
kanban, or claim a live authenticated website integration. The external harness
supplies independently trusted complete anonymous account/task/title/revision/
round/generation/serial values and writes the fixture authority marker when
those facts change. No production DB, website credentials, or NAS are used.

Three existing viewport event filters forward one local Word CopyAction to the
same previously tested ordinary intake controller and durable journal. The
drop position never selects a project; complete candidate evidence and explicit
ID selection still apply. A nonmodal picker/progress window, reachable from a
fixed existing navigation-header action, never inserts a progress bar into the
board. The target path, receipt, idempotency, source identity and byte-proof
rules are unchanged from IN08. The actual worker-owned ProjectStore snapshot
is moved into the real board only after readback and held target verification;
the controller acknowledges its op only after the actual same-window adoption
succeeds. No GUI thread large copy, hash or SQLite-source snapshot duplication
during intake/adoption (initial small prototype window construction still uses
existing synchronous private snapshot; production large-board/scale not tested).

The narrow protected PrototypeWindow hook is necessary because
refreshSiteBoardScopeTrialWindow only re-renders its existing memory copy, and
refreshImportTrialWindow is an unrelated hard-coded, unscoped fixture path.
The new hook leaves other windows unchanged. It suspends and empties the actual
models on scope changes, including on search/filter changes during suspension.
Before adoption, the worker independently verifies every in-scope project
against the same snapshot's binding and exact ID, with an all-card check to
exclude local/unbound/archived data and same-name foreign rows. This intentionally
strict first slice is fixture-only. Scope generation+serial high-water prevents
same-session stale or altered packets from restoring visibility after revocation;
the host must explicitly notify the adapter when its authority changes.
Monotonic serial is a requirement on the real future provider, not proven by
the fixture. The anonymous marker and complete packet are not production login
or assignment guarantees. Missing proof, malformed/stale packet, changed
scope/target or failed board adoption does not acknowledge receipt.

This patch is sealed against the exact clean Git object, not the pre-existing
dirty prototype_window.cpp worktree. The protected hook and clean/new-file
parts are separately reviewable. Do not apply protected source until old changes
are attributed and an authorized integrator reconciles them; no replacement of
the six old dirty paths or any ambient untracked files.

## Evidence intended by the native test

Run target anonymous_word_board_test and CTest cpp_anonymous_same_board_word_drop
on a qualified Windows/Qt host. Its Python driver builds disposable exact schema
and actual minimal DOCX files, isolates QSettings, and verifies after native exit:

- real Qt drag-enter/move/drop event delivery to the original lane *viewport*;
  synthetic Qt events, not an Explorer/OS drag gesture;
- same window and existing model object addresses, no extra cards or bar-driven
  vertical board jump; actual selected project's original right-pane material
  model refreshes after durable copy; GUI timer progresses during held real copy;
- real copy and repeated same bytes produce one work file, separate real copied/
  duplicate receipt; another same-named project only after explicit selection;
  cancel and unsupported inputs produce no new operation;
- committed-but-unpresented receipt leaves the old board unadvanced; same
  original request performs read-only old receipt lookup and then actually
  moves the original card, without a new journal/duplicate event;
- account switch during real held copy, old UI hidden immediately, new account
  only; old pending result not transformed into success; logout, stale generation,
  swapped IDs, local/unbound row and search with suspended scope fail closed;
- exact SQLite rows, unchanged source hashes/times, preserved target bytes/times,
  no extra projects (apart from one deliberate local-visibility fault insertion),
  no delivery/outbox or original-site delivery records.

No installation, user data, site closeout, production session lock integration,
cross-process recovery, folder/ZIP routing, replacement/history or automatic
ambiguous name selection. Actual user-facing authentication/write blocking,
authoritative complete listing and atomic approval fence at commit remain
future integration gates. Whole private snapshot + full binding verification
is intentionally the small fixture route, not a large production board scaling
claim. ADS checks are point-in-time evidence, not a permanent named-stream lock.

## Independent review revision R3

Three additional regression gates use the actual existing board and its genuine
worker/snapshot lifecycle:

- A normal same-scope reader has already copied the *old* SQLite source;
  test holds that private copy, commits/ACKs a real Word intake on another
  worker, then releases the stale reader. Receipt installation increments
  presentation epoch, stops the reader, clears queued ordinary refresh;
  original same-window ready card, material item and receipt IDs remain and
  no new event occurs. Mere unchanged authority is insufficient to accept
  an older presentation snapshot.
- Scope change is also injected synchronously in a normal existing *search*
  model reset, not only during an adapter's own render. The protected hook
  distinguishes actually-cleared, busy-rendering and invalid. Busy hides and
  disables the prior board and closes old dialogs immediately, coalesces the
  latest exact deferred scope and retries after render. New read worker is
  held with previous cards/material inaccessible (even through search), then
  only its proved scope and the unresolved-ID mask may appear. No nested reset.
- Force actual SQLite SELECT preparation failure through an authorizer on
  the fixture's moved private memory snapshot; production DB is untouched.
  The original listing query really fails rather than bypassing reload. The
  fixture-only exception path suspends/clears without showError/modal; a
  modal watchdog fails the native test if one opens. Later ordinary search
  stays empty until a genuine pending receipt readback. The production
  library/main has neither authorizer fault nor fixture-only catch path.

Only the clean-object patch is generated. The shared HEAD has a separately
committed ZIP candidate; CMake context is deliberately left for the single
integrator to reconcile. Existing protected worktree changes are untouched.
