#!/bin/sh
set -eu

root=/share/下載目錄
outside=/share/範圍外
mkdir -p "$root/一月收藏/精選" "$root/空資料夾" "$outside"
printf 'test fixture\n' >"$root/使用說明.txt"
printf 'video metadata fixture\n' >"$root/一月收藏/精選/DEMO-007.mp4"
printf 'video metadata fixture\n' >"$root/這是一個用於驗收手機畫面的長檔名測試樣本＿外部加入的影片_DEMO-008.mp4"
printf 'outside the download root\n' >"$outside/隔離範圍外.txt"
ln -s "$outside" "$root/外部指標"
for row in $(seq 1 55); do
  printf 'fixture %s\n' "$row" >"$root/測試檔案-$(printf %03d "$row").txt"
done
chown -R smbtest:smbtest "$root" "$outside"
