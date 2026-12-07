"""Build a local Web preview from a checkout that includes the live release."""

import argparse
import json
import subprocess
import sys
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only', action='store_true', help='Verify the baseline without building')
    args = parser.parse_args()

    try:
        preflight = subprocess.check_output(
            [sys.executable, str(ROOT / 'scripts/deploy_remote.py'), '--preflight'], cwd=ROOT, text=True)
        deployed, head = preview_revisions(preflight)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{error}\n')

    print(f'線上版 {deployed}\n候選提交 {head}', flush=True)
    if args.check_only:
        return
    image = f'uav-web-preview:{head[:12]}'
    with subprocess.Popen(['git', 'archive', head], cwd=ROOT, stdout=subprocess.PIPE) as archive:
        subprocess.run(['docker', 'build', '-f', 'Dockerfile.web', '-t', image, '-'],
                       stdin=archive.stdout, check=True)
        if archive.wait():
            raise RuntimeError('無法建立候選提交的建置內容')
    container = subprocess.check_output(
        ['docker', 'run', '--rm', '-d', '-p', '127.0.0.1::8080', '-e',
         'UAV_FIRECRAWL_ENABLED=0', image], text=True).strip()
    binding = subprocess.check_output(['docker', 'port', container, '8080/tcp'], text=True).strip()
    print(f'本機預覽 http://{binding}/\n容器 {container}', flush=True)


if __name__ == '__main__':
    main()
