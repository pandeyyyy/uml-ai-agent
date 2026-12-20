// Long-running process: reads one JSON per line {id, code}, replies {id, valid, error?}
import { JSDOM } from 'jsdom';
import readline from 'node:readline';
const dom = new JSDOM('<!DOCTYPE html><body></body>');
globalThis.window = dom.window;
globalThis.document = dom.window.document;
const mermaid = (await import('mermaid')).default;
mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' });
const out = o => process.stdout.write(JSON.stringify(o) + '\n');
out({ ready: true });
const rl = readline.createInterface({ input: process.stdin });
for await (const line of rl) {
  let id = null;
  try {
    const m = JSON.parse(line); id = m.id;
    await mermaid.parse(m.code);
    out({ id, valid: true });
  } catch (e) {
    out({ id, valid: false, error: String(e.message || e).slice(0, 500) });
  }
}
