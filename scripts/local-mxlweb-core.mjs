/**
 * Module hook: green-sloth's model.ts / validation.ts import mxlweb-core
 * through mxl-e2e's dependency (the local working tree), not green-sloth's
 * own copy, so their classes are the ones `./analysis` checks against
 * (`instanceof KineticModelBuilder`). Registered by run-analysis.ts.
 */
const PACKAGE = "@computational-biology-aachen/mxlweb-core";

export async function resolve(specifier, context, next) {
  if (specifier === PACKAGE || specifier.startsWith(`${PACKAGE}/`)) {
    return next(specifier, { ...context, parentURL: import.meta.url });
  }
  return next(specifier, context);
}
