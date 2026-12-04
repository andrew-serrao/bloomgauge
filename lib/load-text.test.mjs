// Load as text, one rule on both sides (the 1.63 consistency audit): the Overview's pressureText
// and the Mac's capacity_feed.load (Rules page and Manager sentences) read the same cases.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});
const { pressureText } = await import('./pay-zones.ts');
const { loadText } = await import('./manager-defaults.ts');
const cases = JSON.parse(
  fs.readFileSync(new URL('../native/load_text_cases.json', import.meta.url), 'utf8'),
).cases;

test('pressureText and the Manager defaults page write every shared case the same', () => {
  for (const [value, text] of cases) {
    assert.equal(pressureText(value), text, `pressureText(${value})`);
    assert.equal(loadText(value), text, `loadText(${value})`);
  }
  assert.equal(loadText(null), '—');
});
