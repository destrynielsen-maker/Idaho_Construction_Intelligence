'use strict';

const { COMMERCIAL_TYPE, run } = require('./probe.cjs');

async function readCategory(from, to, type) {
  try {
    return await run(from, to, type);
  } catch (error) {
    if (error.name !== 'TimeoutError' && error.message !== 'no case details verified') throw error;
    // A fresh ordinary guest session is a bounded retry after a slow page or detail load.
    return run(from, to, type);
  }
}

async function collect(from, to) {
  const batches = [];
  for (const type of Object.values(COMMERCIAL_TYPE)) {
    try {
      batches.push(await readCategory(from, to, type));
    } catch (error) {
      const reason = /access restricted|verification gate/.test(error.message) ? 'public access restricted'
        : error.name === 'TimeoutError' ? 'public browser timeout' : 'public results did not reconcile';
      throw Error(type + ': ' + reason);
    }
  }
  return batches;
}

collect(process.argv[2], process.argv[3])
  .then(batches => process.stdout.write(JSON.stringify(batches)))
  .catch(error => { console.error(error.message); process.exitCode = 1; });
