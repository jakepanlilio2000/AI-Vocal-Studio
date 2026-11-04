ALTER TABLE job_attempts ADD COLUMN runtime_identity_json TEXT
 CHECK(runtime_identity_json IS NULL OR json_valid(runtime_identity_json));
UPDATE job_attempts SET runtime_identity_json=(
 SELECT json_object('schema_version',1,'current',json_object(
   'runtime_profile',json_extract(r.result_json,'$.runtime_profile'),
   'evidence_identity',json_extract(r.result_json,'$.execution_identity'),
   'settings',json_extract(r.result_json,'$.processing_settings')),
   'loads',json_array(json_object(
     'profile_id',json_extract(r.result_json,'$.runtime_profile.profile_id'),
     'backend',r.actual_backend,'python_version',json_extract(r.result_json,'$.runtime_profile.python_version'),
     'interpreter',json_extract(r.result_json,'$.runtime_profile.interpreter'),
     'lock_sha256',json_extract(r.result_json,'$.runtime_profile.lock_sha256'),'recorded_utc',r.completed_utc)))
 FROM results r WHERE r.attempt_id=job_attempts.attempt_id
 AND json_extract(r.result_json,'$.identity_metadata_version')=1
 AND json_type(r.result_json,'$.runtime_profile')='object')
WHERE EXISTS(SELECT 1 FROM results r WHERE r.attempt_id=job_attempts.attempt_id
 AND json_extract(r.result_json,'$.identity_metadata_version')=1
 AND json_type(r.result_json,'$.runtime_profile')='object');
