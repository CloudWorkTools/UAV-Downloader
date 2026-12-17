"""Build a local Web preview from a checkout that includes the live release."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def preview_revisions(output):
    prefix = 'Repository preflight: '
    records = [json.loads(line.removeprefix(prefix)) for line in output.splitlines()
               if line.startswith(prefix)]
    if len(records) != 1:
        raise ValueError('無法確認線上版本，請檢查部署預檢')
    record = records[0]
    deployed, head = record.get('deployed'), record.get('local_head')
    if not deployed or not head:
        raise ValueError('無法確認線上版本或候選提交')
    if record.get('deployed_on_head') is not True:
        raise ValueError(f'候選 {head} 未確認包含線上版 {deployed}，請以線上版本為基準後再建置')
    return deployed, head


def verify_candidate(head, evidence_dir):
    """Build and run container verification tests."""
    app_image = f'uav-web-preview:{head[:12]}'
    tests_image = f'{app_image}-tests'

    print(f'驗證候選映像 {app_image} 與測試映像 {tests_image}', flush=True)

    evidence_dir.mkdir(parents=True, exist_ok=True)
    log_path = evidence_dir / 'verify.log'
    exit_code_path = evidence_dir / 'exit-code.txt'

    with open(log_path, 'a') as log_file:
        # Build tests image inheriting from app (main already built app image)
        print(f'建置測試映像，日誌寫入 {log_path}', flush=True)
        archive_proc = subprocess.Popen(['git', 'archive', head], cwd=ROOT, stdout=subprocess.PIPE)

        try:
            test_build_proc = subprocess.run(
                ['docker', 'build', '-f', 'Dockerfile.web-tests', '--build-arg', f'APP_IMAGE={app_image}', '-t', tests_image, '-'],
                stdin=archive_proc.stdout, check=False, stdout=log_file, stderr=subprocess.STDOUT)
        finally:
            if archive_proc.stdout:
                archive_proc.stdout.close()

        archive_rc = archive_proc.wait()
        if archive_rc != 0:
            print(f'git archive 失敗，exit code {archive_rc}，日誌保留於 {log_path}', flush=True)
            exit_code_path.write_text(str(archive_rc))
            return archive_rc

        if test_build_proc.returncode != 0:
            print(f'測試映像建置失敗，exit code {test_build_proc.returncode}，日誌保留於 {log_path}', flush=True)
            exit_code_path.write_text(str(test_build_proc.returncode))
            return test_build_proc.returncode

        # Run verification on host
        print('執行容器驗證...', flush=True)
        result = subprocess.run(
            ['bash', str(ROOT / 'scripts/check_web_container.sh'), app_image, tests_image, str(evidence_dir.resolve())],
            cwd=ROOT, check=False, stdout=log_file, stderr=subprocess.STDOUT)

        exit_code_path.write_text(str(result.returncode))
        print(f'驗證結果代碼: {result.returncode}，日誌保留於 {log_path}', flush=True)
        return result.returncode


def run_demo(container_id):
    """Wait for the preview container and verify basic API endpoints."""
    base_url = None
    # Get port once upfront
    for _ in range(30):
        try:
            binding = subprocess.check_output(['docker', 'port', container_id, '8080/tcp'], text=True).strip()
            if binding:
                base_url = f'http://{binding}'
                break
        except subprocess.CalledProcessError:
            pass
        time.sleep(1)

    if not base_url:
        raise RuntimeError('無法取得容器連接埠，預覽啟動失敗')

    # Retry all three JSON checks together with bounded retry (30-45s)
    deadline = time.time() + 45
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f'{base_url}/api/status', timeout=5) as resp:
                status_data = json.loads(resp.read().decode())
                if status_data.get('status') != 'ok':
                    raise RuntimeError(f'狀態檢查失敗，預期 ok 但得到 {status_data.get("status")}')

            with urllib.request.urlopen(f'{base_url}/api/download/tasks', timeout=5) as resp:
                tasks_data = json.loads(resp.read().decode())
                demo_tasks = [t for t in tasks_data.get('tasks', []) if t.get('task_id') == 'demo']
                if not demo_tasks or demo_tasks[0].get('status') != 'paused':
                    raise RuntimeError('找不到暫停的示範任務')

            with urllib.request.urlopen(f'{base_url}/api/settings', timeout=5) as resp:
                settings_data = json.loads(resp.read().decode())
                capacity = settings_data.get('staging_available_bytes')
                if not isinstance(capacity, int) or capacity < 0:
                    raise RuntimeError(f'staging_available_bytes 必須為非負整數，得到 {capacity}')

            print('Demo API 驗證通過', flush=True)
            return
        except Exception as e:
            last_error = e
            time.sleep(2)

    raise RuntimeError(f'Demo API 驗證失敗: {last_error}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only', action='store_true', help='Verify the baseline without building')
    parser.add_argument('--verify', action='store_true', help='Run container verification tests')
    parser.add_argument('--evidence-dir', type=Path, help='Directory to store verification evidence (required with --verify)')
    parser.add_argument('--demo', action='store_true', help='Start preview with demo task and staging config')
    args = parser.parse_args()

    if args.verify and not args.evidence_dir:
        parser.error('--verify requires --evidence-dir DIR')

    try:
        preflight = subprocess.check_output(
            [sys.executable, str(ROOT / 'scripts/deploy_remote.py'), '--preflight'], cwd=ROOT, text=True)
        deployed, head = preview_revisions(preflight)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{error}\n')

    print(f'線上版 {deployed}\n候選提交 {head}', flush=True)
    if args.check_only:
        return 0

    image = f'uav-web-preview:{head[:12]}'

    # Create evidence dir early if --verify is used, to capture app build failures too
    if args.verify:
        resolved_evidence_dir = args.evidence_dir.resolve()
        if resolved_evidence_dir.exists() and any(resolved_evidence_dir.iterdir()):
            parser.error(f'evidence-dir {resolved_evidence_dir} 已存在且非空，請使用新目錄或清空後再試')
        resolved_evidence_dir.mkdir(parents=True, exist_ok=True)
        (resolved_evidence_dir / 'candidate.txt').write_text(head)

    # Build app image first (used by both verify and preview)
    archive_proc = subprocess.Popen(['git', 'archive', head], cwd=ROOT, stdout=subprocess.PIPE)

    try:
        if args.verify:
            log_path = resolved_evidence_dir / 'verify.log'
            with open(log_path, 'a') as log_file:
                build_proc = subprocess.run(
                    ['docker', 'build', '-f', 'Dockerfile.web', '-t', image, '-'],
                    stdin=archive_proc.stdout, check=False, stdout=log_file, stderr=subprocess.STDOUT)
        else:
            build_proc = subprocess.run(
                ['docker', 'build', '-f', 'Dockerfile.web', '-t', image, '-'],
                stdin=archive_proc.stdout, check=False)
    finally:
        if archive_proc.stdout:
            archive_proc.stdout.close()

    archive_rc = archive_proc.wait()
    if archive_rc != 0 or build_proc.returncode != 0:
        exit_code = build_proc.returncode if build_proc.returncode != 0 else archive_rc
        if args.verify:
            (resolved_evidence_dir / 'exit-code.txt').write_text(str(exit_code))
            parser.exit(exit_code, f'應用映像建置失敗，退出碼 {exit_code}\n')
        else:
            raise RuntimeError(f'應用映像建置失敗，exit code {exit_code}')

    if args.verify:
        exit_code = verify_candidate(head, resolved_evidence_dir)
        if exit_code != 0:
            parser.exit(exit_code, f'容器驗證失敗，退出碼 {exit_code}\n')

    docker_args = ['docker', 'run', '--rm', '-d', '--init',
                   '--security-opt', f'seccomp={ROOT / "scripts" / "chrome-seccomp.json"}',
                   '-p', '127.0.0.1::8080']

    if args.demo:
        staging_dir = '/tmp/uav-preview-staging'
        bootstrap_script = f'''
import json, os, sys
os.makedirs('/config', exist_ok=True)
tasks = [{{"task_id": "demo", "url": "https://example.com/demo", "dest": "/downloads", "name": "示範暫停任務", "status": "paused", "phase": "暫停"}}]
with open('/config/web_download_tasks.json', 'w') as f: json.dump(tasks, f)
os.makedirs('{staging_dir}', exist_ok=True)
prefs = {{"staging_dir": "{staging_dir}"}}
with open('/config/ui_prefs.json', 'w') as f: json.dump(prefs, f)
os.execvp("uav-web", ["uav-web"])
'''
        docker_args.extend([
            '-e', 'UAV_FIRECRAWL_ENABLED=0',
            '--tmpfs', '/config:uid=1000,gid=1000,mode=0700',
            image, 'python3', '-c', bootstrap_script
        ])
    else:
        docker_args.extend(['-e', 'UAV_FIRECRAWL_ENABLED=0', image])

    container = subprocess.check_output(docker_args, text=True).strip()

    try:
        if args.demo:
            run_demo(container)

        binding = subprocess.check_output(['docker', 'port', container, '8080/tcp'], text=True).strip()
        print(f'本機預覽 http://{binding}/\n容器 {container}', flush=True)
    except Exception as e:
        subprocess.run(['docker', 'stop', container], check=False)
        raise RuntimeError(f'預覽啟動失敗: {e}')

    return 0


if __name__ == '__main__':
    sys.exit(main())
