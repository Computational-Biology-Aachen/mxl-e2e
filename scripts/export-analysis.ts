/**
 * Writes each green-sloth model's validations as an mxl-schemas analysis
 * document, `<out>/<slug>.analysis.json`, for `mxlpy.analysis` to execute.
 * A model that fails to export gets `<out>/<slug>.export-error.txt` instead.
 *
 *     npm run export-analysis -- <greensloth-models-dir> <out-dir> [slug ...]
 */
import { existsSync, mkdirSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [models, out, ...only] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const { modelKind, toAnalysisDocument } = (await import(
  pathToFileURL(resolve(models, "../validation/export/analysis.ts")).href
)) as {
  modelKind(model: unknown): string;
  toAnalysisDocument(id: string, kind: string, validations: unknown[]): object;
};

const slugs = only.length
  ? only
  : readdirSync(models).filter((s) => existsSync(resolve(models, s, "validation.ts")));
for (const slug of slugs) {
  const errorFile = resolve(out, `${slug}.export-error.txt`);
  rmSync(errorFile, { force: true });
  try {
    const dir = resolve(models, slug);
    const { initModel } = (await import(pathToFileURL(resolve(dir, "model.ts")).href)) as {
      initModel(): unknown;
    };
    const { validations } = (await import(pathToFileURL(resolve(dir, "validation.ts")).href)) as {
      validations: unknown[];
    };
    const doc = toAnalysisDocument(slug, modelKind(initModel()), validations);
    writeFileSync(resolve(out, `${slug}.analysis.json`), JSON.stringify(doc, null, 1));
  } catch (err) {
    writeFileSync(errorFile, err instanceof Error ? (err.stack ?? err.message) : String(err));
  }
}
