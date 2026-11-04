"""Current-user database registry; serializes exact-revision reference admission/removal."""
from contextlib import closing, contextmanager
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import uuid

from .database import connect
from .model_registry import InferenceError
from .model_storage import RevisionLease, atomic_json, safe_path
from .ownership import FileLease, file_identity, identity_matches, read_metadata, utc
from .staging_recovery import canonical


class ReferenceRegistry:
    def __init__(self, database, root=None):
        self.root = safe_path(Path(root) if root else Path(os.environ.get('AVS_REFERENCE_REGISTRY_ROOT') or Path(os.environ['LOCALAPPDATA']) / 'AIVocalStudio' / 'ModelReferences'))
        self.root.mkdir(parents=True, exist_ok=True)
        with FileLease(self.root / '.registry.lock', 10):
            owner = self.root / 'owner.json'
            if not owner.exists():
                if set(p.name for p in self.root.iterdir()) - {'.registry.lock'}:raise InferenceError('REFERENCE_REGISTRY', 'Reference registry root has unrecognized contents; nothing was removed.')
                atomic_json(owner, {'schema_version': 1, 'product': 'AIVocalStudio.ModelReferences', 'identity': file_identity(self.root), 'key': secrets.token_hex(32)})
            self.owner = read_metadata(owner)
            if self.owner.get('schema_version') != 1 or self.owner.get('product') != 'AIVocalStudio.ModelReferences' or not identity_matches(self.root,self.owner.get('identity')) or not isinstance(self.owner.get('key'), str) or len(self.owner['key']) != 64:
                raise InferenceError('REFERENCE_REGISTRY', 'Reference registry ownership is uncertain; model removal is refused.')
            self.entries = safe_path(self.root / 'databases');self.entries.mkdir(exist_ok=True)
            key = hashlib.sha256(str(database).casefold().encode()).hexdigest()
            path = self.entries / (key + '.json')
            self.entry_path = path
            value = {'schema_version': 1, 'product': 'AIVocalStudio.RegisteredDatabase', 'path': str(database), 'identity': file_identity(database), 'registered_utc': utc(), 'retired': False}
            if path.exists():
                old = self.read(path)
                if not identity_matches(database,old['identity']):raise InferenceError('REFERENCE_DATABASE_CHANGED', 'Registered database file identity changed. Preserve/review the old references before registering a replacement.')
                if old.get('retired'):raise InferenceError('REFERENCE_DATABASE_RETIRED', 'This database registry entry was explicitly retired. Use a new data location for new work.')
            else:atomic_json(path, {**value, 'hmac': self.sign(value)})

    @contextmanager
    def admission(self):
        with FileLease(self.root / '.registry.lock', 10):
            if self.read(self.entry_path).get('retired'):raise InferenceError('REFERENCE_DATABASE_RETIRED', 'Database registration was retired; new work is refused.')
            yield

    def sign(self, value):
        return hmac.new(bytes.fromhex(self.owner['key']), canonical(value), hashlib.sha256).hexdigest()

    def read(self, path):
        value = read_metadata(path);signature = value.pop('hmac', None)
        if value.get('schema_version') != 1 or value.get('product') != 'AIVocalStudio.RegisteredDatabase' or not isinstance(signature, str) or not hmac.compare_digest(signature, self.sign(value)):
            raise InferenceError('REFERENCE_REGISTRY', 'Registered database metadata failed authentication.')
        return value

    def gate(self, model):
        return RevisionLease(self.root, model)

    def summary(self, model_id, revision_id):
        total, references, examined = 0, [], 0
        with FileLease(self.root / '.registry.lock', 10):
            for path in self.entries.glob('*.json'):
                examined += 1
                if examined > 64:raise InferenceError('REFERENCE_REGISTRY_LIMIT', 'More than 64 database registrations require deliberate registry maintenance before removal.')
                value = self.read(path)
                if value.get('retired'):continue
                database = safe_path(Path(value['path']))
                if not database.is_file() or not identity_matches(database,value['identity']):
                    raise InferenceError('REFERENCE_DATABASE_UNAVAILABLE', 'A registered history database is unavailable/changed. References cannot be proven absent; model removal is refused.')
                with closing(connect(database, True)) as c:
                    if c.execute('PRAGMA user_version').fetchone()[0] not in (2,3,4):raise InferenceError('REFERENCE_DATABASE_SCHEMA', 'A registered database uses an unsupported reference schema; deletion is refused.')
                    total += c.execute('SELECT count(*) FROM model_references WHERE model_id=? AND revision_id=? AND protected=1', (model_id, revision_id)).fetchone()[0]
                    if len(references) < 101:
                        references.extend({**dict(r), 'database': str(database)} for r in c.execute('SELECT owner_type,owner_id,created_utc FROM model_references WHERE model_id=? AND revision_id=? AND protected=1 LIMIT ?', (model_id, revision_id, 101-len(references))))
        return total, references

    def retire(self, database, confirmed=False, release_unavailable=False):
        if confirmed is not True:raise InferenceError('CONFIRMATION_REQUIRED', 'Confirm retiring this database registration; files are preserved.')
        path = self.entries / (hashlib.sha256(str(database).casefold().encode()).hexdigest() + '.json')
        with FileLease(self.root / '.registry.lock', 10):
            value = self.read(path);target = safe_path(Path(value['path']))
            if target.exists():
                if not identity_matches(target,value['identity']):raise InferenceError('REFERENCE_DATABASE_CHANGED', 'Changed database identity requires deliberate review, not automatic retirement.')
                with closing(connect(target, True)) as c:
                    if c.execute('SELECT count(*) FROM model_references WHERE protected=1').fetchone()[0]:raise InferenceError('MODEL_REFERENCED', 'Forget protected history records before retiring a readable database.')
                    if c.execute("SELECT count(*) FROM job_attempts WHERE state IN ('pending','preparing','processing')").fetchone()[0]:raise InferenceError('JOB_ACTIVE', 'A database with active work cannot be retired.')
            elif release_unavailable is not True:
                raise InferenceError('REFERENCE_DATABASE_UNAVAILABLE', 'Confirm explicit release of unverified unavailable-database references separately.')
            value.update(retired=True, retired_utc=utc(), release_unavailable=release_unavailable)
            atomic_json(path, {**value, 'hmac': self.sign(value)})
        return {'retired': True, 'database': str(target), 'files_preserved': True}
