// Command line: --help and a --theme with no file.
// The same file is in ../../finance/test and ../../root-cause/test: it tests the generator beside it.
const assert = require('node:assert/strict');
const {spawnSync} = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const DIR = path.resolve(__dirname, '..');
const run = (args, cwd) => spawnSync(process.execPath,
  ['-r', path.join(__dirname, 'marked-stub.js'), path.join(DIR, 'rca-report-generator.js'), ...args],
  {cwd, encoding: 'utf8'});

test('--help prints the usage and exits 0', () => {
  const r = run(['--help']);
  assert.equal(r.status, 0, r.stderr);
  assert.match(r.stdout, /Usage:/);
});

test('--theme without a file is an argument error, not the default theme', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rca-cli-'));
  try {
    fs.writeFileSync(path.join(dir, 'model.json'), JSON.stringify({workspace: {toolName: 'T'}}));
    const r = run(['model.json', 'out.html', '--theme'], dir);
    assert.equal(r.status, 1, r.stdout);
    assert.match(r.stderr, /--theme needs a file/);
    assert.equal(fs.existsSync(path.join(dir, 'out.html')), false);
  } finally {
    fs.rmSync(dir, {recursive: true, force: true});
  }
});

test('a normal run still writes the report', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rca-cli-'));
  try {
    fs.writeFileSync(path.join(dir, 'model.json'), JSON.stringify({workspace: {toolName: 'T'}}));
    const r = run(['model.json', 'out.html'], dir);
    assert.equal(r.status, 0, r.stderr);
    assert.ok(fs.existsSync(path.join(dir, 'out.html')));
  } finally {
    fs.rmSync(dir, {recursive: true, force: true});
  }
});
