/**
 * Runs one `e2e.sensitivity_compare` case on mxlweb-core's internal forward
 * and adjoint analyses (src/analysis/sensitivities.ts, the C op tree in
 * radau5.wasm, headless) and writes the result or {error} to `<out>`.
 *
 *     npm run run-sensitivities -- <models-dir> <case.json> <out.json>
 *
 * `adjoint`: `adjointTree`'s taped call of every scenario (MxlPy
 * `scenario_pullback`), cotangents per scenario by (time × observable)
 * onto its rows (`rowCotangents`), one backward, pulled back through the
 * roots' host-side starts onto the `wrt` names (`adjointGradient`):
 * {gradient}. `forward`: `forwardChain` of scenario
 * `run` (MxlPy `_conditions.sensitivities`), per call (node of the `from`
 * chain) its end state: {calls: [{node, varNames, x, s}]}, `s` nWrt rows of
 * dx/dθ in `wrt` order.
 *
 * These drivers aren't exported from the package (internal until a site
 * uses them), so they are imported from mxlweb-core's source.
 */
import { readFileSync, writeFileSync } from "node:fs";
import { register } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import type {
  ModelEdit,
  Scenario,
} from "@computational-biology-aachen/mxlweb-core/analysis";
import {
  compileModelNode,
  loadRadauNode,
} from "@computational-biology-aachen/mxlweb-core/backends/wasm/node";
import { runTree } from "@computational-biology-aachen/mxlweb-core/backends/wasm/opTree";
import { runTreeAdjoint } from "@computational-biology-aachen/mxlweb-core/backends/wasm/treeAdjoint";
import {
  type Cotangent,
  rowCotangents,
} from "../node_modules/@computational-biology-aachen/mxlweb-core/src/analysis/pullback.ts";
import { editedModel } from "../node_modules/@computational-biology-aachen/mxlweb-core/src/analysis/run.ts";
import {
  adjointGradient,
  adjointTree,
  forwardChain,
} from "../node_modules/@computational-biology-aachen/mxlweb-core/src/analysis/sensitivities.ts";
import type { ModelBuilderBase } from "../node_modules/@computational-biology-aachen/mxlweb-core/src/modelBuilderBase.ts";

register("./local-mxlweb-core.mjs", import.meta.url);

interface Case {
  slug: string;
  mode: "adjoint" | "forward";
  scenarios: Record<string, Scenario>;
  wrt: string[];
  solver: { method: string; rtol: number; atol: number };
  /** adjoint */
  cotangents?: Record<string, Cotangent>;
  /** forward */
  run?: string;
}

const [modelsDir, casePath, outPath] = process.argv.slice(2);
const spec = JSON.parse(readFileSync(casePath, "utf8")) as Case;

async function run() {
  const { initModel } = (await import(
    pathToFileURL(resolve(modelsDir, spec.slug, "model.ts")).href
  )) as { initModel(): ModelBuilderBase };
  const base = initModel();
  const modelFor = (edits: ModelEdit[]) => editedModel(base, edits, undefined);
  const mod = await loadRadauNode();
  const compile = (wat: string) => compileModelNode(wat, mod);
  if (spec.mode === "forward") {
    const calls = await forwardChain(spec.scenarios, spec.run!, spec.wrt, {
      modelFor,
      solver: spec.solver,
      runTree: (req) => runTree(mod, req, compile),
    });
    return {
      calls: calls.map(({ piece, result }) => {
        const cp = result.checkpoints[0];
        const varNames = piece.structure.varNames;
        const n = varNames.length;
        return {
          node: piece.node.id,
          varNames,
          x: cp.x,
          s: spec.wrt.map((_, r) => cp.s!.slice(r * n, (r + 1) * n)),
        };
      }),
    };
  }
  const tree = adjointTree(spec.scenarios, { modelFor, solver: spec.solver });
  const adjoint = await runTreeAdjoint(mod, tree.req, compile);
  try {
    const { result } = adjoint;
    const failed = result.status.findIndex((s) => s < 0);
    if (failed >= 0) return { error: `node ${failed} failed (${result.status[failed]})` };
    const rows = rowCotangents(
      tree.req,
      result,
      tree.observables,
      tree.order.map((p) => p.node.id),
      spec.cotangents ?? {},
    );
    return {
      gradient: adjointGradient(tree, adjoint.backward(rows), spec.wrt),
    };
  } finally {
    adjoint.free();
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
