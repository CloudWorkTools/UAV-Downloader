#!/usr/bin/env python3
"""Watch one GitHub Actions run without modifying it."""
import argparse
import json
import re
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_id')
    parser.add_argument('--head', required=True)
    parser.add_argument('--repo', default='CloudWorkTools/UAV-Downloader')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9]+', args.run_id):
        parser.error('run-id must be numeric')
    if not re.fullmatch(r'[0-9a-fA-F]{40}', args.head):
        parser.error('--head must be a 40-character hexadecimal SHA')
    previous = None
    failures = 0
    while True:
        try:
            result = subprocess.run(
                ['gh', 'run', 'view', args.run_id, '--repo', args.repo,
                 '--json', 'headSha,status,conclusion,url'],
                capture_output=True, text=True, check=True, timeout=30)
            run = json.loads(result.stdout)
            if not isinstance(run, dict):
                raise ValueError('invalid run response')
            head, status, conclusion, url = (run[key] for key in ('headSha', 'status', 'conclusion', 'url'))
            if (not isinstance(head, str) or not re.fullmatch(r'[0-9a-fA-F]{40}', head)
                    or status not in ('requested', 'waiting', 'pending', 'queued', 'in_progress', 'completed')
                    or (conclusion is not None and not isinstance(conclusion, str))
                    or not isinstance(url, str)):
                raise ValueError('invalid run response')
        except (subprocess.SubprocessError, OSError, ValueError, KeyError) as exc:
            failures += 1
            if failures >= 4:
                print(f'Unable to read run after {failures} attempts: {exc}', file=sys.stderr)
                return 1
            time.sleep(2 ** (failures - 1))
            continue
        failures = 0
        if head.lower() != args.head.lower():
            print(f'Head mismatch: expected {args.head}, got {head}', file=sys.stderr)
            return 1
        current = (status, conclusion)
        if current != previous:
            print(f'{status} {conclusion or ""} {url}'.strip(), flush=True)
            previous = current
        if status == 'completed':
            return 0 if conclusion == 'success' else 1
        time.sleep(15)


if __name__ == '__main__':
    sys.exit(main())
