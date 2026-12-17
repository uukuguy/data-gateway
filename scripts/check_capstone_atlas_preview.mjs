// Replay the client projection locally. No model calls or persistent observations.
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

const [modulePath, cwd] = process.argv.slice(2);
const {boundToolResult} = await import(pathToFileURL(modulePath));
const raw = JSON.parse(readFileSync(0, 'utf8'));
const body = JSON.stringify({content: [], structuredContent: raw});
const budgets = [24000, 6000];
for (const maxChars of budgets) {
  const result = await boundToolResult({content: [{type: 'text', text: body}]}, {
    cwd, toolName: 'data_gateway_discover_national_bus', callId: 'components',
    maxChars, retain: true, projectStructured: true,
  });
  const envelope = JSON.parse(result.content[0].text);
  const visible = envelope.preview_truncated ? envelope.preview : envelope;
  assert.equal(visible.status, 'partial');
  assert.deepEqual(visible.data.business_resolution_summary.items,
                   raw.data.business_resolution_summary.items);
  assert.deepEqual(visible.provenance.next_actions[0].arguments, raw.provenance.next_actions[0].arguments);
}
console.log(JSON.stringify({budgets, chars: JSON.stringify(raw).length}));
