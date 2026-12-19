// One place for test paths: the repo moved sources into folders, and tests
// should not guess from __dirname where a file lives.
const path = require('path');

const root = path.join(__dirname, '..');
module.exports = {
  root,
  extension: path.join(root, 'src', 'extension'),
  engine: path.join(root, 'src', 'engine'),
  linux: path.join(root, 'launchers', 'linux'),
  windows: path.join(root, 'launchers', 'windows'),
  docs: path.join(root, 'docs'),
};
