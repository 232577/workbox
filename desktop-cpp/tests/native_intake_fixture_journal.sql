-- Explicit anonymous-only scope and intent fixture. No application migration.
CREATE TABLE wb_cpp_intake_fixture_scope(
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    kind TEXT NOT NULL CHECK(kind='anonymous-copy-redrop-v2'),
    root TEXT NOT NULL,
    account TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>0),
    serial INTEGER NOT NULL CHECK(serial>0),
    complete INTEGER NOT NULL CHECK(complete IN(0,1))
);
CREATE TABLE wb_cpp_ordinary_intake_ops(
    op_id TEXT PRIMARY KEY CHECK(length(op_id)=32),
    project_id INTEGER NOT NULL REFERENCES projects(id),
    request_key TEXT NOT NULL,
    account TEXT NOT NULL, generation INTEGER NOT NULL, serial INTEGER NOT NULL,
    task TEXT NOT NULL, title TEXT NOT NULL, revision TEXT NOT NULL,
    remote_round INTEGER NOT NULL, local_round INTEGER NOT NULL,
    source_path TEXT NOT NULL, workspace TEXT NOT NULL, final_path TEXT NOT NULL COLLATE NOCASE,
    stage_path TEXT NOT NULL COLLATE NOCASE, bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'copied' CHECK(kind IN('copied','duplicate')),
    anchor_op_id TEXT NOT NULL DEFAULT '',
    phase TEXT NOT NULL CHECK(phase IN('reserved','prepared','committed')),
    evidence TEXT, mtime_ns INTEGER,
    file_id INTEGER REFERENCES work_files(id),
    event_id INTEGER UNIQUE REFERENCES file_intake_events(id),
    CHECK((kind='copied' AND anchor_op_id='') OR (kind='duplicate' AND length(anchor_op_id)=32)),
    CHECK((phase='reserved' AND evidence IS NULL AND mtime_ns IS NULL AND file_id IS NULL AND event_id IS NULL) OR
          (phase='prepared' AND evidence IS NOT NULL AND mtime_ns IS NOT NULL AND file_id IS NULL AND event_id IS NULL) OR
          (phase='committed' AND evidence IS NOT NULL AND mtime_ns IS NOT NULL AND file_id IS NOT NULL AND event_id IS NOT NULL))
);
CREATE UNIQUE INDEX wb_cpp_ordinary_one_unresolved_project ON wb_cpp_ordinary_intake_ops(project_id) WHERE phase!='committed';
CREATE UNIQUE INDEX wb_cpp_ordinary_one_copy_anchor ON wb_cpp_ordinary_intake_ops(file_id) WHERE kind='copied' AND phase='committed';
-- Protect against accidental edits; these are not an authentication/anti-tamper mechanism.
CREATE TRIGGER wb_cpp_ordinary_insert_reserved BEFORE INSERT ON wb_cpp_ordinary_intake_ops
WHEN NEW.phase!='reserved'
 OR EXISTS(SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE op_id=NEW.op_id)
 OR EXISTS(SELECT 1 FROM wb_cpp_ordinary_intake_ops WHERE project_id=NEW.project_id AND phase!='committed')
 OR (NEW.kind='duplicate' AND NOT EXISTS(SELECT 1 FROM wb_cpp_ordinary_intake_ops a
       WHERE a.op_id=NEW.anchor_op_id AND a.kind='copied' AND a.phase='committed'
         AND a.project_id=NEW.project_id AND a.final_path=NEW.final_path COLLATE BINARY
         AND a.bytes=NEW.bytes AND a.sha256=NEW.sha256 COLLATE BINARY))
BEGIN SELECT RAISE(ABORT,'fixture intent must start reserved without replacing any recorded operation'); END;
CREATE TRIGGER wb_cpp_ordinary_advance_only BEFORE UPDATE ON wb_cpp_ordinary_intake_ops
WHEN (NEW.op_id COLLATE BINARY IS NOT OLD.op_id COLLATE BINARY OR
      NEW.project_id COLLATE BINARY IS NOT OLD.project_id COLLATE BINARY OR
      NEW.request_key COLLATE BINARY IS NOT OLD.request_key COLLATE BINARY OR
      NEW.account COLLATE BINARY IS NOT OLD.account COLLATE BINARY OR
      NEW.generation COLLATE BINARY IS NOT OLD.generation COLLATE BINARY OR
      NEW.serial COLLATE BINARY IS NOT OLD.serial COLLATE BINARY OR
      NEW.task COLLATE BINARY IS NOT OLD.task COLLATE BINARY OR
      NEW.title COLLATE BINARY IS NOT OLD.title COLLATE BINARY OR
      NEW.revision COLLATE BINARY IS NOT OLD.revision COLLATE BINARY OR
      NEW.remote_round COLLATE BINARY IS NOT OLD.remote_round COLLATE BINARY OR
      NEW.local_round COLLATE BINARY IS NOT OLD.local_round COLLATE BINARY OR
      NEW.source_path COLLATE BINARY IS NOT OLD.source_path COLLATE BINARY OR
      NEW.workspace COLLATE BINARY IS NOT OLD.workspace COLLATE BINARY OR
      NEW.final_path COLLATE BINARY IS NOT OLD.final_path COLLATE BINARY OR
      NEW.stage_path COLLATE BINARY IS NOT OLD.stage_path COLLATE BINARY OR
      NEW.bytes COLLATE BINARY IS NOT OLD.bytes COLLATE BINARY OR
      NEW.sha256 COLLATE BINARY IS NOT OLD.sha256 COLLATE BINARY OR
      NEW.kind COLLATE BINARY IS NOT OLD.kind COLLATE BINARY OR
      NEW.anchor_op_id COLLATE BINARY IS NOT OLD.anchor_op_id COLLATE BINARY)
 OR NOT ((OLD.phase='reserved' AND NEW.phase='prepared') OR
         (OLD.phase='prepared' AND NEW.phase='committed'
          AND NEW.evidence COLLATE BINARY IS OLD.evidence COLLATE BINARY AND NEW.mtime_ns IS OLD.mtime_ns))
 OR (NEW.event_id IS NOT NULL AND EXISTS(
        SELECT 1 FROM wb_cpp_ordinary_intake_ops prior
         WHERE prior.event_id=NEW.event_id AND prior.op_id!=NEW.op_id))
 OR (NEW.kind='copied' AND NEW.phase='committed' AND NEW.file_id IS NOT NULL AND EXISTS(
        SELECT 1 FROM wb_cpp_ordinary_intake_ops prior
         WHERE prior.kind='copied' AND prior.phase='committed' AND prior.file_id=NEW.file_id AND prior.op_id!=NEW.op_id))
 OR (NEW.kind='duplicate' AND NEW.phase='committed' AND NOT EXISTS(
        SELECT 1 FROM wb_cpp_ordinary_intake_ops a WHERE a.op_id=NEW.anchor_op_id
          AND a.kind='copied' AND a.phase='committed' AND a.file_id=NEW.file_id))
BEGIN SELECT RAISE(ABORT,'fixture intent facts immutable or invalid phase transition'); END;
CREATE TRIGGER wb_cpp_ordinary_no_delete BEFORE DELETE ON wb_cpp_ordinary_intake_ops
BEGIN SELECT RAISE(ABORT,'retain fixture intake journal'); END;
