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
    tsPreCompilationDeps: true,
  },
};
