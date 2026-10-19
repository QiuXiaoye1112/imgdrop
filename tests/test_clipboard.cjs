// Run with: node --test tests/test_clipboard.cjs
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../web/js/app.js'), 'utf8');
function setup(clipboard, legacy = false) {
  const nodes = new Map();
  const element = () => ({ value:'',style:{},classList:{toggle(){},add(){},remove(){}},setAttribute(){},focus(){},select(){},remove(){} });
  let legacyAttempts = 0;
  const document = {
    activeElement:element(),getSelection:()=>null,body:{append(){}},
    getElementById(id) { if (!nodes.has(id)) nodes.set(id, element()); return nodes.get(id); },
    createElement:element,execCommand(){ legacyAttempts++; return legacy; },
  };
  const context = vm.createContext({document,navigator:{clipboard,userActivation:{isActive:true}},
    ClipboardItem:class { constructor(data){this.data=data;} }, Blob, URL, location:{origin:'https://img.example'},
    setTimeout:()=>0,clearTimeout(){} });
  vm.runInContext(source.slice(0,source.indexOf('function historyFolderFromRoute')),context);
  return { context,nodes,run:code=>vm.runInContext(code,context),legacyAttempts:()=>legacyAttempts };
}
test('starts deferred clipboard write during the gesture and supplies Markdown after upload',async()=>{
  let blobPromise;
  const env=setup({write(items){blobPromise=items[0].data['text/plain'];return blobPromise.then(()=>{});}});
  env.run('globalThis.pending=beginAutoCopy("markdown")');
  assert.ok(blobPromise);
  await env.run('finishAutoCopy(pending,[{url:"https://img.example/a.png"},{url:"https://img.example/b.png"}],"markdown")');
  assert.equal(await (await blobPromise).text(),'![图片](https://img.example/a.png)\n![图片](https://img.example/b.png)');
  assert.match(env.nodes.get('batchCopyMessage').textContent,/已复制/);
});
test('disabled automatic copying never starts a write',()=>{
  const env=setup({write(){throw new Error('must not write');}});
  assert.equal(env.run('beginAutoCopy("off")'),null);
});
test('a rejected modern clipboard API also tries legacy copying',async()=>{
  const env=setup({writeText(){return Promise.reject(new Error('denied'));}},true);
  assert.equal(await env.run('copyValue("text","链接",false)'),true);
  assert.equal(env.legacyAttempts(),1);
});
test('HTTP-compatible path works without the modern API',async()=>{
  const env=setup(undefined,true);
  assert.equal(await env.run('copyValue("text","链接",false)'),true);
});
test('blocked automatic copy retains the whole batch for manual retry',async()=>{
  const env=setup({write(){return Promise.reject(new Error('denied'));},writeText(){return Promise.reject(new Error('denied'));}});
  await env.run('finishAutoCopy(beginAutoCopy("html"),[{url:"https://img.example/a.png"},{url:"https://img.example/b.png"}],"html")');
  assert.equal(env.nodes.get('batchCopyText').value,'<img src="https://img.example/a.png" alt="图片">\n<img src="https://img.example/b.png" alt="图片">');
  assert.match(env.nodes.get('batchCopyMessage').textContent,/浏览器限制/);
});
test('canceling a failed upload rejects pending data without copying empty text',async()=>{
  let blobPromise;
  const env=setup({write(items){blobPromise=items[0].data['text/plain'];return blobPromise.then(()=>{});}});
  env.run('globalThis.pending=beginAutoCopy("direct");pending.cancel()');
  await assert.rejects(blobPromise,/上传未完成/);
  assert.equal(await env.run('pending.result'),false);
});
test('does not reserve a clipboard write when activation has expired',()=>{
  const env=setup({write(){throw new Error('must not write');}});
  env.run('navigator.userActivation.isActive=false');
  assert.equal(env.run('beginAutoCopy("markdown")'),null);
});
