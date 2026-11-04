"""Asynchronous job operations over protocol v2; no AI libraries on the controller."""
from copy import deepcopy
import logging
from pathlib import Path
import shutil
from threading import Event, RLock, Thread
import time
import traceback
import uuid

from .inference_supervisor import InferenceSupervisor, runtime_python
from .model_registry import (InferenceError, MODEL_ID, describe_model, local_path,
                             manifest, runtime_health, sha256)
from .wire import VERSION
from .catalog import revision_digest
from .stem_contract import contract_for, validate_result

OPERATIONS = ("health_check", "list_models", "list_devices", "load_model", "unload_model",
              "start_separation", "cancel_job", "get_job_status", "get_result", "get_hardware_capabilities", "prepare_job", "cancel_pending_job")
TERMINAL = ("completed", "failed", "cancelled")


class InferenceProtocol:
    def __init__(self):
        self.supervisor = InferenceSupervisor()
        self.progress_trackers = {}
        self.session_id = uuid.uuid4().hex
        self.lock = RLock()
        self.jobs = {}
        self.active = None
        self.loaded = None
        self.cancelled = Event()
        self.thread = None
        self.actual_execution = None
        self.load_configuration = None
        self.maintenance = False
        from .model_inventory import InstalledModelInventory
        self.inventory = InstalledModelInventory()
        self.recovery_session = None
        self.stage_transaction = None
        self.durable = None
        self.durable_context = None
        self.closing_interrupted = False
        self.durable_recovery = {"actions": []}
        self.recovery_summary = {"schema_version": 1, "actions": [], "reclaimed_bytes": 0}
        from .ownership import default_state_root
        if default_state_root().exists():
            try:
                from .staging_recovery import RecoveryStore
                self.recovery_summary = RecoveryStore().recover()
            except Exception as exc:
                self.recovery_summary["warning"] = str(exc)[:500]
        from .database import default_database
        if default_database().exists():
            try:
                from .publication import reconcile
                self.durable_recovery = reconcile(self._durable_store())
            except Exception as exc:
                self.durable_recovery = {"warning": str(exc)[:500], "actions": []}

    def _durable_store(self):
        if self.durable is None:
            from .job_store import JobStore
            self.durable = JobStore()
        return self.durable

    def handle(self, method, params):
        if method == "prepare_job":
            return self._durable_store().prepare(params)
        if method == "cancel_pending_job":
            try:return self._durable_store().cancel_pending(params.get("job_id"))
            except InferenceError as exc:
                if exc.code == "UNKNOWN_JOB":return {"state": "not_admitted"}
                raise
        if method != "start_separation":return self._handle(method, params)
        with self.lock:
            if self.active or self.maintenance:raise InferenceError("BUSY", "One operation is already active.")
            if not self.loaded:raise InferenceError("MODEL_NOT_LOADED", "Load the selected revision first.")
            self.maintenance = True
            loaded, configuration = deepcopy(self.loaded), deepcopy(self.load_configuration)
        try:
            if self.durable_context is None:
                admission = {**params, "model_id": loaded["model_id"], "revision_id": loaded["revision_id"],
                             "model_directory": configuration["model_directory"], "device": loaded["requested_device"],
                             "allow_cpu_fallback": configuration.get("allow_cpu_fallback", False),
                             "processing_settings": configuration.get("processing_settings", {"thread_count": 4})}
                pending = self._durable_store().prepare(admission, native_lease_held=True)
                self.durable_context = self.durable.begin(pending["job_id"], configuration["model_directory"], loaded["requested_device"])
            context = self.durable_context;spec = context["spec"]
            if params.get("durable_job_id", context["job_id"]) != context["job_id"] or params.get("durable_attempt_id", context["attempt_id"]) != context["attempt_id"]:
                raise InferenceError("JOB_IDENTITY", "Job/attempt identity differs from the prepared immutable job.")
            if Path(params["input_path"]) != Path(spec["source"]["path"]) or Path(params["output_directory"]) != Path(spec["output_root"]):
                raise InferenceError("JOB_IDENTITY", "Source/output destination differs from the immutable job.")
            for key in ("stream_index", "allow_media_containers", "downmix_multichannel", "ffprobe_path", "output_format"):
                default = {"stream_index": None, "ffprobe_path": None, "output_format": "wav"}.get(key, False)
                if params.get(key, default) != spec["options"][key]:raise InferenceError("JOB_IDENTITY", "Audio/export settings differ from the immutable job.")
            return self._handle(method, params, reserved=True)
        except BaseException:
            if self.durable_context is not None and self.active is None:
                self.durable.terminal(self.durable_context["attempt_id"], "failed", {"code": "START_REFUSED", "message": "Immutable start request was refused; no output was published."})
                self.durable_context = None
            raise
        finally:
            with self.lock:self.maintenance = False

    @property
    def busy(self):
        with self.lock:
            return self.active is not None

    def _handle(self, method: str, params: dict, reserved=False) -> dict:
        # Snapshot state under lock; large hashes/probes must not hold it.
        if method == "list_models":
            return self.inventory.page(local_path(params.get("model_directory"), "model_directory"),
                                       params.get("cursor", 0), params.get("force_verify", False))
        if method == "get_hardware_capabilities":
            with self.lock:
                if self.active:
                    raise InferenceError("BUSY", "Refresh hardware inventory when processing is idle.")
                actual = deepcopy(self.actual_execution)
                processing_settings = deepcopy((self.load_configuration or {}).get("processing_settings", {"thread_count": 4}))
                identity = deepcopy(self.load_configuration or {})
            from .hardware import capabilities
            try:
                model_settings = manifest(identity.get("model_id", MODEL_ID), identity.get("revision_id"))["settings"]
            except InferenceError:
                model_settings = {}
            settings = {**model_settings, **processing_settings, "worker_count": 1, "precision": "fp32"}
            return capabilities(actual, settings)
        if method == "get_result":
            with self.lock:
                job = self._job(params.get("job_id"))
                if job["state"] != "completed":
                    error = job.get("error", {"code": "JOB_NOT_COMPLETE", "message": f"Job state is {job['state']}."})
                    raise InferenceError(error["code"], error["message"])
                result = deepcopy(job["result"])
            if "output_contract" in result and job.get("operation") == "start_separation":
                try:
                    validate_result(result["output_contract"], result, Path(result["output_directory"]))
                except InferenceError as exc:
                    raise InferenceError("RESULT_CHANGED", "A declared verified output is missing or has changed.") from exc
                return result  # validate_result already rehashed every declared file.
            for stem in result.get("stems", {}).values():
                path = Path(stem["path"])
                if not path.is_file() or sha256(path) != stem["sha256"]:
                    raise InferenceError("RESULT_CHANGED", "A verified output is missing or has changed.")
            return result
        if method == "unload_model":
            with self.lock:
                if self.active or self.maintenance:
                    raise InferenceError("BUSY", "Cancel or finish the current operation before unloading.")
                self.maintenance = True
                self.loaded = None
            try:
                errors, safe = self._stop_native()
                if not safe or errors:
                    error = InferenceError("CLEANUP_FAILED", "Native cleanup needs retry; details are in the local log.")
                    error.cleanup_errors = errors
                    raise error
                if self.durable_context is not None:
                    self.durable.terminal(self.durable_context["attempt_id"], "canceled", {"code": "MODEL_UNLOADED", "message": "Prepared model was unloaded before processing."})
                    self.durable_context = None
                return {"unloaded": True}
            finally:
                with self.lock:
                    self.maintenance = False
        with self.lock:
            if self.loaded and not self.active and (self.supervisor.process is None or self.supervisor.process.poll() is not None):
                self.loaded = None
            if method == "health_check":
                return {**runtime_health(), "loaded_model": deepcopy(self.loaded), "active_job_id": self.active,
                        "stage_recovery": deepcopy(self.recovery_summary),
                        "durable_recovery": deepcopy(self.durable_recovery),
                        "inference_process_id": self.supervisor.process.pid if self.supervisor.process and self.supervisor.process.poll() is None else None,
                        "device": self.loaded["effective_device"] if self.loaded else "cpu", "operations": list(OPERATIONS), "protocol_version": VERSION}
            if method == "list_devices":
                devices = [{"id": "auto", "available": True, "reason": "Auto uses matching verified local benchmark evidence, otherwise CPU. Model execution is rechecked."},
                           {"id": "cpu", "available": True, "reason": "Explicit CPU processing; no GPU runtime is required."}]
                for device in ("cuda", "directml"):
                    try:
                        runtime_python(device)
                        devices.append({"id": device, "available": True, "experimental": True,
                                        "reason": "Experimental optional runtime. Real model execution is checked before processing; availability is not acceleration evidence."})
                    except InferenceError as exc:
                        devices.append({"id": device, "available": False, "experimental": True, "reason": str(exc)})
                return {"devices": devices}
            if method in ("get_job_status", "cancel_job"):
                job_id = params.get("job_id")
                job = self._job(job_id)
                if method == "cancel_job":
                    accepted = job["state"] not in TERMINAL and job_id == self.active and not job.get("publication_published", False)
                    if accepted:
                        self.cancelled.set()
                        job["stage"] = "cancelling"
                        if job_id in self.progress_trackers:self.progress_trackers[job_id].update({"stage":"cancelling","activity":"Cancellation requested; waiting for authoritative terminal state"},force=True)
                    return {"accepted": accepted, "job_id": job_id}
                status = {k: deepcopy(v) for k, v in job.items() if k not in ("result", "started")}
                status["elapsed_seconds"] = job.get("elapsed_seconds", time.monotonic() - job["started"])
                tracker=self.progress_trackers.get(job_id)
                if tracker:
                    status["progress"]=tracker.snapshot(job["state"],self.supervisor.health() if hasattr(self.supervisor,"health") else {},job.get("error"))
                return status
            if method not in ("load_model", "start_separation"):
                raise InferenceError("UNKNOWN_METHOD", "Unsupported inference operation.")
            if self.active or self.maintenance and not reserved:
                raise InferenceError("BUSY", "One inference operation is already running.")
            if method == "load_model":
                model = manifest(params.get("model_id", MODEL_ID), params.get("revision_id"))
                requested = params.get("device", "cpu")
                if requested not in ("cpu", "auto", "cuda", "directml"):
                    raise InferenceError("DEVICE_UNSUPPORTED", "Choose Auto, CPU, CUDA or DirectML.")
                if requested != "auto" and requested not in model["supported_devices"]:
                    raise InferenceError("DEVICE_UNSUPPORTED", "The selected revision has no reviewed adapter for this device. Choose CPU; no model was substituted.")
                directory = local_path(params.get("model_directory"), "model_directory")
                command = {"method": "load", "model_id": model["model_id"], "revision_id": model["revision_id"], "model_directory": str(directory), "device": requested}
                fallback = params.get("allow_cpu_fallback", False)
                if type(fallback) is not bool:
                    raise InferenceError("INVALID_REQUEST", "allow_cpu_fallback must be a boolean.")
                command["allow_cpu_fallback"] = fallback
                command["processing_settings"] = params.get("processing_settings", {"thread_count": 4})
                declaration = {"model_id": model["model_id"], "revision_id": model["revision_id"],
                               "output_contract": contract_for(model), "manifest_sha256": revision_digest(model)}
                self.load_configuration = dict(command)
                self.loaded = None
                if self.durable_context is not None:
                    self.durable.terminal(self.durable_context["attempt_id"], "interrupted", {"code": "MODEL_REPLACED", "message": "Prepared attempt was replaced without processing."})
                    self.durable_context = None
                if params.get("durable_job_id"):
                    pending = self._durable_store().get_job(params["durable_job_id"])
                    options = pending["spec"]["options"]
                    if 'media_tools' in pending['spec']:
                        from .media_tools import snapshot
                        if pending['spec']['media_tools'] != snapshot():
                            raise InferenceError('MEDIA_CONFIGURATION', 'Prepared job uses a different media pair. Restore its verified tools or prepare a new job.')
                    if pending["model_id"] != model["model_id"] or pending["revision_id"] != model["revision_id"] or options["thread_count"] != command["processing_settings"].get("thread_count", 4) or options["allow_cpu_fallback"] != fallback:
                        raise InferenceError("JOB_IDENTITY", "Load differs from the immutable prepared model/settings.")
                    self.durable_context = self.durable.begin(pending["job_id"], directory, requested, params.get("batch_claim_token"))
                # Every load starts a fresh runtime. No previous model/settings leak.
            else:
                if not self.loaded:
                    raise InferenceError("MODEL_NOT_LOADED", "Load the model and await completion before starting separation.")
                if "model_id" in params and params["model_id"] != self.loaded["model_id"]:
                    raise InferenceError("MODEL_MISMATCH", "The requested model is not loaded. No substitution is allowed.")
                if params.get("revision_id") is not None and params["revision_id"] != self.loaded.get("revision_id"):
                    raise InferenceError("MODEL_MISMATCH", "The requested revision is not loaded. No substitution is allowed.")
                input_path = local_path(params.get("input_path"), "input_path")
                output_root = local_path(params.get("output_directory"), "output_directory")
                if not input_path.is_file():
                    raise InferenceError("INVALID_AUDIO", "Select an existing local audio input file.")
                if output_root.exists() and not output_root.is_dir():
                    raise InferenceError("INVALID_OUTPUT_PATH", "output_directory must be a directory.")
                options = {key: params[key] for key in ("stream_index", "allow_media_containers", "downmix_multichannel", "ffprobe_path", "output_format") if key in params}
                command = {"method": "separate", "input_path": str(input_path), "output_root": str(output_root), "options": options}
                declaration = {key: deepcopy(self.loaded[key]) for key in
                               ("model_id", "revision_id", "output_contract", "manifest_sha256")}
            job_id = uuid.uuid4().hex
            if method == "start_separation":job_id = self.durable_context["attempt_id"]
            while len(self.jobs) >= 20:
                oldest=next(iter(self.jobs));self.progress_trackers.pop(oldest,None);del self.jobs[oldest]
            self.jobs[job_id] = {"job_id": job_id, "operation": method, "state": "running",
                                 "stage": "starting", "started": time.monotonic(),
                                 "model_id": command.get("model_id", (self.loaded or {}).get("model_id")),
                                 "revision_id": command.get("revision_id", (self.loaded or {}).get("revision_id"))}
            self.jobs[job_id]["declaration"] = deepcopy(declaration)
            if self.durable_context:
                self.jobs[job_id]["durable_job_id"] = self.durable_context["job_id"]
                self.jobs[job_id]["durable_attempt_id"] = self.durable_context["attempt_id"]
            from .progress_events import ProgressTracker
            current=self.jobs[job_id]
            self.progress_trackers[job_id]=ProgressTracker(job_id,current.get("durable_job_id",job_id),current.get("durable_attempt_id"),self.session_id,current.get("model_id"),current.get("revision_id"),command.get("device",(self.loaded or {}).get("requested_device")),operation_kind=method)
            self.active = job_id
            self.cancelled = Event()
            self.thread = Thread(target=self._run, args=(job_id, command, self.cancelled), daemon=True)
            try:
                self.thread.start()
            except Exception as exc:
                self.jobs[job_id].update(state="failed", stage="stopped", error={"code": "START_FAILED", "message": str(exc)}, elapsed_seconds=0)
                self.active = None
            return {"job_id": job_id, "state": "running", **declaration, **({"durable_job_id": self.durable_context["job_id"], "durable_attempt_id": self.durable_context["attempt_id"]} if self.durable_context else {})}

    def _job(self, job_id):
        if not isinstance(job_id, str) or job_id not in self.jobs:
            raise InferenceError("UNKNOWN_JOB", "Job is unknown or no longer retained (last 20 jobs per session).")
        return self.jobs[job_id]

    def _stop_native(self):
        try:
            errors = self.supervisor.stop() or []
            process = getattr(self.supervisor, "process", None)
            return errors, process is None or process.poll() is not None
        except Exception as exc:
            logging.exception("Unexpected native cleanup failure")
            return [{"operation": "stop", "type": type(exc).__name__, "message": str(exc)[:1000]}], False

    def _run(self, job_id, command, cancelled):
        with self.lock:
            if self.active != job_id or self.jobs[job_id]["state"] in TERMINAL:return
            context = deepcopy(self.durable_context)
        staging, failure, cleanup_errors, published = None, None, [], False
        try:
            if command["method"] == "load":
                cleanup_errors, safe = self._stop_native()
                if not safe or cleanup_errors:raise InferenceError("CLEANUP_BLOCKED", "Previous native resources could not be released; retry cleanup.")
            if command["method"] == "separate":
                self.durable.record_runtime(context['attempt_id'],self.loaded)
                root = Path(command.pop("output_root"))
                from .staging_recovery import RecoverySession
                if self.recovery_session is None:self.recovery_session = RecoverySession()
                self.recovery_summary = self.recovery_session.store.recover()
                self.durable.processing(context["attempt_id"], self.loaded["effective_device"])
                self.stage_transaction = self.recovery_session.begin(root, job_id, self.jobs[job_id]["declaration"])
                self.durable.bind_stage(context["attempt_id"], self.stage_transaction)
                staging = self.stage_transaction.path
                command.update(staging=str(staging), stage_ownership=self.stage_transaction.command)

            def progress(payload):
                with self.lock:
                    keep = self.active == job_id and self.jobs[job_id]["state"] not in TERMINAL and not cancelled.is_set()
                    if keep:
                        self.jobs[job_id]["stage"] = payload["stage"]
                        tracker=self.progress_trackers.get(job_id)
                        if tracker:tracker.update(payload, (self.loaded or {}).get("effective_device"))
                    backend = (self.loaded or {}).get("effective_device") if payload["stage"] != "fallback_cpu" else None
                if keep and context:self.durable.progress(context["attempt_id"], payload, backend)

            progress({"stage":"checking_model" if command["method"]=="load" else "preparing_resources"})
            result = self._execute(command, cancelled, progress)
            if command["method"] == "separate":staging = self.stage_transaction.path
            declaration = self.jobs[job_id]["declaration"]
            if result.get("model_id") != declaration["model_id"] or result.get("revision_id") != declaration["revision_id"]:
                raise InferenceError("MODEL_MISMATCH", "Native result changed the selected model revision.")
            if staging:progress({"stage":"verifying_outputs","native_work_expected":False})
            if staging:validate_result(declaration["output_contract"], result, staging)
            result.update(deepcopy(declaration))
            result.update(job_id=job_id, elapsed_seconds=time.monotonic()-self.jobs[job_id]["started"])
            if context:result.update(durable_job_id=context["job_id"], durable_attempt_id=context["attempt_id"])
            if context and not staging:self.durable.record_runtime(context['attempt_id'],result)
            if staging:
                result["requested_device"] = self.loaded["requested_device"]
                if 'batch' in context['spec']:
                    result['origin']='batch';result['batch_id']=context['spec']['batch']['batch_id']
                result['identity_metadata_version']=1
                result['runtime_profile']=deepcopy(self.loaded['runtime_profile'])
                result['execution_identity']=deepcopy(self.loaded.get('evidence_identity'))
                result['processing_settings']=deepcopy(self.loaded['settings'])
                if result.get('media_tools') != self.loaded.get('media_tools'):
                    raise InferenceError('MEDIA_CONFIGURATION', 'Native media configuration changed after loading.')
                if self.loaded.get("fallback_reason"):
                    result["fallback_reason"] = self.loaded["fallback_reason"]
                    result["attempts"] = self.loaded.get("attempts", [])
                from .publication import prepare_receipt
                progress({"stage":"publishing_outputs","native_work_expected":False})
                prepare_receipt(self.durable, context, result, self.stage_transaction)
            with self.lock:
                if cancelled.is_set():raise InferenceError("CANCELLED", "Job cancelled; outputs were not published.")
                if staging:
                    folder = self.stage_transaction.publish();published = True;staging = None
                    for stem in result["stems"].values():stem["path"] = str(folder/stem["filename"])
                    result["output_directory"] = str(folder)
                    self.jobs[job_id].update(publication_published=True, stage="persisting_history")
            # Hashes and SQLite I/O stay outside the controller state lock.
            if published:
                from .publication import commit
                result = commit(self.durable, context["attempt_id"])
            elif context:self.durable.progress(context["attempt_id"], {"stage":"model_ready"}, result["effective_device"])
            with self.lock:
                if published:
                    self.actual_execution = {"effective_device":result["effective_device"], "providers":result["providers"],
                        "model_id":result["model_id"], "output_verified":True, "revision_id":result["revision_id"],
                        "acceleration_verified":result.get("acceleration_verified",False),
                        "checkpoint_path":self.loaded.get("model_path"), "checkpoint_verified":True,
                        "identity":deepcopy(self.loaded.get("evidence_identity"))}
                    self.durable_context = None
                else:self.loaded = result
                self.jobs[job_id].update(state="completed",stage="completed",result=result,elapsed_seconds=time.monotonic()-self.jobs[job_id]["started"])
                if job_id in self.progress_trackers:self.progress_trackers[job_id].update({"stage":"model_ready" if command["method"]=="load" else "completed","native_work_expected":False},force=True)
                self.active = None
        except Exception as exc:
            code = exc.code if isinstance(exc,InferenceError) else "IO_ERROR" if isinstance(exc,OSError) else "INTERNAL_ERROR"
            logging.error("Job %s failed: %s",job_id,traceback.format_exc())
            failure = {"code":"PUBLICATION_PENDING" if published else code,
                       "message":("Published files were preserved. Reconcile signed publication after fixing storage/database: " if published else "")+str(exc)[:3000]}
            cleanup_errors.extend(getattr(exc,"cleanup_errors",[]))
        finally:
            writer_stopped = True
            if failure is not None:
                errors,writer_stopped = self._stop_native();cleanup_errors.extend(errors)
            if staging and writer_stopped:
                try:
                    if self.stage_transaction:self.stage_transaction.abort()
                except Exception as exc:
                    cleanup_errors.append({"operation":"remove_staging","type":type(exc).__name__,"message":str(exc)[:1000]})
            if self.stage_transaction:
                self.stage_transaction.close();self.stage_transaction = None
            if failure and context:
                try:
                    if not published:self.durable.terminal(context["attempt_id"],("interrupted" if self.closing_interrupted else "canceled") if failure["code"]=="CANCELLED" else "failed",failure)
                    else:self.durable.close_attempt(context["attempt_id"])
                except Exception as exc:
                    cleanup_errors.append({"operation":"durable_terminal","type":type(exc).__name__,"message":str(exc)[:500]})
                    self.durable.close_attempt(context["attempt_id"])
                self.durable_context = None
            with self.lock:
                if self.active == job_id:
                    self.loaded = None;failure = failure or {"code":"INTERNAL_ERROR","message":"Job stopped without a result."}
                    self.jobs[job_id].update(state="cancelled" if failure["code"]=="CANCELLED" else "failed",stage="stopped",error=failure,
                        cleanup_errors=cleanup_errors[:16],cancellation_requested=cancelled.is_set(),elapsed_seconds=time.monotonic()-self.jobs[job_id]["started"])
                    if job_id in self.progress_trackers:self.progress_trackers[job_id].update({"stage":self.jobs[job_id]["state"]},force=True)
                    self.active = None

    def _execute(self, command, cancelled, progress):
        timeout = 300 if command["method"] == "load" else 7200
        requested = command.get("device")
        selection = None
        if command["method"] == "load" and requested == "auto":
            from .performance import choose_auto
            selection = choose_auto(command["model_id"], command.get("processing_settings"), command.get("revision_id"))
            command = dict(command, device=selection["device"])
        gpu = command.get("device") if command["method"] == "load" else (self.loaded or {}).get("effective_device")
        try:
            result = self.supervisor.call(command, cancelled, progress, timeout)
            if selection:
                result["requested_device"] = "auto"
                result["selection_reason"] = selection["reason"]
            return result
        except InferenceError as exc:
            retryable = {"DEVICE_UNAVAILABLE", "DEPENDENCY_MISSING", "GPU_RUNTIME_ERROR", "DEVICE_MISMATCH",
                         "ACCELERATION_UNVERIFIED", "OUT_OF_MEMORY", "CHILD_CRASH", "INFERENCE_FAILED", "RUNTIME_ERROR"}
            configuration = self.load_configuration or {}
            if gpu not in ("cuda", "directml") or not configuration.get("allow_cpu_fallback") or exc.code not in retryable or cancelled.is_set():
                raise
            # One retry, outside this method's try block. No recursive fallback.
            errors, safe = self._stop_native()
            if errors or not safe:
                exc.cleanup_errors = list(getattr(exc, "cleanup_errors", [])) + errors
                raise
            progress({"stage": "fallback_cpu"})
            reason = f"{gpu} failed ({exc.code}): {exc}. Retrying the same checkpoint on CPU."
            logging.warning(reason)
            cpu_load = dict(configuration, device="cpu", allow_cpu_fallback=False)
            loaded = self.supervisor.call(cpu_load, cancelled, progress, 300)
            loaded["requested_device"] = configuration["device"]
            loaded["fallback_reason"] = reason
            loaded["attempts"] = [{"device": gpu, "state": "failed", "code": exc.code}, {"device": "cpu", "state": "completed"}]
            if command["method"] == "load":
                return loaded
            # Failed/partial outputs never mix with a successful retry.
            previous = self.stage_transaction
            previous.abort()
            self.stage_transaction = self.recovery_session.begin(previous.path.parent, previous.value["job_id"], self.jobs[previous.value["job_id"]]["declaration"])
            if self.durable_context:self.durable.bind_stage(self.durable_context["attempt_id"], self.stage_transaction)
            command["staging"] = str(self.stage_transaction.path)
            command["stage_ownership"] = self.stage_transaction.command
            with self.lock:
                self.loaded = loaded
            if self.durable_context:self.durable.record_runtime(self.durable_context['attempt_id'],loaded)
            return self.supervisor.call(command, cancelled, progress, timeout)

    def close(self, interrupted=False):
        self.closing_interrupted = interrupted
        self.cancelled.set()
        if self.thread:
            self.thread.join(timeout=15)
        self._stop_native()
        if self.durable_context is not None:
            try:
                # EOF/shutdown can race the separate filesystem/SQLite commits.
                # A published or inaccessible bound destination needs authenticated
                # reconciliation, rather than a terminal state that hides its receipt.
                from .database import connect
                from contextlib import closing
                with self.lock, closing(connect(self.durable.path)) as connection:
                    row = connection.execute('SELECT publication_path FROM job_attempts WHERE attempt_id=?', (self.durable_context['attempt_id'],)).fetchone()
                    uncertain = False
                    if row and row[0]:
                        try:uncertain = Path(row[0]).exists() or not Path(Path(row[0]).anchor).exists()
                        except OSError:uncertain = True
                    if not uncertain:
                        self.durable.terminal(self.durable_context["attempt_id"], "interrupted" if interrupted else "canceled", {"code": "SESSION_ENDED", "message": "Session ended before a verified result commit."})
            except Exception:logging.exception("Durable session close requires restart reconciliation")
            finally:self.durable.close_attempt(self.durable_context["attempt_id"])
            self.durable_context = None
        if self.recovery_session is not None:
            self.recovery_session.close()
