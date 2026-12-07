'use strict';

const { COMMERCIAL_TYPE, run } = require('./probe.cjs');

async function collect(from, to) {
  const batches = [];
  for (const type of Object.values(COMMERCIAL_TYPE)) {
    batches.push(await run(from, to, type));
  }
  return batches;
}

collect(process.argv[2], process.argv[3])
  .then(batches => process.stdout.write(JSON.stringify(batches)))
  .catch(error => { console.error(error.message); process.exitCode = 1; });
