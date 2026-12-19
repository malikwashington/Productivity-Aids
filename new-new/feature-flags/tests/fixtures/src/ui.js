const { Flags } = require('./flags.js');
const ff = Flags.load('flags.json', 'prod');
if (ff.enabled("new-chekout", userId)) { render(); }   // typo on purpose: undefined flag
