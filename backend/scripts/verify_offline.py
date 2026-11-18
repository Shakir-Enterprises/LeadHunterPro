"""Run backend tests in a disposable copy without production state or network.

Install this checkout's requirements in the current Python environment, then run::

    python backend/scripts/verify_offline.py
    python backend/scripts/verify_offline.py tests/leads --report ../offline.json

The default source is the backend directory containing this script. A report
path must be outside that source. JSON, pytest log and JUnit XML are saved there
when requested; otherwise the temporary run is removed after its JSON summary.
Network-marked tests are always deselected. Blocked attempts are counted even
when a test handles the refusal. This checks trusted project tests, not arbitrary
untrusted code; operating-system isolation is still needed for untrusted code.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import parse_qs, unquote, urlsplit
import xml.etree.ElementTree as ET


EXCLUDED_DIRS = {
    '.git', '.venv', 'venv', 'env', '__pycache__', '.pytest_cache', '.pytest_tmp',
    '.mypy_cache', '.ruff_cache', '.tox', '.nox', 'node_modules', 'output',
    'outputs', 'backups', 'backup', 'work', 'logs', 'cache', 'caches', 'private', '.claude',
}
EXCLUDED_SUFFIXES = {'.db', '.sqlite', '.sqlite3', '.log', '.pyc', '.pyo', '.bak',
                     '.tenant', '.enc', '.gpg', '.age', '.aes', '.7z', '.zip', '.pem', '.key',
                     '.p12', '.pfx', '.tar', '.gz', '.xz', '.bz2'}


def copy_filter(directory: str, names: list[str]) -> list[str]:
    excluded = []
    for name in names:
        path = Path(directory) / name
        lower = name.lower()
        if (path.is_symlink() or lower in EXCLUDED_DIRS or lower.startswith(('.env', '.venv'))
                or (lower in {'data', 'database'} and (Path(directory) / 'app/core/config.py').is_file())
                or lower == 'company_profile.json' or lower.startswith('.pytest_tmp')
                or '.bak.' in lower
                or path.suffix.lower() in EXCLUDED_SUFFIXES
                or lower.endswith(('.db-wal', '.db-shm', '.sqlite-wal', '.sqlite-shm', '.sqlite3-wal', '.sqlite3-shm'))):
            excluded.append(name)
    return excluded


def clean_environment(source: Path, run: Path) -> dict[str, str]:
    """Remove application settings inherited from a live operator shell."""
    environment = dict(os.environ)
    config = source / 'app' / 'core' / 'config.py'
    tree = ast.parse(config.read_text(encoding='utf-8-sig'))
    settings_names = {
        node.target.id for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
        and node.target.id.isupper()
    }
    for key in list(environment):
        if key.upper() in settings_names or key.upper().startswith('LEADHUNTER_'):
            del environment[key]
    temp = run / 'temp'
    temp.mkdir()
    environment.update({
        'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1', 'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONIOENCODING': 'utf-8', 'LEADHUNTER_ENV': 'test',
        'LEADHUNTER_STORE_BACKEND': 'sqlite', 'LEADHUNTER_MULTI_TENANT_ENABLED': 'false',
        'DATABASE_URL': 'sqlite:///' + (run / 'database.db').as_posix(),
        'AUTH_SECRET_KEY': 'isolated-offline-verification-secret-only',
        'TMPDIR': str(temp), 'TMP': str(temp), 'TEMP': str(temp),
    })
    # Test options from a shell must not override this runner's safety flags.
    environment.pop('PYTEST_ADDOPTS', None)
    environment.pop('PYTEST_PLUGINS', None)
    return environment


def within(path: object, run: Path) -> bool:
    if isinstance(path, int):
        return True  # Existing descriptors, e.g. stdout, are not path opens.
    try:
        return Path(os.fsdecode(path)).resolve().is_relative_to(run)
    except (TypeError, ValueError, OSError):
        return False


def safe_sleeper(arguments: object) -> bool:
    """The process-liveness regression may spawn a local Python sleeper."""
    # Windows emits the quoted command line in the subprocess audit event.
    if isinstance(arguments, str):
        return arguments == subprocess.list2cmdline(
            [sys.executable, '-c', 'import time; time.sleep(30)'])
    if not isinstance(arguments, (list, tuple)) or len(arguments) != 3:
        return False
    try:
        if Path(arguments[0]).resolve() != Path(sys.executable).resolve() or arguments[1] != '-c':
            return False
        expected = ast.parse('import time; time.sleep(30)')
        return ast.dump(ast.parse(arguments[2])) == ast.dump(expected)
    except (TypeError, ValueError, SyntaxError):
        return False


def install_guards(run: Path) -> dict[str, object]:
    """Confine Python filesystem mutations and SQLite, and block network I/O."""
    import socket
    import sqlite3
    import threading

    counts: dict[str, object] = {'network_attempts': 0, 'filesystem_refusals': 0,
                                'subprocess_refusals': 0, 'redirected_databases': 0}
    original_connect = sqlite3.connect

    def database_path(database: object) -> object:
        if not isinstance(database, (str, bytes, os.PathLike)):
            return database
        raw = os.fsdecode(database)
        if raw == ':memory:':
            return database
        if raw.startswith('file:'):
            uri = urlsplit(raw)
            if uri.path == ':memory:' or parse_qs(uri.query).get('mode') == ['memory']:
                return database
            value = unquote(uri.path)
            if len(value) > 3 and value[0] == '/' and value[2] == ':':
                value = value[1:]
            if uri.netloc or not within(value, run):
                raise AssertionError('SQLite URI outside isolated verification refused')
            return database
        if within(raw, run):
            return database
        mapped = run / 'sqlite' / (hashlib.sha256(str(Path(raw).resolve()).encode()).hexdigest() + '.db')
        mapped.parent.mkdir(parents=True, exist_ok=True)
        counts['redirected_databases'] += 1
        return str(mapped)

    def connect(database: object, *args: object, **kwargs: object):
        return original_connect(database_path(database), *args, **kwargs)

    sqlite3.connect = connect
    scope = threading.local()
    original_pair = socket.socketpair
    original_socket_connect = socket.socket.connect

    def refuse_network(*args: object, **kwargs: object):
        counts['network_attempts'] += 1
        raise AssertionError('External network forbidden in offline verification')

    def pair(*args: object, **kwargs: object):
        scope.internal_pair = True
        try:
            return original_pair(*args, **kwargs)
        finally:
            scope.internal_pair = False

    def socket_connect(sock: object, address: object):
        if getattr(scope, 'internal_pair', False) and isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return original_socket_connect(sock, address)
        return refuse_network()

    socket.socketpair = pair
    socket.socket.connect = socket_connect
    socket.socket.connect_ex = refuse_network
    socket.socket.sendto = refuse_network
    if hasattr(socket.socket, 'sendmsg'):
        socket.socket.sendmsg = refuse_network
    socket.create_connection = refuse_network
    socket.getaddrinfo = refuse_network
    socket.gethostbyname = refuse_network
    socket.gethostbyname_ex = refuse_network
    socket.gethostbyaddr = refuse_network
    socket.getnameinfo = refuse_network

    mutation_events = {'os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.utime',
                       'os.truncate', 'os.link', 'os.symlink', 'os.rename'}

    def audit(event: str, args: tuple[object, ...]):
        paths = []
        if event == 'open':
            path, mode, flags = args
            if (isinstance(mode, str) and any(c in mode for c in 'wax+')) or (
                    isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
                paths = [path]
        elif event in mutation_events:
            paths = list(args[:2]) if event in {'os.link', 'os.symlink', 'os.rename'} else [args[0]]
        elif event == 'sqlite3.connect':
            # Covers direct Connection constructors as well as connect().
            value = database_path(args[0])
            if value != args[0]:
                raise AssertionError('Direct SQLite constructor outside isolated verification refused')
        elif event in {'socket.connect', 'socket.sendto', 'socket.sendmsg', 'socket.getaddrinfo',
                       'socket.gethostbyname', 'socket.gethostbyaddr', 'socket.getnameinfo'}:
            address = args[1] if len(args) > 1 else None
            if not (event == 'socket.connect' and getattr(scope, 'internal_pair', False)
                    and isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1')):
                refuse_network()
        elif event == 'subprocess.Popen':
            if not safe_sleeper(args[1]):
                counts['subprocess_refusals'] += 1
                raise AssertionError('Subprocess outside offline verification contract refused')
        elif event in {'os.system', 'os.posix_spawn', 'os.fork'}:
            counts['subprocess_refusals'] += 1
            raise AssertionError('External process launch forbidden in offline verification')
        for path in paths:
            null_device = (not isinstance(path, int)
                           and Path(os.fsdecode(path)).resolve() == Path(os.devnull).resolve())
            if not within(path, run) and not null_device:
                counts['filesystem_refusals'] += 1
                raise AssertionError('Filesystem mutation outside isolated verification refused')

    sys.addaudithook(audit)
    return counts


class TestCounts:
    def __init__(self):
        self.deselected = 0

    def pytest_deselected(self, items):
        self.deselected += len(items)


def worker(run: Path, targets: list[str], keyword: str | None) -> int:
    backend = run / 'backend'
    os.chdir(backend)
    sys.path.insert(0, str(backend))
    sys.dont_write_bytecode = True
    guards = install_guards(run)
    counts = TestCounts()
    result = 2
    failure = None
    try:
        import bcrypt
        import pytest
        import pytest_asyncio.plugin
        import app.core.logging as logs

        salt = bcrypt.gensalt
        bcrypt.gensalt = lambda *args, **kwargs: salt(rounds=4)
        logs._output_dir = lambda: str(run / 'logs')
        (run / 'logs').mkdir()
        arguments = targets + ['-o', 'addopts=', '-m', 'not network',
                               '-o', 'log_file=' + str(run / 'logs' / 'pytest.log'),
                               '--basetemp=' + str(run / 'pytest'),
                               '--junitxml=' + str(run / 'tests.xml'),
                               '-p', 'no:cacheprovider', '-q', '--tb=short']
        if keyword:
            arguments += ['-k', keyword]
        result = int(pytest.main(arguments, plugins=[pytest_asyncio.plugin, counts]))
    except Exception as exc:
        failure = f'{type(exc).__name__}: {exc}'
        print(failure)
    cases = []
    skips = Counter()
    failures = []
    xml = run / 'tests.xml'
    if xml.exists():
        cases = list(ET.parse(xml).getroot().iter('testcase'))
        for case in cases:
            skip = case.find('skipped')
            if skip is not None:
                skips[skip.get('message', 'unspecified')] += 1
            for tag in ('failure', 'error'):
                for item in case.findall(tag):
                    failures.append({'name': case.get('classname', '') + '::' + case.get('name', ''),
                                     'type': tag, 'message': item.get('message', '')})
    errors = sum(item['type'] == 'error' for item in failures)
    failed = sum(item['type'] == 'failure' for item in failures)
    skipped = sum(skips.values())
    if result >= 2 and failure is None:
        failure = f'pytest exited with code {result}; inspect the pytest log'
    report = {
        'status': 'passed' if result == 0 else 'failed', 'exit_code': result,
        'timestamp_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'python': sys.version.split()[0], 'cases': len(cases),
        'passed': len(cases) - failed - errors - skipped,
        'failures': failed, 'errors': errors, 'skips': skipped,
        'deselected': counts.deselected,
        'skip_reasons': [{'reason': reason, 'count': count} for reason, count in sorted(skips.items())],
        'blocked_external_network_attempts': guards['network_attempts'],
        'blocked_filesystem_mutations': guards['filesystem_refusals'],
        'blocked_subprocesses': guards['subprocess_refusals'],
        'redirected_databases': guards['redirected_databases'],
        'failed_cases': failures, 'runner_error': failure,
    }
    (run / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('targets', nargs='*', default=['tests'])
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--report', type=Path)
    parser.add_argument('-k', '--keyword')
    parser.add_argument('--_worker', type=Path, help=argparse.SUPPRESS)
    options = parser.parse_args()
    targets = options.targets or ['tests']
    if options._worker:
        return worker(options._worker.resolve(), targets, options.keyword)
    source = options.source.resolve()
    if not (source / 'app' / 'core' / 'config.py').is_file() or not (source / 'tests').is_dir():
        parser.error('--source must be a backend checkout with app/core/config.py and tests/')
    for target in targets:
        relative = Path(target.split('::', 1)[0])
        if relative.is_absolute() or not (source / relative).resolve().is_relative_to(source / 'tests'):
            parser.error('test targets must be relative paths inside tests/')
    report_path = options.report.resolve() if options.report else None
    if report_path and report_path.is_relative_to(source):
        parser.error('--report must be outside the backend source directory')
    temporary_root = Path(tempfile.gettempdir()).resolve()
    if temporary_root.is_relative_to(source):
        parser.error('temporary directory must be outside the backend source; configure TMPDIR/TEMP elsewhere')
    with tempfile.TemporaryDirectory(prefix='leadhunter-offline-', dir=temporary_root) as directory:
        run = Path(directory).resolve()
        backend = run / 'backend'
        shutil.copytree(source, backend, ignore=copy_filter)
        entry = backend / 'scripts' / 'verify_offline.py'
        entry.parent.mkdir(exist_ok=True)
        shutil.copyfile(Path(__file__).resolve(), entry)
        command = [sys.executable, str(entry), '--_worker', str(run), *targets]
        if options.keyword:
            command += ['-k', options.keyword]
        with (run / 'tests.log').open('w', encoding='utf-8') as log:
            process = subprocess.run(command, cwd=backend, env=clean_environment(source, run),
                                     stdout=log, stderr=subprocess.STDOUT, check=False)
        generated = run / 'report.json'
        if generated.exists():
            report = json.loads(generated.read_text(encoding='utf-8'))
            expected_status = 'passed' if process.returncode == 0 else 'failed'
            if report.get('exit_code') != process.returncode or report.get('status') != expected_status:
                report.update(status='failed', exit_code=2,
                              runner_error='Worker report disagrees with process exit status')
        else:
            report = {'status': 'failed', 'exit_code': process.returncode or 2,
                      'runner_error': 'Worker exited before producing a report'}
        if report_path:
            report_path.parent.mkdir(parents=True, exist_ok=True)
            for extension, original in (('.log', 'tests.log'), ('.xml', 'tests.xml')):
                if (run / original).exists():
                    destination = report_path.with_suffix(extension)
                    shutil.copyfile(run / original, destination)
                    report[extension[1:] + '_path'] = str(destination)
            report_path.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, indent=2))
        if report['exit_code']:
            print((run / 'tests.log').read_text(encoding='utf-8')[-4000:])
        return report['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())
