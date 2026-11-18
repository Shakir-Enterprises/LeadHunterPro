"""Cross-process AI admission; queue waiting never spends the HTTP deadline."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from pathlib import Path
import hashlib, os, sqlite3, time, uuid

_owner = ContextVar('ai_owner', default=('', 'research', None))
_held = ContextVar('ai_slots', default=frozenset())


def _windows_process_alive(pid):
    # Windows os.kill() sends a console event or terminates the process;
    # its signal-zero behavior is not POSIX's read-only existence probe.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        # Access denial or an unknown query failure retains the lease. A
        # nonexistent PID is the one failure that safely proves absence.
        return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER
    try:
        result = kernel.WaitForSingleObject(handle, 0)
        return result != 0  # WAIT_OBJECT_0 means the process has exited
    finally:
        kernel.CloseHandle(handle)


def _process_alive(pid):
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        return _windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class AIQueueCancelled(RuntimeError):
    pass


class AIQueueBusy(TimeoutError):
    pass


@contextmanager
def ai_work(user_id='', lane='research', cancel=None):
    token = _owner.set((user_id or 'background', lane, cancel))
    try:
        yield
    finally:
        _owner.reset(token)


def ai_owner(user_id='', lane='research', cancel=None):
    def decorate(fn):
        @wraps(fn)
        def call(*args, **kwargs):
            with ai_work(user_id, lane, cancel):
                return fn(*args, **kwargs)
        return call
    return decorate


def research_job(fn):
    @wraps(fn)
    def call(*args, **kwargs):
        with ai_work(kwargs.get('user_id', ''), cancel=kwargs.get('cancel')):
            return fn(*args, **kwargs)
    return call


def resource_key(base_url, model):
    # Keys sharing an endpoint/model share capacity; credentials/prompts are
    # deliberately absent from persisted queue rows.
    return hashlib.sha256((base_url.rstrip('/')+'|'+model).encode()).hexdigest()


class AICoordinator:
    def __init__(self, path, *, capacity=1, wait_seconds=900, poll_seconds=.1):
        self.path = str(path)
        self.capacity = max(1, int(capacity))
        self.wait_seconds = max(.1, float(wait_seconds))
        self.poll_seconds = poll_seconds
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS ai_requests(
                    id TEXT PRIMARY KEY, resource TEXT NOT NULL, user_id TEXT NOT NULL,
                    lane TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                    pid INTEGER NOT NULL, state TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS ai_requests_resource ON ai_requests(resource,state);
                CREATE TABLE IF NOT EXISTS ai_turns(
                    resource TEXT NOT NULL,user_id TEXT NOT NULL,served INTEGER NOT NULL,
                    PRIMARY KEY(resource,user_id));
                CREATE TABLE IF NOT EXISTS ai_lanes(
                    resource TEXT PRIMARY KEY,sequence INTEGER NOT NULL,email_streak INTEGER NOT NULL);
            ''')

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.execute('PRAGMA busy_timeout=5000')
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _claim(self, identity, resource, lease_seconds):
        with self._conn() as conn:
            conn.execute('BEGIN IMMEDIATE')
            now = time.time()
            conn.execute('DELETE FROM ai_requests WHERE expires < ?', (now,))
            for request_id, pid in conn.execute('SELECT id,pid FROM ai_requests WHERE resource=?', (resource,)).fetchall():
                if not _process_alive(pid):
                    conn.execute('DELETE FROM ai_requests WHERE id=?', (request_id,))
            active = conn.execute("SELECT COUNT(*) FROM ai_requests WHERE resource=? AND state='active'", (resource,)).fetchone()[0]
            if active >= self.capacity:
                return False
            conn.execute('INSERT OR IGNORE INTO ai_lanes VALUES(?,0,0)', (resource,))
            sequence, streak = conn.execute('SELECT sequence,email_streak FROM ai_lanes WHERE resource=?', (resource,)).fetchone()
            waiting = conn.execute("SELECT r.id,r.user_id,r.lane,r.created,COALESCE(t.served,0) FROM ai_requests r LEFT JOIN ai_turns t ON t.resource=r.resource AND t.user_id=r.user_id WHERE r.resource=? AND r.state='waiting'", (resource,)).fetchall()
            if not waiting:
                return False
            emails = [r for r in waiting if r[2]=='email']
            research = [r for r in waiting if r[2]!='email']
            eligible = emails if emails and (streak < 2 or not research) else research
            selected = min(eligible, key=lambda r:(r[4], r[3], r[0]))
            if selected[0] != identity:
                return False
            conn.execute("UPDATE ai_requests SET state='active',expires=? WHERE id=?", (now+lease_seconds, identity))
            conn.execute('INSERT INTO ai_turns VALUES(?,?,?) ON CONFLICT(resource,user_id) DO UPDATE SET served=excluded.served', (resource, selected[1], sequence+1))
            conn.execute('UPDATE ai_lanes SET sequence=?,email_streak=? WHERE resource=?', (sequence+1, streak+1 if selected[2]=='email' else 0, resource))
            return True

    @contextmanager
    def slot(self, resource, *, lease_seconds=180, cancel=None):
        if resource in _held.get():
            yield
            return
        user, lane, inherited_cancel = _owner.get()
        cancel = cancel or inherited_cancel
        identity = uuid.uuid4().hex
        started = time.monotonic()
        with self._conn() as conn:
            conn.execute('INSERT INTO ai_requests VALUES(?,?,?,?,?,?,?,?)',
                (identity, resource, user or 'background', lane, time.time(),
                 time.time()+self.wait_seconds+30, os.getpid(), 'waiting'))
        token = None
        try:
            while True:
                if cancel and cancel():
                    raise AIQueueCancelled('AI work cancelled while queued')
                if time.monotonic()-started > self.wait_seconds:
                    raise AIQueueBusy('AI capacity queue wait expired')
                if self._claim(identity, resource, max(30, lease_seconds)):
                    token = _held.set(_held.get() | {resource})
                    break
                time.sleep(self.poll_seconds)
            yield
        finally:
            if token is not None:
                _held.reset(token)
            with self._conn() as conn:
                conn.execute('DELETE FROM ai_requests WHERE id=?', (identity,))


@contextmanager
def ai_slot(base_url, model, *, lease_seconds=180, cancel=None):
    from app.core.config import settings
    if not settings.AI_COORDINATION_ENABLED:
        yield
        return
    path = settings.AI_QUEUE_DB or str(Path(__file__).resolve().parents[2]/'output'/'ai_queue.db')
    coordinator = AICoordinator(path, capacity=settings.AI_MAX_CONCURRENT_REQUESTS,
                                wait_seconds=settings.AI_QUEUE_WAIT_S)
    with coordinator.slot(resource_key(base_url, model), lease_seconds=lease_seconds, cancel=cancel):
        yield
