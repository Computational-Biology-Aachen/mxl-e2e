/**
 * Fits one `e2e.fit_compare` case with mxlweb-core's op-tree fit
 * (`buildTreeFit` + radau5.wasm `jacobian_init_tree`, headless) and writes
 * {theta, residualNorm, nfev, info, seconds} or {error} to `<out>`.
 *
 *     npm run run-fit -- <greensloth-models-dir> <case.json> <out.json>
 *
 * The case names the model (`slug`), its scenarios (an analysis document's
 * `scenarios`), the conditions with their data and residual scales (MxlPy's
 * own, so both sides minimise the same sum of squares), θ, θ0, the log
 * flags and the solver settings.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { register } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import {
  buildTreeFit,
  type FitCondition,
  type Scenario,
} from "@computational-biology-aachen/mxlweb-core/analysis";
import {
  compileModelNode,
  loadRadauNode,
} from "@computational-biology-aachen/mxlweb-core/backends/wasm/node";
import {
  freeTreeFit,
  initTreeFit,
} from "@computational-biology-aachen/mxlweb-core/backends/wasm/treeFit";

register("./local-mxlweb-core.mjs", import.meta.url);

interface Case {
  slug: string;
  scenarios: Record<string, Scenario>;
  conditions: Array<{
    name: string;
    scenario: string;
    time: number[];
    values: Record<string, number[]>;
    scale: Record<string, number>;
  }>;
  theta: string[];
  theta0: number[];
  log: boolean[];
  solver: { method: string; rtol: number; atol: number };
  ssTol: number;
  maxIterations: number;
}

const [modelsDir, casePath, outPath] = process.argv.slice(2);
const spec = JSON.parse(readFileSync(casePath, "utf8")) as Case;

async function run() {
  const { initModel } = (await import(
    pathToFileURL(resolve(modelsDir, spec.slug, "model.ts")).href
  )) as { initModel(): FitCondition["model"] };
  const model = initModel();
  const built = buildTreeFit(
    spec.conditions.map((c) => ({
      name: c.name,
      model,
      scenario: c.scenario,
      scenarios: spec.scenarios,
      data: { time: c.time, values: c.values, scale: c.scale },
    })),
    {
      theta: spec.theta,
      theta0: spec.theta0,
      log: spec.log,
      solver: spec.solver,
      ssTol: spec.ssTol,
    },
  );
  if (!built.ok) {
    return { error: JSON.stringify(built.rejected) };
  }
  const radau = await loadRadauNode();
  const start = performance.now();
  const s = await initTreeFit(radau, built.wire, (wat) =>
    compileModelNode(wat, radau),
  );
  if (!s.ok) return { error: s.message };
  const p = radau._malloc(spec.theta.length * 8);
  try {
    let info = 5;
    for (let used = 0; info === 5 && used < spec.maxIterations; used += 10) {
      info = radau._jacobian_chunk(10);
    }
    // MINPACK's 1-4 are the converged ones; the parameters of a failed fit are
    // only the last accepted point
    if (info < 1 || info > 4) {
      return { error: `the fit stopped with info ${info}` };
    }
    radau._jacobian_get_params(p);
    return {
      theta: Array.from(
        radau.HEAPF64.subarray(p / 8, p / 8 + spec.theta.length),
      ),
      residualNorm: radau._jacobian_get_residual_norm(),
      nfev: radau._jacobian_get_nfev(),
      info,
      seconds: (performance.now() - start) / 1000,
    };
  } finally {
    radau._free(p);
    freeTreeFit(radau, s.session);
  }
}

writeFileSync(
  outPath,
  JSON.stringify(
    await run().catch((e: unknown) => ({
      error: e instanceof Error ? e.message : String(e),
    })),
  ),
);
