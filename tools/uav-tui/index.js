#!/usr/bin/env node
import React, {useEffect, useState} from 'react';
import {Box, Text, render, useApp, useInput, useStdout} from 'ink';
import {clean, filters, getQueue, queueUrl, taskLine} from './queue.js';

const h = React.createElement;
const usage = '用法：node index.js [--url 影匣網址]\n按 1–5 篩選，n／p 換頁，q 離開。';
let url;
try {
  const args = process.argv.slice(2);
  if (args.length === 1 && ['--help', '-h'].includes(args[0])) {
    console.log(usage);
    process.exit(0);
  }
  if (args.length && (args.length !== 2 || args[0] !== '--url')) throw new Error(usage);
  url = queueUrl(args[1] || 'http://127.0.0.1:8080');
} catch (error) {
  console.error(clean(error.message));
  process.exit(2);
}

const options = {token: process.env.UAV_TUI_TOKEN};
if (!process.stdin.isTTY || !process.stdout.isTTY) {
  try {
    const tasks = await getQueue(url, {...options, signal: AbortSignal.timeout(5000)});
    console.log(tasks.length ? tasks.map(taskLine).join('\n') : '目前沒有下載任務。');
  } catch (error) {
    console.error(`讀取下載佇列失敗：${clean(error.message)}`);
    process.exitCode = 1;
  }
} else {
  function App() {
    const {exit} = useApp();
    const {stdout} = useStdout();
    const [snapshot, setSnapshot] = useState(null);
    const [error, setError] = useState('');
    const [filter, setFilter] = useState('1');
    const [page, setPage] = useState(0);
    const [, setSizeVersion] = useState(0);

    useEffect(() => {
      let running = true;
      let timer;
      let controller;
      async function refresh() {
        controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 5000);
        try {
          const tasks = await getQueue(url, {...options, signal: controller.signal});
          if (running) {
            setSnapshot(tasks);
            setError('');
          }
        } catch (problem) {
          if (running) setError(clean(problem.message) || '連線逾時');
        } finally {
          clearTimeout(timeout);
          if (running) timer = setTimeout(refresh, 1000);
        }
      }
      refresh();
      return () => {
        running = false;
        clearTimeout(timer);
        controller?.abort();
      };
    }, []);

    useEffect(() => {
      const resize = () => setSizeVersion(value => value + 1);
      stdout.on('resize', resize);
      return () => stdout.off('resize', resize);
    }, [stdout]);

    const visible = (snapshot || []).filter(task => filters.find(item => item.key === filter).matches(task.status));
    const narrow = (stdout.columns || 80) < 48;
    const pageSize = Math.max(1, (stdout.rows || 24) - (narrow ? 7 : 6));
    const lastPage = Math.max(0, Math.ceil(visible.length / pageSize) - 1);
    const currentPage = Math.min(page, lastPage);

    useInput((input, key) => {
      if (input === 'q' || (key.ctrl && input === 'c')) return exit();
      if (filters.some(item => item.key === input)) {
        setFilter(input);
        setPage(0);
      } else if (input === 'n' || key.rightArrow) {
        setPage(value => Math.min(lastPage, value + 1));
      } else if (input === 'p' || key.leftArrow) {
        setPage(value => Math.max(0, Math.min(lastPage, value) - 1));
      }
    });

    const status = error ? `連線失敗，${snapshot ? '顯示上次資料' : '等待連線'}：${error}` : snapshot ? '連線正常' : '讀取中…';
    const heading = filters.map(item => `${item.key}:${narrow ? item.label.replace('／暫停', '') : item.label}${filter === item.key ? '✓' : ''}`);
    const rows = visible.slice(currentPage * pageSize, (currentPage + 1) * pageSize);
    return h(Box, {flexDirection: 'column'},
      h(Text, {bold: true}, '影匣 · 下載佇列'),
      h(Text, {color: error ? 'yellow' : 'green', wrap: 'truncate-end'}, status),
      h(Text, {wrap: 'truncate-end'}, narrow ? heading.slice(0, 3).join(' ') : heading.join(' ')),
      ...(narrow ? [h(Text, {key: 'filters', wrap: 'truncate-end'}, heading.slice(3).join(' '))] : []),
      ...(rows.length ? rows.map((task, index) =>
        h(Text, {key: task.task_id || index, wrap: 'truncate-end'}, taskLine(task)))
        : [h(Text, {key: 'empty'}, snapshot ? '沒有符合的任務。' : '正在讀取任務。')]),
      h(Text, {dimColor: true, wrap: 'truncate-end'}, `第 ${currentPage + 1}/${lastPage + 1} 頁  n/p 換頁  q 離開`),
    );
  }

  const view = render(h(App));
  await view.waitUntilExit();
}
