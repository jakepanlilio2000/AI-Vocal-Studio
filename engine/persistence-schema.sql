CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE jobs(
 job_id TEXT PRIMARY KEY CHECK(length(job_id)=32), spec_json TEXT NOT NULL CHECK(json_valid(spec_json)),
 spec_sha256 TEXT NOT NULL CHECK(length(spec_sha256)=64), display_name TEXT NOT NULL,
 source_path TEXT NOT NULL, source_size INTEGER NOT NULL CHECK(source_size>=0), source_sha256 TEXT NOT NULL,
 model_id TEXT NOT NULL, revision_id TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
 requested_backend TEXT NOT NULL CHECK(requested_backend IN ('cpu','auto','directml','cuda')),
 export_format TEXT NOT NULL CHECK(export_format IN ('wav','flac','mp3')), output_root TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('pending','preparing','processing','completed','failed','canceled','interrupted')),
 current_attempt TEXT, created_utc TEXT NOT NULL, updated_utc TEXT NOT NULL, retired_utc TEXT);
CREATE TRIGGER jobs_immutable BEFORE UPDATE OF job_id,spec_json,spec_sha256,source_path,source_size,source_sha256,model_id,revision_id,manifest_sha256,requested_backend,export_format,output_root,created_utc ON jobs
 BEGIN SELECT RAISE(ABORT,'Immutable job identity'); END;
CREATE TABLE job_attempts(
 attempt_id TEXT PRIMARY KEY CHECK(length(attempt_id)=32), job_id TEXT NOT NULL REFERENCES jobs(job_id),
 ordinal INTEGER NOT NULL CHECK(ordinal>0), state TEXT NOT NULL CHECK(state IN ('pending','preparing','processing','completed','failed','canceled','interrupted')),
 owner_json TEXT NOT NULL CHECK(json_valid(owner_json)), model_directory TEXT NOT NULL,
 actual_backend TEXT CHECK(actual_backend IS NULL OR actual_backend IN ('cpu','directml','cuda')),
 stage TEXT NOT NULL, ownership_attempt_id TEXT, recovery_root TEXT, publication_path TEXT,
 started_utc TEXT NOT NULL, updated_utc TEXT NOT NULL, ended_utc TEXT, elapsed_seconds REAL,
 last_sequence INTEGER NOT NULL DEFAULT 0, last_meaningful_utc TEXT NOT NULL,
 error_code TEXT, error_message TEXT, UNIQUE(job_id,ordinal));
CREATE UNIQUE INDEX one_active_attempt ON job_attempts(job_id) WHERE state IN ('pending','preparing','processing');
CREATE INDEX attempts_job_time ON job_attempts(job_id,ordinal DESC);
CREATE TABLE job_events(
 attempt_id TEXT NOT NULL REFERENCES job_attempts(attempt_id), sequence INTEGER NOT NULL,
 job_id TEXT NOT NULL REFERENCES jobs(job_id), stage TEXT NOT NULL, timestamp_utc TEXT NOT NULL,
 measured_units REAL, total_units REAL, unit_name TEXT, actual_backend TEXT, terminal_state TEXT,
 PRIMARY KEY(attempt_id,sequence));
CREATE TABLE results(
 result_id TEXT PRIMARY KEY, job_id TEXT NOT NULL UNIQUE REFERENCES jobs(job_id),
 attempt_id TEXT NOT NULL UNIQUE REFERENCES job_attempts(attempt_id), output_directory TEXT NOT NULL UNIQUE,
 receipt_sha256 TEXT NOT NULL, result_json TEXT NOT NULL CHECK(json_valid(result_json)),
 stem_count INTEGER NOT NULL CHECK(stem_count BETWEEN 1 AND 16), actual_backend TEXT NOT NULL,
 completed_utc TEXT NOT NULL, validation_status TEXT NOT NULL DEFAULT 'verified', validation_message TEXT,
 last_validated_utc TEXT);
CREATE TABLE result_stems(
 result_id TEXT NOT NULL REFERENCES results(result_id), stem_id TEXT NOT NULL, filename TEXT NOT NULL,
 sha256 TEXT NOT NULL CHECK(length(sha256)=64), frames INTEGER NOT NULL CHECK(frames>0),
 sample_rate INTEGER NOT NULL CHECK(sample_rate>0), channels INTEGER NOT NULL CHECK(channels>0),
 PRIMARY KEY(result_id,stem_id), UNIQUE(result_id,filename));
CREATE TABLE model_references(
 reference_id TEXT PRIMARY KEY, owner_type TEXT NOT NULL CHECK(owner_type IN ('job','result','preset','project','ensemble')),
 owner_id TEXT NOT NULL, model_id TEXT NOT NULL, revision_id TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
 job_id TEXT REFERENCES jobs(job_id), result_id TEXT REFERENCES results(result_id),
 protected INTEGER NOT NULL CHECK(protected IN (0,1)), created_utc TEXT NOT NULL, released_utc TEXT, release_reason TEXT,
 UNIQUE(owner_type,owner_id,model_id,revision_id),
 CHECK((owner_type='job' AND job_id IS NOT NULL) OR (owner_type='result' AND result_id IS NOT NULL) OR owner_type IN ('preset','project','ensemble')));
CREATE INDEX protected_revision_refs ON model_references(model_id,revision_id,protected);
CREATE TABLE recovery_records(
 attempt_id TEXT PRIMARY KEY REFERENCES job_attempts(attempt_id), action TEXT NOT NULL, status TEXT NOT NULL,
 detail TEXT NOT NULL, updated_utc TEXT NOT NULL);
CREATE INDEX jobs_history ON jobs(retired_utc,created_utc DESC,job_id DESC);
CREATE INDEX jobs_state ON jobs(state,retired_utc,created_utc DESC);
CREATE INDEX results_backend ON results(actual_backend,completed_utc DESC);
