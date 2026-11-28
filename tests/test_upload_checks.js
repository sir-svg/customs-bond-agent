const {test} = require('node:test');
const assert = require('node:assert/strict');
const {checkTestZip,readServiceJson} = require('../static/upload_checks.js');

function zipDirectory(names) {
  const list=[];
  for(const n of names){
    const name=Buffer.from(n,'utf8'),header=Buffer.alloc(46);
    header.writeUInt32LE(0x02014b50,0);header.writeUInt16LE(name.length,28);
    list.push(header,name);
  }
  const directory=Buffer.concat(list), end=Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50,0);end.writeUInt16LE(names.length,8);end.writeUInt16LE(names.length,10);end.writeUInt32LE(directory.length,12);
  return new Blob([directory,end]);
}

test('benign archive and ignored Mac metadata pass preflight',async()=>{
  await checkTestZip(zipDirectory(['business-profile.pdf','example-picture.png','__MACOSX/._passport.jpg']));
});
test('identity filenames block network upload before OCR',async()=>{
  await assert.rejects(checkTestZip(zipDirectory(['business-profile.pdf','identity/护照.jpg'])),/未发送/);
  await assert.rejects(checkTestZip(zipDirectory(['SSN-record.txt'])),/未发送/);
});
test('authorized mode disables only sensitive-name screening',async()=>{
  await checkTestZip(zipDirectory(['profile.pdf','identity/护照.jpg','SSN-record.txt']),false);
  await assert.rejects(checkTestZip(new Blob(['not a zip']),false),/不完整/);
});
test('malformed ZIP is reported clearly',async()=>{
  await assert.rejects(checkTestZip(new Blob(['not a zip'])),/不完整/);
});
test('empty 502 or malformed response becomes a helpful error',async()=>{
  await assert.rejects(readServiceJson(new Response('',{status:502})),/HTTP 502/);
  await assert.rejects(readServiceJson(new Response('<html>proxy error</html>',{status:503})),/HTTP 503/);
  assert.deepEqual(await readServiceJson(new Response('{"error":"test"}',{status:400})),{error:'test'});
});
