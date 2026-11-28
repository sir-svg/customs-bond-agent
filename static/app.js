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
  document.getElementById('ocr-original').href=base+'ocr-example.png';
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
    tr.append(node('td',file.file),node('td',`${types[file.type]||file.type} · ${file.ocr_engine||method}`),node('td',file.status === 'success' ? '成功' : '未成功读取'));
    fileRows.append(tr);
  }
  const missing = document.getElementById('missing-panel'), missingRows = document.getElementById('missing-rows');
  missingRows.replaceChildren(); missing.hidden = !data.missing?.length; missing.open = false;
  for (const item of data.missing || []) {
    const tr = node('tr'); tr.append(node('td',item.field_id),node('td',item.label),node('td',item.reason)); missingRows.append(tr);
  }
  document.getElementById('clear-result').hidden = data.example_only&&!data.protected_demo;
  result.hidden = false;
}

button.addEventListener('click', async () => {
  button.disabled = true;
  status.textContent = '正在处理虚构资料…';
  try {
    const response = await fetch('/api/demo', { cache: 'no-store' });
    if (!response.ok) throw new Error('demo unavailable');
    const data = await readServiceJson(response);
    show(data);
    status.textContent = `处理完成 · ${data.pages} 页可编辑示例 PDF（公开示例不调用付费 OCR）`;
  } catch {
    status.textContent = '示例暂时无法运行，请稍后重试。';
  } finally {
    button.disabled = false;
  }
});

async function initLocal() {
  try {
    const res = await fetch('/api/capabilities', {cache:'no-store'});
    const caps = await readServiceJson(res);
    document.getElementById('deployment-version').textContent=' · 部署版本 '+(caps.deployment_version||'未知');
    if(caps.cloud_test_upload){
      mode='cloud';
      document.getElementById('setup-panel').hidden=true;
      document.getElementById('mode-tag').textContent='受保护的在线上传';
      document.getElementById('intro').textContent='上传客户资料 ZIP，自动 OCR、提取信息、生成档案与原版可编辑 PDF。';
      const privacyText=node('span','文件会发往 Render，图片和扫描页还会发往 DeepSeek OCR。默认拦截敏感资料；取得资料所有人授权后可关闭。也可以启动本机程序，');
      const localLink=node('a','打开本机上传网页');localLink.href='http://127.0.0.1:8000/';privacyText.append(localLink,'。');
      document.getElementById('privacy-note').replaceChildren(node('strong','授权上传'),privacyText);
      document.getElementById('upload-shortcut').hidden=false;
      document.getElementById('upload-mode').textContent='服务器自动分析';
      document.getElementById('upload-heading').textContent='上传客户资料 ZIP';
      document.getElementById('upload-description').textContent='只需上传一个 ZIP。系统读取压缩包里的 PDF、图片和 TXT，然后使用固定原版申请表输出结果。';
      document.getElementById('selected-files').textContent='线上合计不超过 12 MB，单份文件不超过 8 MB，ZIP 展开后最多 20 份、合计 24 MB。';
      document.getElementById('consent-wrap').hidden=false;
      document.getElementById('screening-wrap').hidden=false;
      updateConsentMode();
      document.getElementById('ocr-provider-panel').hidden=false;
      document.getElementById('ocr-provider-status').textContent=caps.commercial_ocr_configured?'已填写 DeepSeek API Key（尚未验证）。先点击检查 API Key，再测试 OCR。普通文字 PDF 不消耗 OCR 调用。':'尚未设置 DEEPSEEK_API_KEY。请从 Render 的 Environment 添加你的密钥后部署；文字 PDF 仍可直接分析。';
      document.getElementById('ocr-test-panel').hidden=false;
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
    document.getElementById('upload-description').textContent = '选择一个客户 ZIP，文件只发送到本机服务。系统自动识别并使用内置原版 PDF 模板。';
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

function updateConsentMode(){
  const screening=document.getElementById('sensitive-screening').checked;
  document.getElementById('screening-hint').textContent=screening?'开启时会拦截疑似敏感身份和证件信息。':'关闭后，不再因为敏感信息拒绝解析；文件会发送至 Render，图片及扫描页会发送至 DeepSeek。';
  document.getElementById('consent-text').textContent=screening?'我确认所有文件均为虚构或已脱敏且获准传到 Render 及 DeepSeek；图片或扫描页可能产生 OCR 费用。':'我确认资料所有人已明确授权本次向 Render 和 DeepSeek 发送及处理包含敏感信息的资料；我了解商业 OCR 可能产生费用。';
  document.getElementById('test-consent').checked=false;
  if(documentsInput.files.length){
    const size=(documentsInput.files[0].size/1048576).toFixed(1);
    document.getElementById('selected-files').textContent=`已选择 1 份 ZIP，${size} MB。${screening?'已开启敏感信息拦截。':'敏感信息拦截已关闭，请确认本次上传授权。'}`;
  }
}
document.getElementById('sensitive-screening').addEventListener('change',updateConsentMode);

async function waitForCloudJob(label) {
  for(let i=0;i<360;i++){
    await new Promise(resolve=>setTimeout(resolve,3000));
    const res=await fetch('/api/job',{cache:'no-store'});
    if(res.status===401){showCloudLogin(true);throw Error('会话已过期，请重新登录。');}
    const job=await readServiceJson(res);
    if(!res.ok)throw Error(job.error||'无法获取分析进度。');
    if(job.status==='done')return job.result;
    if(job.status==='failed')throw Error(job.error||'分析失败。');
    label.textContent=`商业 OCR / 资料分析正在后台处理… 已等待 ${3*(i+1)} 秒（请勿重复提交）`;
  }
  throw Error('等待时间较长，请检查服务状态；不要重复提交正在识别的文件。');
}

document.getElementById('ocr-auth-button').addEventListener('click',async()=>{
  const check=document.getElementById('ocr-auth-button'),label=document.getElementById('ocr-test-status');
  check.disabled=true;label.textContent='正在检查 DeepSeek 官方密钥（不发送文件）…';
  try{
    const response=await fetch('/api/ocr-auth-check',{method:'POST',cache:'no-store'});
    const data=await readServiceJson(response);if(!response.ok)throw Error(data.error||'密钥检查失败。');
    label.textContent=data.message;
  }catch(e){label.textContent=e.message||'密钥检查失败。';}
  finally{check.disabled=false;}
});

document.getElementById('ocr-test-button').addEventListener('click',async()=>{
  const testButton=document.getElementById('ocr-test-button'),label=document.getElementById('ocr-test-status');
  testButton.disabled=analyzeButton.disabled=button.disabled=true;label.textContent='正在发送一张虚构图片给 DeepSeek…';
  try{
    const res=await fetch('/api/ocr-test',{method:'POST',headers:{'X-Bond-Consent':'synthetic-ocr','X-Bond-Async':'1'}});
    let info=await readServiceJson(res);if(!res.ok)throw Error(info.error||'商业 OCR 测试失败。');
    if(res.status===202)info=await waitForCloudJob(label);
    show(info);label.textContent='DeepSeek OCR 识别成功。';result.scrollIntoView({behavior:'smooth'});
  }catch(error){label.textContent=error.message||'商业 OCR 测试失败。';}
  finally{testButton.disabled=analyzeButton.disabled=button.disabled=false;}
});

document.getElementById('login-form').addEventListener('submit', async event=>{
  event.preventDefault(); if(mode!=='cloud')return;
  const input=document.getElementById('access-password'), loginStatus=document.getElementById('login-status'), loginButton=document.getElementById('login-button');
  loginButton.disabled=true; loginStatus.textContent='正在验证…';
  try{
    const res=await fetch('/api/test-login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:input.value}),cache:'no-store'});
    input.value=''; const data=await readServiceJson(res); if(!res.ok)throw Error(data.error||'登录失败');
    loginStatus.textContent=''; showCloudLogin(false);
  }catch(error){loginStatus.textContent=error.message||'登录失败。';}
  finally{loginButton.disabled=false;}
});

documentsInput.addEventListener('change', () => {
  const files = [...documentsInput.files];
  const bytes = files.reduce((total, f) => total + f.size, 0);
  const screening=document.getElementById('sensitive-screening').checked;
  document.getElementById('selected-files').textContent = `${files.length} 份资料，合计 ${(bytes / 1048576).toFixed(1)} MB。${mode==='cloud'?(screening?'已开启敏感信息拦截。':'已关闭敏感信息拦截，请确认本次上传授权。'):'真实资料仅在本机分析。'}`;
  if(mode==='cloud')document.getElementById('test-consent').checked=false;
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  if (mode==='demo'||(mode==='local'&&!localToken)) return;
  const files = [...documentsInput.files];
  if (files.length!==1 || !files[0].name.toLowerCase().endsWith('.zip')) {uploadStatus.textContent = '请选择一个 ZIP 压缩包。'; return;}
  const screenSensitive=document.getElementById('sensitive-screening').checked;
  if(mode==='cloud'&&!document.getElementById('test-consent').checked){uploadStatus.textContent=screenSensitive?'请先确认资料已脱敏且获准发送至 Render 与 DeepSeek。':'请先确认已取得资料所有人授权。';return;}
  if (files[0].size > (mode==='cloud'?11:39) * 1048576) {
    uploadStatus.textContent = '文件太多或合计大小超过限制，请分批上传。'; return;
  }
  analyzeButton.disabled = button.disabled = true;
  result.hidden = true;
  try {
    if(mode==='cloud'){
      uploadStatus.textContent='正在本机检查 ZIP 文件目录，尚未上传…';
      await checkTestZip(files[0],screenSensitive);
    }
    const data = new FormData();
    for (const file of files) data.append('documents', file);
    data.append('role',document.getElementById('role').value);
    uploadStatus.textContent = `正在${mode==='cloud'?'服务器':'本机'}识别和分析，请耐心等待（图片 OCR 可能需要几十秒）…`;
    const response = await fetch('/api/analyze',{method:'POST', headers:mode==='cloud'?{'X-Bond-Consent':screenSensitive?'test-only':'authorized-sensitive','X-Bond-Sensitive-Screening':screenSensitive?'on':'off','X-Bond-Async':'1'}:{'X-Bond-Token':localToken}, body:data, cache:'no-store'});
    if(mode==='cloud'&&response.status===401){showCloudLogin(true);document.getElementById('login-status').textContent='会话已到期，请重新登录。';throw Error('请重新登录。');}
    let info = await readServiceJson(response);
    if (!response.ok) throw new Error(info.error || '分析失败，请重试。');
    if(response.status===202)info=await waitForCloudJob(uploadStatus);
    show(info);
    uploadStatus.textContent = `分析完成 · ${info.successful}/${info.documents} 份资料 · ${info.elapsed_seconds} 秒。请下载需要保留的结果。`;
    result.scrollIntoView({behavior:'smooth',block:'start'});
  } catch(error) {uploadStatus.textContent = error instanceof TypeError?'网络连接中断或服务暂不可用，请检查服务状态；真实资料请使用本机版本。':error.message || '服务不可用，请重新打开。';}
  finally {analyzeButton.disabled = button.disabled = false;}
});

document.getElementById('clear-result').addEventListener('click',async()=>{
  try {
    const res=await fetch('/api/clear',{method:'POST',headers:mode==='local'?{'X-Bond-Token':localToken}:{}});
    if(!res.ok) throw Error();
    result.hidden=true;
    for(const id of ['rows','file-rows','missing-rows','report-links']) document.getElementById(id).replaceChildren();
    form.reset();
    if(mode==='cloud')updateConsentMode();
    document.getElementById('selected-files').textContent='已清除，可以重新选择资料。';
    uploadStatus.textContent='本次分析结果已清除；已下载的文件由你自行保管。';
  } catch {uploadStatus.textContent='暂时无法清除，请关闭本机服务。';}
});

document.getElementById('logout-button').addEventListener('click',async()=>{
  try{const res=await fetch('/api/test-logout',{method:'POST'});if(!res.ok)throw Error();result.hidden=true;form.reset();updateConsentMode();for(const id of ['rows','file-rows','missing-rows','report-links'])document.getElementById(id).replaceChildren();uploadStatus.textContent='';showCloudLogin(true);}
  catch{uploadStatus.textContent='退出失败，请刷新页面。';}
});

initLocal();
