/**
 * Runs each green-sloth model's validations on mxlweb-core's `./analysis`
 * (the C op-tree executor in radau5.wasm, headless) at solver
 * rtol = atol = 1e-10, and writes every scenario's columns to
 * `<out>/<slug>/<analysis>.mxlweb.json`, written column by column (a large
 * analysis exceeds V8's string length as one string): {scenario: {column:
 * values}}, with NaN and infinities as null, or {"error": message}. `e2e.analysis_compare` compares them with
 * MxlPy's.
 *
 *     npm run run-analysis -- <greensloth-models-dir> <out-dir> [slug ...]
 */
import {
  closeSync,
  existsSync,
  mkdirSync,
  openSync,
  readdirSync,
  rmSync,
  writeSync,
} from "node:fs";
import { register } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import {
  expandScans,
  runValidation,
  wasmExecutor,
  type Validation,
} from "@computational-biology-aachen/mxlweb-core/analysis";
import {
  compileModelNode,
  loadRadauNode,
} from "@computational-biology-aachen/mxlweb-core/backends/wasm/node";
import { runTree } from "@computational-biology-aachen/mxlweb-core/backends/wasm/opTree";

const TOL = 1e-10;
// `./analysis` hands RADAU5 the inverse of its 0.1 rtol^(2/3) (radau5Tolerances,
// as MxlPy's analysis does): this file tolerance makes RADAU5 receive TOL,
// which MxlPy's explicit Native integrator receives as is.
const FILE_TOL = 0.1 * TOL ** (2 / 3);

type Model = {
  getNames(): string[];
  derivedNames(): string[];
  getParameterNames(): string[];
};

/** `v` with one tolerance everywhere (the scenarios' own ones dropped). */
function atTolerance(v: Validation): Validation {
  const copy = structuredClone(v) as Validation & {
    scenarios?: Record<string, { rtol?: number; atol?: number }>;
  };
  copy.rtol = FILE_TOL;
  copy.atol = FILE_TOL;
  for (const s of Object.values(copy.scenarios ?? {})) {
    delete s.rtol;
    delete s.atol;
  }
  return copy;
}

register("./local-mxlweb-core.mjs", import.meta.url);

/** `frames` as JSON, one column at a time. */
function writeFrames(path: string, frames: Record<string, Record<string, (number | null)[]>>) {
  const fd = openSync(path, "w");
  try {
    writeSync(fd, "{");
    Object.entries(frames).forEach(([scenario, frame], i) => {
      writeSync(fd, `${i ? "," : ""}${JSON.stringify(scenario)}:{`);
      Object.entries(frame).forEach(([name, values], j) => {
        writeSync(fd, `${j ? "," : ""}${JSON.stringify(name)}:${JSON.stringify(values)}`);
      });
      writeSync(fd, "}");
    });
    writeSync(fd, "}");
  } finally {
    closeSync(fd);
  }
}

const [models, out, ...only] = process.argv.slice(2);
mkdirSync(out, { recursive: true });
const mod = await loadRadauNode();
const executor = wasmExecutor((req) => runTree(mod, req, (wat) => compileModelNode(wat, mod)));
const slugs = only.length
  ? only
  : readdirSync(models).filter((s) => existsSync(resolve(models, s, "validation.ts")));
for (const slug of slugs) {
  const dir = resolve(models, slug);
  const { initModel } = (await import(pathToFileURL(resolve(dir, "model.ts")).href)) as {
    initModel(): Model;
  };
  const { validations } = (await import(pathToFileURL(resolve(dir, "validation.ts")).href)) as {
    validations: Validation[];
  };
  const slugOut = resolve(out, slug);
  rmSync(slugOut, { recursive: true, force: true });
  mkdirSync(slugOut, { recursive: true });
  const path = (id: string) => resolve(slugOut, `${id}.mxlweb.json`);
  for (const validation of validations) {
    const v = atTolerance(validation);
    try {
      const model = initModel();
      const result = await runValidation(v, model as never, executor);
      // every column a scenario can have: time, states (and their ddt.),
      // derived values, protocol parameters and the data handling's
      // (deriveEach, ops)
      const names = [
        "time",
        ...model.getNames(),
        ...model.getNames().map((n) => `ddt.${n}`),
        ...model.derivedNames(),
        ...model.getParameterNames(),
        ...Object.keys(v.deriveEach ?? {}),
        ...(v.ops ?? []).map((op) => (op as { as?: string }).as).filter((n) => n !== undefined),
      ];
      const frames: Record<string, Record<string, (number | null)[]>> = {};
      for (const scenario of Object.keys(expandScans(v).scenarios)) {
        const frame: Record<string, (number | null)[]> = {};
        for (const name of names) {
          try {
            frame[name] = result
              .column(`${scenario}.${name}`)
              .map((x) => (Number.isFinite(x) ? x : null));
          } catch {
            // not a column of this scenario
          }
        }
        frames[scenario] = frame;
      }
      writeFrames(path(v.id), frames);
    } catch (err) {
      const error = err instanceof Error ? err.message : String(err);
      const fd = openSync(path(v.id), "w");
      writeSync(fd, JSON.stringify({ error }));
      closeSync(fd);
    }
  }
}
