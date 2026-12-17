#!/usr/bin/env python3
import argparse, hashlib, json, os, signal, subprocess, sys, tempfile, time, urllib.request, socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def git_ls_files():
    r = subprocess.run(['git', 'ls-files', '-co', '--exclude-standard', '-z'], cwd=ROOT, capture_output=True, check=True)
    return [p for p in r.stdout.decode().split('\0') if p]

def hash_snapshot(files):
    h = {}
    for f in files:
        p = ROOT / f
        if p.is_symlink():
            h[f] = os.readlink(p)
        elif p.is_file():
            h[f] = hashlib.sha256(p.read_bytes()).hexdigest()
        else:
            h[f] = None
    return h

def check_healthy():
    try:
        r = urllib.request.urlopen('http://localhost:8080/health', timeout=2)
        d = json.loads(r.read())
        return (d.get('service') == 'strata' and d.get('status') == 'ok'
                and d.get('model') == 'qwen4-35b-a3b-ud-iq3_xxs' and d.get('loaded') is True)
    except Exception:
        return False

def start_strata(tmpdir):
    src = Path.home() / '.local/share/strata/install/strata-qwen4-35b-a3b-ud-iq3_xxs.json'
    if not src.exists():
        raise RuntimeError(f'strata profile not found: {src}')
    cfg = json.loads(src.read_text())
    cfg['port'] = 8080
    cfg['thinking'] = 'off'
    cfg_path = Path(tmpdir) / 'strata.json'
    cfg_path.write_text(json.dumps(cfg))
    proc = subprocess.Popen(['strata', 'serve', '--profile', str(cfg_path), '--offline', '--quiet'], cwd=ROOT)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f'strata process exited early with code {proc.returncode}')
        if check_healthy():
            return proc
        time.sleep(1)
    proc.terminate()
    proc.wait(timeout=5)
    raise RuntimeError('strata failed to become healthy within 120s')

def main():
    ap = argparse.ArgumentParser(description='Run Qwen4 task via opencode2')
    ap.add_argument('--file', action='append', required=True, help='File in scope (repeatable)')
    ap.add_argument('--test', action='append', required=True, help='pytest file (repeatable)')
    ap.add_argument('--timeout-seconds', type=int, default=600)
    ap.add_argument('task', help='Task description')
    args = ap.parse_args()

    if args.timeout_seconds <= 0:
        ap.error('--timeout-seconds must be positive')

    # Validate paths: repo-relative, no git internals, no symlinks, resolve within ROOT
    for f in args.file + args.test:
        p = Path(f)
        if p.is_absolute() or str(p).startswith('-') or '..' in p.parts or str(p).startswith('.git/'):
            ap.error(f'invalid path: {f}')
        rp = ROOT / p
        if rp.is_symlink():
            ap.error(f'symlink not allowed: {f}')
        resolved = rp.resolve()
        if not resolved.is_relative_to(ROOT):
            ap.error(f'path resolves outside ROOT: {f}')
        if not resolved.is_file():
            ap.error(f'file not found: {f}')

    # Validate test files: must be under tests/ and end with .py
    for f in args.test:
        if not f.startswith('tests/') or not f.endswith('.py'):
            ap.error(f'test file must be under tests/ and end with .py: {f}')

    before = hash_snapshot(git_ls_files())

    with tempfile.TemporaryDirectory() as tmpdir:
        env = os.environ.copy()
        env['PYTHONPATH'] = f"{ROOT / 'src'}:{env.get('PYTHONPATH', '')}"
        env['CONFIG_DIR'] = tmpdir
        env['UAV_FIRECRAWL_ENABLED'] = '0'

        proc = None
        if not check_healthy():
            # Check if port 8080 is already occupied before starting
            try:
                sock = socket.create_connection(('localhost', 8080), timeout=2)
                sock.close()
                raise RuntimeError('port 8080 is already in use by another service')
            except (ConnectionRefusedError, OSError):
                pass
            proc = start_strata(tmpdir)

        try:
            prompt = f"Scope: {', '.join(args.file)}. Only modify files listed above. Shell tool timeout is in milliseconds. Main process runs tests. No git writes, no delegation. Task: {args.task}"
            cmd = ['opencode2', 'run', '--model', 'strata/qwen4-35b-a3b-ud-iq3_xxs', '--standalone', prompt]
            result = subprocess.run(cmd, cwd=ROOT, env=env, timeout=args.timeout_seconds, check=True)

            after = hash_snapshot(git_ls_files())
            changed = [f for f in set(before) | set(after) if before.get(f) != after.get(f)]
            allowed = set(args.file)
            extra = [f for f in changed if f not in allowed]
            if extra:
                raise RuntimeError(f'out-of-scope changes detected: {extra}')

            subprocess.run(['git', 'diff', '--check'], cwd=ROOT, check=True)
            subprocess.run([sys.executable, '-m', 'pytest', '-q'] + args.test, cwd=ROOT, env=env, check=True)
        finally:
            if proc and proc.poll() is None:
                try:
                    proc.send_signal(signal.SIGINT)
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait(timeout=5)

if __name__ == '__main__':
    main()
