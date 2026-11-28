'use strict';

const button = document.getElementById('run');
const status = document.getElementById('status');
const result = document.getElementById('result');

function node(tag, txt, className) {
  const element = document.createElement(tag);
  if (txt !== undefined) element.textContent = txt;
  if (className) element.className = className;
  return element;
}

function show(data) {
  const stats = document.getElementById('stats');
  const rows = document.getElementById('rows');
  stats.replaceChildren();
  rows.replaceChildren();
  for (const [label, number] of [['示例资料', data.documents], ['表单字段', data.fields], ['已填写', data.filled], ['留空', data.empty]]) {
    const card = node('div', undefined, 'stat');
    card.append(node('strong', number), node('span', label));
    stats.append(card);
  }
  for (const row of data.rows) {
    const tr = node('tr');
    const name = node('td', row.label_zh);
    name.append(node('small', row.field_id));
    const value = node('td', row.value);
    if (row.derived) value.append(node('span', '由规则计算', 'badge'));
    const sources = [...new Set(row.source.map(item => item.file.replace('sample/', '')))].join('、');
    tr.append(name, value, node('td', sources));
    rows.append(tr);
  }
  result.hidden = false;
}

button.addEventListener('click', async () => {
  button.disabled = true;
  status.textContent = '正在处理虚构资料…';
  try {
    const response = await fetch('/api/demo', { cache: 'no-store' });
    if (!response.ok) throw new Error('demo unavailable');
    const data = await response.json();
    show(data);
    status.textContent = `处理完成 · ${data.pages} 页可编辑示例 PDF`;
  } catch {
    status.textContent = '示例暂时无法运行，请稍后重试。';
  } finally {
    button.disabled = false;
  }
});
