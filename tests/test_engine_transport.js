const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const source = fs.readFileSync(require('path').join(__dirname, '..', 'src', 'extension', 'content.js'), 'utf8');
// Start at the context guards: the slice below the old start now calls them.
const a = source.indexOf('  function hasExtensionContext(');
const b = source.indexOf('  function clearPendingNavigationRetry(', a);
const fn = source.slice(a, b);
async function test() {
  for (const response of [
    {status: 0, ok: false, engineOffline: true, error: 'Connection refused'},
    {status: 0, ok: false, error: 'Network blocked'}
  ]) {
    const context = vm.createContext({setTimeout, clearTimeout, chrome: {runtime: {
      sendMessage: (_message, callback) => callback(response)
    }}});
    vm.runInContext(fn, context);
    await assert.rejects(context.engineFetchViaBackground('/ping'), {name: 'TypeError'});
  }
  const context = vm.createContext({setTimeout, clearTimeout, chrome: {runtime: {
    sendMessage: (_message, callback) => callback({status: 400, ok: false,
      contentType: 'application/json', body: JSON.stringify({detail: 'Extractor failed'})})
  }}});
  vm.runInContext(fn, context);
  const response = await context.engineFetchViaBackground('/stream/abcdefghijk');
  assert.equal(response.status, 400);
  assert.equal((await response.json()).detail, 'Extractor failed');
  console.log('PASS: offline, blocked-network and server-error routing');
}
test().catch(error => {console.error(error); process.exitCode = 1;});
