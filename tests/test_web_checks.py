"""The shared Web check command must fail closed and discover frontend tests."""
import os
from pathlib import Path
import re
import subprocess
from textwrap import dedent

import pytest


@pytest.mark.parametrize('draft,flow,result', [
    ('false', 'success', 0), ('true', 'skipped', 0),
    ('false', 'skipped', 1), ('false', 'failure', 1), ('true', 'cancelled', 1),
])
def test_flow_job_cannot_skip_a_merge_candidate(draft, flow, result):
    workflow = Path(__file__).resolve().parents[1] / '.github/workflows/web-check.yml'
    script = re.search(r'name: 要求流程文件檢查通過\n.*?run: \|\n(.*?)(?=\n      - )',
                       workflow.read_text(), re.DOTALL)
    assert script
    result_code = subprocess.run(['bash', '-c', dedent(script[1])],
                                 env={**os.environ, 'FLOW_RESULT': flow, 'DRAFT': draft},
                                 capture_output=True, text=True)
    assert result_code.returncode == result


@pytest.mark.parametrize('python_status,node_status,expected', [(9, 0, 9), (0, 7, 7), (0, 0, 0)])
def test_web_check_command(tmp_path, python_status, node_status, expected):
    tools = tmp_path / 'tools'
    tools.mkdir()
    log = tmp_path / 'calls'
    for name, status in [('python-check', python_status), ('node', node_status)]:
        executable = tools / name
        executable.write_text(f'#!/bin/sh\nprintf "%s" "$PYTHONPATH" > "$CHECK_IMPORTS"\nprintf "%s\\n" "$*" >> "$CHECK_LOG"\nexit {status}\n')
        executable.chmod(0o755)
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['bash', str(root / 'scripts/check_web.sh')], cwd=tmp_path,
                            env={**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH'],
                                 'PYTHON': str(tools / 'python-check'), 'CHECK_LOG': str(log),
                                 'PYTHONPATH': '/extra/modules', 'CHECK_IMPORTS': str(tmp_path / 'imports')},
                            capture_output=True, text=True)
    assert result.returncode == expected, result.stderr
    assert (tmp_path / 'imports').read_text().split(os.pathsep) == [str(root / 'src'), '/extra/modules']
    calls = log.read_text().splitlines()
    assert calls[0].startswith('-m pytest -q ')
    assert 'tests/test_crawler_naming.py' in calls[0].split()
    assert {'tests/test_hanime1.py', 'tests/test_pathlen.py', 'tests/test_ui_theme.py',
            'tests/test_media_errors.py'} <= set(calls[0].split())
    assert 'tests/test_supjav_chrome.py' in calls[0].split()
    assert 'tests/test_supjav.py' in calls[0].split()
    assert 'tests/test_missav_parsing.py' in calls[0].split()
    if python_status:
        assert len(calls) == 1
    elif node_status:
        assert len(calls) == 3
    else:
        assert calls.pop(1) == 'scripts/benchmark_search.py'
        assert calls[1:] == [str(path.relative_to(root)) for path in sorted((root / 'tests').glob('*.cjs'))]


@pytest.mark.parametrize('append_status,browse_status', [(0, 0), (7, 0), (0, 9)])
def test_smb_container_gate_runs_append_and_browse_and_propagates_failure(tmp_path, append_status, browse_status):
    import json
    import sys
    tools = tmp_path / 'tools'
    tools.mkdir()
    log = tmp_path / 'docker.jsonl'
    docker = tools / 'docker'
    docker.write_text(f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
append = args[0] == 'run' and any(arg.endswith('-append') for arg in args)
browse = args[0] == 'run' and any(arg.endswith('-browse') for arg in args)
source = sys.stdin.read() if append or browse else ''
with open(os.environ['DOCKER_LOG'], 'a') as output:
    output.write(json.dumps(dict(args=args, source=source)) + '\\n')
sys.exit(int(os.environ['APPEND_STATUS']) if append else int(os.environ['BROWSE_STATUS']) if browse else 0)
''')
    docker.chmod(0o755)
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['bash', 'scripts/check_smb_batch_container.sh', 'test-image'], cwd=root,
                            env={**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH'],
                                 'DOCKER_LOG': str(log), 'APPEND_STATUS': str(append_status),
                                 'BROWSE_STATUS': str(browse_status)},
                            capture_output=True, text=True, timeout=10)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    append = [call for call in calls if call['args'][0] == 'run' and any(arg.endswith('-append') for arg in call['args'])]
    assert len(append) == 1, 'CI must run the dedicated SMB append acceptance'
    assert 'batch append SMB: PASS' in append[0]['source']
    assert result.returncode == (append_status or browse_status), result.stderr
    assert any(call['args'][:2] == ['rm', '-fv'] and any(arg.endswith('-append') for arg in call['args']) for call in calls)
    if append_status:
        assert not any(call['args'][0] == 'run' and any(arg.endswith('-subtitles') for arg in call['args']) for call in calls)
    browse = [call for call in calls if call['args'][0] == 'run' and any(arg.endswith('-browse') for arg in call['args'])]
    if append_status:
        assert not browse
    else:
        assert len(browse) == 1 and 'NAS browsing against Samba: PASS' in browse[0]['source']
    assert any(call['args'][:2] == ['rm', '-fv'] and any(arg.endswith('-browse') for arg in call['args']) for call in calls)


@pytest.mark.parametrize('browser_status', [0, 13])
def test_web_container_gate_requires_full_browser_and_propagates_failure(tmp_path, browser_status):
    import json
    import sys
    tools = tmp_path / 'tools'
    tools.mkdir()
    log = tmp_path / 'docker.jsonl'
    docker = tools / 'docker'
    docker.write_text(f'''#!{sys.executable}
import json, os, sys
args = sys.argv[1:]
with open(os.environ['DOCKER_LOG'], 'a') as output:
    output.write(json.dumps(args) + '\\n')
if args[:2] == ['run', '-d']: print('ephemeral-app')
if args[0] == 'port': print('127.0.0.1:12345')
if 'node' in args: sys.exit(int(os.environ['BROWSER_STATUS']))
''')
    docker.chmod(0o755)
    curl = tools / 'curl'
    curl.write_text('''#!/bin/sh
for arg do
 case "$arg" in
  */api/status) printf '{"status":"ok"}'; exit 0;;
  */api/settings) printf '{"nas":{}}'; exit 0;;
 esac
done
while [ "$#" -gt 0 ]; do
 if [ "$1" = '-o' ]; then shift; printf 'select-page-button\\nwindow.NasSettings\\nwindow.createVideoSelection\\n' > "$1"; fi
 shift
done
''')
    curl.chmod(0o755)
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(['bash', 'scripts/check_web_container.sh', 'app-image', 'browser-image'], cwd=root,
                            env={**os.environ, 'PATH': str(tools) + os.pathsep + os.environ['PATH'],
                                 'DOCKER_LOG': str(log), 'BROWSER_STATUS': str(browser_status)},
                            capture_output=True, text=True, timeout=10)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    browser = [args for args in calls if 'node' in args]
    assert len(browser) == 1, 'formal-container smoke must run the full-page browser acceptance'
    assert 'browser-image' in browser[0]
    assert '--network' in browser[0] and 'host' in browser[0]
    assert 'tools/web-ci/check_mobile_actions.cjs' in browser[0]
    assert 'http://127.0.0.1:12345/' in browser[0]
    assert result.returncode == browser_status, result.stderr
    assert ['rm', '-fv', 'ephemeral-app'] in calls
    assert '--init' in calls[0]
    assert 'seccomp='+str(root/'scripts/chrome-seccomp.json') in calls[0]
    assert any('xvfb-run' in call for call in calls if call[0]=='exec')


def test_ci_watcher_tracks_one_run_and_only_prints_changes(monkeypatch, capsys):
    import importlib.util
    import json
    import sys
    from types import SimpleNamespace

    path = Path(__file__).resolve().parents[1] / 'scripts/watch_web_ci.py'
    spec = importlib.util.spec_from_file_location('watch_web_ci', path)
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    sha = 'a' * 40
    monkeypatch.setattr(sys, 'argv', ['watch_web_ci.py', '123', '--head', sha])
    calls, sleeps = [], []
    responses = iter([
        subprocess.CalledProcessError(1, 'gh'),
        ('queued', ''), ('queued', ''), ('in_progress', ''), ('completed', 'success'),
    ])
    def run(args, **kwargs):
        calls.append(args)
        item = next(responses)
        if isinstance(item, Exception):
            raise item
        status, conclusion = item
        return SimpleNamespace(stdout=json.dumps(dict(headSha=sha, status=status,
                                                       conclusion=conclusion, url='https://example.test/run')))
    monkeypatch.setattr(watcher.subprocess, 'run', run)
    monkeypatch.setattr(watcher.time, 'sleep', sleeps.append)
    assert watcher.main() == 0
    assert all(call == ['gh', 'run', 'view', '123', '--repo', 'CloudWorkTools/UAV-Downloader',
                        '--json', 'headSha,status,conclusion,url'] for call in calls)
    assert sleeps == [1, 15, 15, 15]
    output = capsys.readouterr().out
    assert output.count('queued') == 1
    assert 'in_progress' in output and 'completed success' in output


@pytest.mark.parametrize('status,conclusion,head,expected', [
    ('completed', 'failure', 'a' * 40, 1),
    ('completed', 'cancelled', 'a' * 40, 1),
    ('completed', 'success', 'b' * 40, 1),
])
def test_ci_watcher_rejects_failure_and_wrong_head(monkeypatch, status, conclusion, head, expected):
    import importlib.util
    import json
    import sys
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location('watch_web_ci', Path(__file__).resolve().parents[1] / 'scripts/watch_web_ci.py')
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    monkeypatch.setattr(sys, 'argv', ['watch_web_ci.py', '123', '--head', 'a' * 40, '--repo', 'owner/repo'])
    monkeypatch.setattr(watcher.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=json.dumps(
        dict(headSha=head, status=status, conclusion=conclusion, url='url'))))
    assert watcher.main() == expected


def test_ci_watcher_stops_after_read_failures(monkeypatch):
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location('watch_web_ci', Path(__file__).resolve().parents[1] / 'scripts/watch_web_ci.py')
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    monkeypatch.setattr(sys, 'argv', ['watch_web_ci.py', '123', '--head', 'a' * 40])
    calls, sleeps = [], []
    def fail(*args, **kwargs):
        calls.append(args)
        raise subprocess.TimeoutExpired('gh', 30)
    monkeypatch.setattr(watcher.subprocess, 'run', fail)
    monkeypatch.setattr(watcher.time, 'sleep', sleeps.append)
    assert watcher.main() == 1
    assert len(calls) == 4 and sleeps == [1, 2, 4]


@pytest.mark.parametrize('response', [
    'null', '[]',
    '{"headSha": null, "status": "completed", "conclusion": "success", "url": "url"}',
    '{"headSha": "' + 'a' * 40 + '", "status": "unknown", "conclusion": null, "url": "url"}',
])
def test_ci_watcher_retries_malformed_response_and_rejects_invalid_run_id(monkeypatch, response):
    import importlib.util
    import sys
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location('watch_web_ci', Path(__file__).resolve().parents[1] / 'scripts/watch_web_ci.py')
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    monkeypatch.setattr(sys, 'argv', ['watch_web_ci.py', 'latest', '--head', 'a' * 40])
    with pytest.raises(SystemExit) as error:
        watcher.main()
    assert error.value.code != 0
    monkeypatch.setattr(sys, 'argv', ['watch_web_ci.py', '123', '--head', 'a' * 40])
    monkeypatch.setattr(watcher.subprocess, 'run', lambda *a, **kw: SimpleNamespace(
        stdout=response))
    sleeps = []
    monkeypatch.setattr(watcher.time, 'sleep', sleeps.append)
    assert watcher.main() == 1
    assert sleeps == [1, 2, 4]
