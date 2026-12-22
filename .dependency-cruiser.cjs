// One dependency boundary: the renderer must not import main-process code.
// MIT tool: dependency-cruiser. Run it on a tree; exit non-zero on a breach.
module.exports = {
  forbidden: [
    {
      name: 'renderer-must-not-import-main',
      severity: 'error',
      comment:
        'The renderer must not import main-process code. Move the shared code to src/shared and import that instead.',
      from: { path: '(^|[/\\\\])renderer([/\\\\]|$)' },
      to: { path: '(^|[/\\\\])main([/\\\\]|$)' },
    },
  ],
  options: {
    doNotFollow: { path: 'node_modules' },
    exclude: { path: 'node_modules' },
    // Follow type-only imports (`import type`) too, so a type-level breach is
    // caught like a value import. Without this, dependency-cruiser reports
    // "0 dependencies cruised" for a purely type-level edge.
    tsPreCompilationDeps: true,
  },
};
