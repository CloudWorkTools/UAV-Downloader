import {stripVTControlCharacters} from 'node:util';

const statusNames = {
  pending: '等待下載', preparing: '準備中', downloading: '下載中', merging: '合併中',
  subtitles: '字幕處理中', publishing: '整理並儲存中', uploading: '傳送到 NAS 中',
  pausing: '暫停中', paused: '已暫停', cancelling: '取消中', cancelled: '已取消',
  completed: '已完成', failed: '失敗', skipped: '已略過',
};

export const filters = [
  {key: '1', label: '全部', matches: () => true},
  {key: '2', label: '進行中', matches: status => ['preparing', 'downloading', 'merging', 'subtitles', 'publishing', 'uploading', 'pausing', 'cancelling'].includes(status)},
  {key: '3', label: '等待／暫停', matches: status => ['pending', 'paused'].includes(status)},
  {key: '4', label: '完成', matches: status => status === 'completed'},
  {key: '5', label: '失敗', matches: status => status === 'failed'},
];

export function clean(value) {
  return stripVTControlCharacters(String(value ?? ''))
    .replace(/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/gu, ' ')
    .replace(/\s+/gu, ' ').trim();
}

export function statusName(status) {
  return Object.hasOwn(statusNames, status) ? statusNames[status] : clean(status) || '未知狀態';
}

export function taskLine(task) {
  const name = clean(task.name) || '下載任務';
  const progress = typeof task.progress === 'number' && Number.isFinite(task.progress) &&
    (Number(task.total_segments) > 0 || task.status === 'completed')
    ? ` · ${Math.min(100, Math.max(0, task.progress))}%` : '';
  const phase = clean(task.phase);
  return `${name} · ${statusName(task.status)}${progress}${phase ? ` · ${phase}` : ''}`;
}

export function queueUrl(input) {
  const base = new URL(input);
  if (base.username || base.password || base.search || base.hash || !['http:', 'https:'].includes(base.protocol)) {
    throw new Error('Web 位址必須是 HTTP 或 HTTPS，且不可包含帳密、查詢參數或片段。');
  }
  if (base.protocol === 'http:' && !['127.0.0.1', 'localhost', '[::1]'].includes(base.hostname)) {
    throw new Error('遠端 Web 位址須使用 HTTPS。');
  }
  base.pathname = `${base.pathname.replace(/\/$/, '')}/api/download/tasks`;
  return base;
}

export async function getQueue(url, {signal, token} = {}) {
  const headers = {accept: 'application/json'};
  if (token) headers.authorization = `Bearer ${token}`;
  const response = await fetch(url, {headers, signal, redirect: 'error'});
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  if (!data || typeof data !== 'object' || !Array.isArray(data.tasks) ||
      data.tasks.some(task => !task || typeof task !== 'object' || typeof task.status !== 'string')) {
    throw new Error('伺服器回傳的任務格式不正確。');
  }
  return data.tasks;
}
