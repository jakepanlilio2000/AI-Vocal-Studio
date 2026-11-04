CREATE TABLE batch_configurations(
 configuration_id TEXT PRIMARY KEY CHECK(length(configuration_id)=64),
 value_json TEXT NOT NULL CHECK(json_valid(value_json) AND length(value_json)<=65536));
CREATE TRIGGER batch_configuration_immutable BEFORE UPDATE ON batch_configurations
 BEGIN SELECT RAISE(ABORT,'Immutable batch configuration'); END;
CREATE TABLE batch_items(
 job_id TEXT PRIMARY KEY REFERENCES jobs(job_id), batch_id TEXT NOT NULL CHECK(length(batch_id)=32),
 position INTEGER NOT NULL CHECK(position>=0), configuration_id TEXT NOT NULL REFERENCES batch_configurations(configuration_id),
 added_utc TEXT NOT NULL, removed_utc TEXT, blocked_code TEXT, blocked_message TEXT,
 cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
 claim_token TEXT UNIQUE, claim_owner_json TEXT CHECK(claim_owner_json IS NULL OR json_valid(claim_owner_json)), claimed_utc TEXT,
 CHECK((claim_token IS NULL AND claim_owner_json IS NULL AND claimed_utc IS NULL)
 OR (length(claim_token)=32 AND claim_owner_json IS NOT NULL AND claimed_utc IS NOT NULL)));
CREATE INDEX batch_order ON batch_items(removed_utc,position,job_id);
CREATE UNIQUE INDEX one_batch_claim ON batch_items((1)) WHERE claim_token IS NOT NULL;
CREATE TABLE batch_spec_versions(
 job_id TEXT NOT NULL REFERENCES jobs(job_id), version INTEGER NOT NULL CHECK(version>0),
 spec_json TEXT NOT NULL CHECK(json_valid(spec_json)), spec_sha256 TEXT NOT NULL CHECK(length(spec_sha256)=64),
 configuration_id TEXT NOT NULL REFERENCES batch_configurations(configuration_id), created_utc TEXT NOT NULL,
 PRIMARY KEY(job_id,version));
CREATE TRIGGER batch_version_immutable BEFORE UPDATE ON batch_spec_versions
 BEGIN SELECT RAISE(ABORT,'Immutable batch specification version'); END;
CREATE TRIGGER batch_version_no_delete BEFORE DELETE ON batch_spec_versions
 BEGIN SELECT RAISE(ABORT,'Retained batch specification version'); END;
CREATE TABLE batch_control(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), intent TEXT NOT NULL CHECK(intent IN ('stopped','running','paused')),
 owner_json TEXT CHECK(owner_json IS NULL OR json_valid(owner_json)), updated_utc TEXT NOT NULL);
INSERT INTO batch_control VALUES(1,'stopped',NULL,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
DROP TRIGGER jobs_immutable;
CREATE TRIGGER jobs_immutable BEFORE UPDATE OF job_id,spec_json,spec_sha256,source_path,source_size,source_sha256,model_id,revision_id,manifest_sha256,requested_backend,export_format,output_root,created_utc ON jobs
 WHEN NOT (OLD.job_id=NEW.job_id AND OLD.created_utc=NEW.created_utc
 AND OLD.source_path=NEW.source_path AND OLD.source_size=NEW.source_size AND OLD.source_sha256=NEW.source_sha256
 AND OLD.spec_sha256<>NEW.spec_sha256
 AND json_extract(NEW.spec_json,'$.source.path')=OLD.source_path AND json_extract(NEW.spec_json,'$.source.size')=OLD.source_size
 AND json_extract(NEW.spec_json,'$.source.sha256')=OLD.source_sha256
 AND json_extract(NEW.spec_json,'$.source.file_identity')=json_extract(OLD.spec_json,'$.source.file_identity')
 AND NEW.model_id=json_extract(NEW.spec_json,'$.model.model_id') AND NEW.revision_id=json_extract(NEW.spec_json,'$.model.revision_id')
 AND NEW.manifest_sha256=json_extract(NEW.spec_json,'$.model.manifest_sha256')
 AND NEW.requested_backend=json_extract(NEW.spec_json,'$.requested_backend') AND NEW.export_format=json_extract(NEW.spec_json,'$.options.output_format')
 AND NEW.output_root=json_extract(NEW.spec_json,'$.output_root')
 AND NOT EXISTS(SELECT 1 FROM job_attempts a WHERE a.job_id=OLD.job_id)
 AND OLD.state='pending' AND NEW.state='pending' AND OLD.current_attempt IS NULL AND NEW.current_attempt IS NULL
 AND EXISTS(SELECT 1 FROM batch_items b WHERE b.job_id=OLD.job_id AND b.claim_token IS NULL AND b.removed_utc IS NULL)
 AND EXISTS(SELECT 1 FROM batch_spec_versions v WHERE v.job_id=OLD.job_id AND v.spec_sha256=OLD.spec_sha256 AND v.spec_json=OLD.spec_json)
 AND EXISTS(SELECT 1 FROM batch_spec_versions v WHERE v.job_id=NEW.job_id AND v.spec_sha256=NEW.spec_sha256 AND v.spec_json=NEW.spec_json
 AND v.version=(SELECT max(version) FROM batch_spec_versions WHERE job_id=NEW.job_id)))
 BEGIN SELECT RAISE(ABORT,'Immutable job identity; explicit versioned unstarted batch edits only'); END;

CREATE VIEW batch_queue_view AS
SELECT j.job_id,b.batch_id,b.position,j.display_name,j.source_path,j.model_id,j.revision_id,j.requested_backend,j.export_format,
                CASE WHEN b.claimed_utc IS NOT NULL AND j.state='pending' THEN 'preparing' WHEN b.blocked_code IS NOT NULL AND j.state='pending' THEN 'blocked' ELSE j.state END AS state,
                b.blocked_code,b.blocked_message,a.attempt_id,a.actual_backend,a.stage,CASE WHEN a.state IN ('preparing','processing') THEN max(0,(julianday('now')-julianday(a.started_utc))*86400) ELSE a.elapsed_seconds END AS elapsed_seconds,coalesce(a.last_meaningful_utc,b.claimed_utc,j.created_utc) AS last_meaningful_utc,
                a.error_code,a.error_message,r.output_directory,b.claimed_utc,j.current_attempt,
                e.measured_units,e.total_units,e.unit_name,j.created_utc,
                coalesce(b.blocked_message,a.error_message,'') AS diagnosis
                FROM batch_items b JOIN jobs j USING(job_id) LEFT JOIN job_attempts a ON a.attempt_id=j.current_attempt
                LEFT JOIN results r ON r.job_id=j.job_id LEFT JOIN job_events e ON e.attempt_id=a.attempt_id AND e.sequence=a.last_sequence
 WHERE b.removed_utc IS NULL AND j.retired_utc IS NULL;
