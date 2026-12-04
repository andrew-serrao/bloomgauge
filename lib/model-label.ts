// One display name per model everywhere (glossary, Andrew Oct 6: "one name per number"; the same
// goes for models). Darkbloom's catalog name when the app has seen it ("Qwen 3.8 27B"; the
// Python side writes the same names, native/serving_health.label), else a name made from the id:
// gemma-4-26b-qat-4bit → Gemma 4 26B, gpt-oss-20b → GPT-OSS 20B. Quantization is dropped, and so
// is an org prefix (EigenLabs/…). The size always stays, so Qwen 3.5 9B and Qwen 3.5 35B A3B
// never read as one model, and the family word is spelled one way (modelName: Rules and the
// phone showed "Qwen 3.5" and "Qwen3.5", Oct 6).
const UPPER = new Set(['gpt', 'oss', 'vl', 'mtp', 'moe', 'it', 'glm']);
const QUANT_TAIL = /-(qat-)?\d+bit$|-mx?fp\d+$|-(bf|fp)16$/i;
/** A quantization word inside an id ("Qwen3.8-27B-4bit-mtp"): left out like the tail one. */
const QUANT_WORD = /^(qat|\d+bit|mx?fp\d+|bf16|fp16)$/i;

/** The family word spaced from its version, the one spelling for every name of a family:
 * "Qwen3.5 35B A3B" → "Qwen 3.5 35B A3B", as the catalog writes "Qwen 3.5 9B" (Oct 6: the
 * phone showed both for one family). Only a first word of letters then a version number
 * changes; "Gemma 3n", "GPT-OSS 20B" and "MiMo-V2.6" stay. Every label goes through it:
 * idLabel, the catalog names rememberModelNames keeps, and the screens that print a
 * response's catalog name (native/serving_health.label does the same on the Python side). */
export function modelName(name: string) {
  return name.replace(/^([A-Za-z]{2,})(\d+(?:\.\d+)?)(?=\s|$)/, '$1 $2');
}

/** The name made from the id alone (no catalog). */
export function idLabel(id: string) {
  const parts = id
    .slice(id.lastIndexOf('/') + 1)
    .replace(QUANT_TAIL, '')
    .split('-')
    .filter((p) => p && !QUANT_WORD.test(p));
  const words = parts.map((p) =>
    UPPER.has(p.toLowerCase())
      ? p.toUpperCase()
      : /^\d+(\.\d+)?[bm]$|^a\d+b$|^e\d+b$/i.test(p)
        ? p.toUpperCase()
        : p.charAt(0).toUpperCase() + p.slice(1),
  );
  // Joined brand words keep a hyphen: GPT-OSS.
  return modelName(words.join(' ').replace(/^GPT OSS\b/, 'GPT-OSS')) || id;
}

// Darkbloom's catalog names, as responses bring them (optimizer views, Rules, Model controls).
const catalog = new Map<string, string>();
const NAME_MAX = 80;

/** Remember Darkbloom's display names ({id: name}, or [{id, name}]) so every screen uses them.
 * Blank, odd or overlong names are ignored; a later name for an id replaces the earlier one. */
export function rememberModelNames(
  names:
    | Record<string, unknown>
    | readonly { id?: unknown; name?: unknown }[]
    | null
    | undefined,
) {
  if (!names || typeof names !== 'object') return;
  const pairs: [unknown, unknown][] = Array.isArray(names)
    ? names.map((m) => [m?.id, m?.name])
    : Object.entries(names);
  for (const [id, name] of pairs)
    if (typeof id === 'string' && id && typeof name === 'string') {
      const clean = name.trim();
      // A backend without the catalog sends the id itself (or another id) as the name.
      const idLike = clean === id || (!/\s/.test(clean) && /[-/]/.test(clean));
      if (clean && !idLike && clean.length <= NAME_MAX)
        catalog.set(id, modelName(clean));
    }
}

/** The model ids whose catalog names the app has seen (for labelIds). */
export function knownModelIds(): string[] {
  return [...catalog.keys()];
}

/** Tests only: forget the remembered catalog names. */
export function forgetModelNames() {
  catalog.clear();
}

/** The model's one display name: the catalog's when known, else idLabel. */
export function modelLabel(id: string) {
  return catalog.get(id) ?? idLabel(id);
}

/** Every model id in a text replaced by its display name: Python sentences and event lines that
 * still carry raw ids ("Holding home model gemma-4-26b-qat-4bit", "Loading qwen3.6-…-mxfp8").
 * Only `ids` are replaced (longest first), only id-like ones (a hyphen, slash or digit, 6+
 * characters), and only whole: "gemma-4-26b" never eats the start of "gemma-4-26b-8bit". */
export function labelIds(
  text: string,
  ids: Iterable<string | null | undefined>,
  label: (id: string) => string = modelLabel,
): string {
  const known = [...new Set(ids)]
    .filter(
      (id): id is string =>
        !!id && id.length >= 6 && /[-/\d]/.test(id) && label(id) !== id,
    )
    .sort((a, b) => b.length - a.length);
  let out = text;
  for (const id of known) {
    const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    // No lookbehind (older iPhone Safari): the character before is captured and kept.
    out = out.replace(
      new RegExp(`(^|[^\\w./-])${escaped}(?![\\w-]|\\.\\w)`, 'g'),
      (_, before: string) => before + label(id),
    );
  }
  return out;
}

/** The quantization a model id names: -qat-4bit → QAT 4-bit, -8bit → 8-bit, -mxfp8 → MXFP8. */
export function quantLabel(id: string) {
  const m = id.match(/-(qat-)?(\d+)bit$|-(mx?fp\d+)$|-((?:bf|fp)16)$/i);
  if (!m) return '';
  if (m[2]) return (m[1] ? 'QAT ' : '') + m[2] + '-bit';
  return (m[3] || m[4]).toUpperCase();
}

/** Labels for a list: the short name, plus the quantization only where two ids share it. */
export function distinctLabels(
  ids: string[],
  label: (id: string) => string = modelLabel,
) {
  const names = new Map(ids.map((id) => [id, label(id)]));
  const counts = new Map<string, number>();
  for (const name of names.values())
    counts.set(name, (counts.get(name) ?? 0) + 1);
  return (id: string) => {
    const name = names.get(id) ?? label(id);
    const quant = quantLabel(id);
    return (counts.get(name) ?? 0) > 1 && quant ? `${name} ${quant}` : name;
  };
}
