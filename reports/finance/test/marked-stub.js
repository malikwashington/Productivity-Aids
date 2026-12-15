// Loaded first by the tests (require, or `node -r` for the CLI). When `marked` is installed it is used as is.
// When it is not, `require('marked')` gets a pass-through: marked copies raw HTML blocks and inline tags into
// its output unchanged, so passing everything through is the hardest case for the sanitiser.
const Module = require('node:module');
const path = require('node:path');

let installed = true;
try {
  require.resolve('marked', {paths: [path.resolve(__dirname, '..')]});
} catch {
  installed = false;
}

if (!installed) {
  const resolve = Module._resolveFilename;
  Module._resolveFilename = function (request, ...rest) {
    return request === 'marked' ? __filename : resolve.call(this, request, ...rest);
  };
}

module.exports = {parse: (s) => String(s), parseInline: (s) => String(s), stub: !installed};
