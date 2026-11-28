'use strict';

const button = document.getElementById('run');
const status = document.getElementById('status');
const result = document.getElementById('result');
const form = document.getElementById('upload-form');
const analyzeButton = document.getElementById('analyze-button');
const uploadStatus = document.getElementById('upload-status');
const documentsInput = document.getElementById('documents');
let localToken = null;
let mode = 'demo';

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
  const hasForm = data.example_only || data.has_form;
  document.getElementById('ocr-evidence').hidden = !data.ocr_demo;
  const templateSource=document.getElementById('template-source');
  templateSource.hidden=!data.template_source;
  templateSource.textContent=data.template_source?'使用模板：'+data.template_source:'';
  const warnings=document.getElementById('analysis-warnings'); warnings.replaceChildren(); warnings.hidden=!data.warnings?.length;
  for(const warning of data.warnings||[]) warnings.append(node('li',warning));
  document.getElementById('result-heading').textContent = hasForm ? '填写记录' : '识别记录';
  document.getElementById('rows-caption').textContent = hasForm ? '已填写的字段及其来源' : '已识别的信息及其来源';
  const cards = hasForm ? [[data.example_only ? '示例资料' : '客户资料', data.documents], ['表单字段', data.fields], ['已填写', data.filled], ['留空', data.empty]]
    : [['客户资料', data.documents], ['成功处理', data.successful], ['识别信息', data.recognized], ['耗时（秒）', data.elapsed_seconds]];
  for (const [label, number] of cards) {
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
    const sources = [...new Set(row.source.map(item => `${item.file.replace('sample/', '')}${item.page ? ` · 第 ${item.page} 页` : ''}`))].join('、');
    tr.append(name, value, node('td', sources));
    rows.append(tr);
  }
  const pdf = document.getElementById('pdf-download');
  const base = data.download_base || '/download/';
  pdf.hidden = !hasForm;
  pdf.href = base + 'form.pdf';
  pdf.textContent = data.example_only ? '下载示例 PDF ↓' : '下载填写后 PDF ↓';
  const links = document.getElementById('report-links');
  links.replaceChildren();
  const names = {'company_profile.json':'公司档案','analysis.json':'识别报告','filled.json':'已填报告','empty.json':'留空原因'};
  for (const [file,label] of Object.entries(names)) {
    if (data.example_only ? file === 'analysis.json' : !data.downloads.includes(file)) continue;
    const item = node('li'), link = node('a', label + ' ↓');
    link.href = base + file; link.download = ''; item.append(link); links.append(item);
  }
  const fileRows = document.getElementById('file-rows'); fileRows.replaceChildren();
  document.getElementById('file-results').hidden = !data.files;
  const types={formation_articles:'公司章程',filing_notice:'州登记通知',ein_notice:'税号证明',ssn_record:'身份信息记录',
    contact_record:'联系信息',passport:'护照',driver_license:'驾照',street_view:'街景',address_verification:'地址查验',
    portrait:'照片',other_text:'其他文字资料',other_pdf:'其他 PDF',other_image:'其他图片',unreadable_or_too_large:'无法读取或超限'};
  const methods={PDF_TEXT:'直接读文字',OCR:'本地 OCR',TXT:'文本读取',not_parsed:'未识别'};
  for (const file of data.files || []) {
    const tr = node('tr');
    const method=file.method.split('+').map(x=>methods[x]||x).join(' + ');
    tr.append(node('td',file.file),node('td',`${types[file.type]||file.type} · ${method}`),node('td',file.status === 'success' ? '成功' : '未成功读取'));
    fileRows.append(tr);
  }
  const missing = document.getElementById('missing-panel'), missingRows = document.getElementById('missing-rows');
  missingRows.replaceChildren(); missing.hidden = !data.missing?.length; missing.open = false;
  for (const item of data.missing || []) {
    const tr = node('tr'); tr.append(node('td',item.field_id),node('td',item.label),node('td',item.reason)); missingRows.append(tr);
  }
  document.getElementById('clear-result').hidden = data.example_only;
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
    status.textContent = `处理完成 · ${data.pages} 页可编辑示例 PDF · OCR 图片识别成功`;
  } catch {
    status.textContent = '示例暂时无法运行，请稍后重试。';
  } finally {
    button.disabled = false;
  }
});

async function initLocal() {
  try {
    const res = await fetch('/api/capabilities', {cache:'no-store'});
    const caps = await res.json();
    if(caps.cloud_test_upload){
      mode='cloud';
      document.getElementById('setup-panel').hidden=true;
      document.getElementById('mode-tag').textContent='在线测试上传';
      document.getElementById('intro').textContent='上传自己的测试 PDF 或 ZIP，自动 OCR、提取信息、生成档案与可编辑 PDF。';
      document.getElementById('privacy-note').replaceChildren(node('strong','线上测试专用'),node('span','文件会发往 Render 服务器，仅用于虚构或已脱敏且获准上传的资料；真实客户敏感资料请使用本机网页。'));
      document.getElementById('upload-shortcut').hidden=false;
      document.getElementById('upload-mode').textContent='服务器自动分析';
      document.getElementById('upload-heading').textContent='上传测试 PDF 或 ZIP';
      document.getElementById('upload-description').textContent='支持不同公司、不同布局的文档与压缩包。OCR 和文本识别后，只填写能够从资料确认的内容。';
      document.getElementById('selected-files').textContent='线上合计不超过 12 MB，单份文件不超过 8 MB，ZIP 展开后最多 20 份、合计 24 MB。';
      document.getElementById('template-hint').textContent='若上传资料包含同款空白表，会自动找到；也可以单独选择。没有模板时，使用内置 166 字段示例模板，非正式申请表。';
      document.getElementById('consent-wrap').hidden=false;
      document.getElementById('logout-button').hidden=false;
      status.textContent='先登录工作区，也可运行公开示例';
      showCloudLogin(!caps.authenticated);
      return;
    }
    if (!caps.local_upload || !caps.token) {
      status.textContent='上传入口需要一次服务器设置，请查看下方说明。';
      const messages={password_missing:'Render 服务没有收到访问密码配置。请到 Environment 添加 BOND_TEST_UPLOAD_PASSWORD（至少 16 位随机密码）并保存部署。完成后刷新本页即可登录上传。',password_too_short:'Render 访问密码不足 16 位，请更新 BOND_TEST_UPLOAD_PASSWORD 后保存部署。',origin_invalid:'Render 的站点地址配置不正确，请检查 BOND_TEST_UPLOAD_ORIGIN 是否为本服务的 HTTPS 地址。'};
      document.getElementById('setup-status').textContent=messages[caps.cloud_config_status]||'上传服务还未启用。请检查 Render 是否已部署最新提交。';
      document.getElementById('setup-help').hidden=false;document.getElementById('setup-dashboard').hidden=false;
      return;
    }
    mode='local';
    document.getElementById('setup-panel').hidden=true;
    localToken = caps.token;
    document.getElementById('mode-tag').textContent = '本机私密处理';
    document.getElementById('intro').textContent = '上传客户资料，自动识别公司信息并生成有依据的档案与申请草稿。';
    document.getElementById('privacy-note').replaceChildren(node('strong','仅在本机'),node('span','真实资料不会发送到 Render；请妥善下载结果并在使用完毕后清除。'));
    document.getElementById('upload-panel').hidden = false;
    document.getElementById('upload-shortcut').hidden=false;
    status.textContent = '也可直接运行虚构示例';
  } catch {document.getElementById('setup-status').textContent='暂时无法连接上传服务，请刷新页面或查看 Render 部署日志。';document.getElementById('setup-help').hidden=false;}
}

function showCloudLogin(required) {
  document.getElementById('login-panel').hidden=!required;
  document.getElementById('upload-panel').hidden=required;
}

document.getElementById('login-form').addEventListener('submit', async event=>{
  event.preventDefault(); if(mode!=='cloud')return;
  const input=document.getElementById('access-password'), loginStatus=document.getElementById('login-status'), loginButton=document.getElementById('login-button');
  loginButton.disabled=true; loginStatus.textContent='正在验证…';
  try{
    const res=await fetch('/api/test-login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:input.value}),cache:'no-store'});
    input.value=''; const data=await res.json(); if(!res.ok)throw Error(data.error||'登录失败');
    loginStatus.textContent=''; showCloudLogin(false);
  }catch(error){loginStatus.textContent=error.message||'登录失败。';}
  finally{loginButton.disabled=false;}
});

documentsInput.addEventListener('change', () => {
  const files = [...documentsInput.files];
  const bytes = files.reduce((total, f) => total + f.size, 0);
  document.getElementById('selected-files').textContent = `${files.length} 份资料，合计 ${(bytes / 1048576).toFixed(1)} MB。请确认文件所含信息允许本机分析。`;
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  if (mode==='demo'||(mode==='local'&&!localToken)) return;
  const files = [...documentsInput.files];
  const template = document.getElementById('template').files[0];
  if (!files.length) {uploadStatus.textContent = '请先选择资料。'; return;}
  if(mode==='cloud'&&!document.getElementById('test-consent').checked){uploadStatus.textContent='请先确认资料已脱敏且获准上云。';return;}
  if (files.length > (mode==='cloud'?20:30) || files.reduce((n,f)=>n+f.size,0) + (template?.size || 0) > (mode==='cloud'?11:39) * 1048576) {
    uploadStatus.textContent = '文件太多或合计大小超过限制，请分批上传。'; return;
  }
  const data = new FormData();
  for (const file of files) data.append('documents', file);
  if (template) data.append('template', template);
  data.append('role',document.getElementById('role').value);
  analyzeButton.disabled = button.disabled = true;
  result.hidden = true;
  uploadStatus.textContent = `正在${mode==='cloud'?'服务器':'本机'}识别和分析，请耐心等待（图片 OCR 可能需要几十秒）…`;
  try {
    const response = await fetch('/api/analyze',{method:'POST', headers:mode==='cloud'?{'X-Bond-Consent':'test-only'}:{'X-Bond-Token':localToken}, body:data, cache:'no-store'});
    if(mode==='cloud'&&response.status===401){showCloudLogin(true);document.getElementById('login-status').textContent='会话已到期，请重新登录。';throw Error('请重新登录。');}
    const info = await response.json();
    if (!response.ok) throw new Error(info.error || '分析失败，请重试。');
    show(info);
    uploadStatus.textContent = `分析完成 · ${info.successful}/${info.documents} 份资料 · ${info.elapsed_seconds} 秒。请下载需要保留的结果。`;
    result.scrollIntoView({behavior:'smooth',block:'start'});
  } catch(error) {uploadStatus.textContent = error.message || '本机服务不可用，请重新打开。';}
  finally {analyzeButton.disabled = button.disabled = false;}
});

document.getElementById('clear-result').addEventListener('click',async()=>{
  try {
    const res=await fetch('/api/clear',{method:'POST',headers:mode==='local'?{'X-Bond-Token':localToken}:{}});
    if(!res.ok) throw Error();
    result.hidden=true;
    for(const id of ['rows','file-rows','missing-rows','report-links']) document.getElementById(id).replaceChildren();
    form.reset();
    document.getElementById('selected-files').textContent='已清除，可以重新选择资料。';
    uploadStatus.textContent='本次分析结果已清除；已下载的文件由你自行保管。';
  } catch {uploadStatus.textContent='暂时无法清除，请关闭本机服务。';}
});

document.getElementById('logout-button').addEventListener('click',async()=>{
  try{const res=await fetch('/api/test-logout',{method:'POST'});if(!res.ok)throw Error();result.hidden=true;form.reset();for(const id of ['rows','file-rows','missing-rows','report-links'])document.getElementById(id).replaceChildren();uploadStatus.textContent='';showCloudLogin(true);}
  catch{uploadStatus.textContent='退出失败，请刷新页面。';}
});

initLocal();
