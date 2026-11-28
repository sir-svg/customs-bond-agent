'use strict';

// Inspect only the ZIP directory metadata on the device; no upload or extraction.
async function checkTestZip(file, screenSensitive=true) {
  const maxTail = 65557;
  if (file.size < 22) throw new Error('ZIP 文件不完整，请重新选择。');
  const tail = await file.slice(Math.max(0,file.size-maxTail)).arrayBuffer();
  const view = new DataView(tail);
  let end=-1;
  for(let i=view.byteLength-22;i>=0;i--){
    if(view.getUint32(i,true)===0x06054b50 && i+22+view.getUint16(i+20,true)===view.byteLength){end=i;break;}
  }
  if(end<0)throw new Error('找不到完整的 ZIP 文件目录，请重新压缩后重试。');
  const count=view.getUint16(end+10,true), length=view.getUint32(end+12,true), offset=view.getUint32(end+16,true);
  if(view.getUint16(end+4,true)!==0 || view.getUint16(end+6,true)!==0 || count>250 || length>1_048_576 || offset+length>file.size){
    throw new Error('此 ZIP 结构过大或不受支持，请在本机处理或重新压缩。');
  }
  const raw=await file.slice(offset,offset+length).arrayBuffer(), dir=new DataView(raw);
  const utf8=new TextDecoder('utf-8');
  const forbidden=/(ssn|social[ _-]*security|passport|driver[ _-]*(?:license|licence)?|id[ _-]*card|password|身份证|身份信息|证件|护照|驾照|密码|法人照片|portrait)/i;
  let pos=0;
  for(let i=0;i<count;i++){
    if(pos+46>dir.byteLength||dir.getUint32(pos,true)!==0x02014b50)throw new Error('ZIP 文件目录不完整，请重新压缩。');
    const flags=dir.getUint16(pos+8,true),nameBytes=dir.getUint16(pos+28,true),extra=dir.getUint16(pos+30,true),comment=dir.getUint16(pos+32,true);
    const next=pos+46+nameBytes+extra+comment;
    if(next>dir.byteLength)throw new Error('ZIP 文件目录不完整，请重新压缩。');
    const bytes=new Uint8Array(raw,pos+46,nameBytes);
    let name=utf8.decode(bytes).replaceAll('\\','/');
    if(name.includes('\uFFFD')){try{name=new TextDecoder('gb18030').decode(bytes).replaceAll('\\','/');}catch{}}
    pos=next;
    const parts=name.split('/');
    if(name.endsWith('/')||parts.some(p=>p==='__MACOSX'||p==='.DS_Store'||p.startsWith('._')))continue;
    if(flags&1)throw new Error('线上不支持加密 ZIP，请在本机处理。');
    if(screenSensitive&&forbidden.test(parts.at(-1)||''))throw new Error('ZIP 内可能含有证件或敏感身份资料。文件未发送。请使用本机分析，或在取得授权后关闭敏感信息拦截并重新确认。');
  }
}

async function readServiceJson(response) {
  let data;
  try { const text=await response.text(); data=JSON.parse(text); }
  catch { throw new Error(`服务器没有返回完整分析结果（HTTP ${response.status}）。可能正在启动、处理超时或资源不足，请查看 Render 日志；真实资料请改用本机。`); }
  if(!data || typeof data!=='object')throw new Error('服务器返回的结果格式无效，请稍后再试。');
  return data;
}

if(typeof module!=='undefined')module.exports={checkTestZip,readServiceJson};
