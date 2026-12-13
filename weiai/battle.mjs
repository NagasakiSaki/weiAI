// One immutable pack per process. Each line creates fresh, independent battles.
import { createInterface } from 'node:readline';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const [, , folder, tables] = process.argv;
const moduleURL = name => pathToFileURL(path.join(process.cwd(), 'server', name)).href;
const { setData } = await import(moduleURL('data.js'));
const data = {};
for (const table of JSON.parse(tables)) {
    data[table] = JSON.parse(fs.readFileSync(path.join(folder, table + '.json'), 'utf8'));
}
const version = data.config.version?.id ?? data.config.season;
setData(data);
const { setSimData } = await import(moduleURL('sim/simdata.js'));
setSimData(data);
const { Battle } = await import(moduleURL('sim/Battle.js'));

function run(spec) {
    if (version !== spec.version || !data.stages[spec.stageId]) throw Error('Battle pack mismatch');
    const battle = new Battle({ ...spec, data, content: 'full', recordEvents: false, quiet: true });
    while (!battle.finished && battle.time < 65) battle.step();
    if (!battle.finished) throw Error('Battle exceeded the time limit');
    const result = battle.result();
    if (result.errors) throw Error('Battle engine errors: ' + result.errors);
    return result;
}
for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
    const results = JSON.parse(line).specs.map(run);
    process.stdout.write(JSON.stringify(results) + '\n');
}
