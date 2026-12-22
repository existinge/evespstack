// One ESLint boundary rule (MIT: eslint + eslint-plugin-import + @typescript-eslint/parser).
//
// Run it on the tree you are checking, from that tree's root:
//   eslint --config <repo>/eslint.config.mjs .
//
// basePath is process.cwd() (the tree), so ./src/renderer and ./src/main
// resolve against that tree - the same base dependency-cruiser uses when it is
// pointed at the tree. Use scripts/boundary_check.py to run both on one tree so
// they always agree (it sets cwd to the tree for eslint).
//
// .ts/.tsx are covered: the TypeScript parser reads them and the TypeScript
// resolver follows extensionless imports.
import importPlugin from 'eslint-plugin-import';
import tsParser from '@typescript-eslint/parser';

const boundaryRule = [
  'error',
  {
    basePath: process.cwd(),
    zones: [
      {
        target: './src/renderer',
        from: './src/main',
        message: 'renderer must not import main; move shared code to src/shared',
      },
    ],
  },
];

const common = {
  plugins: { import: importPlugin },
  settings: { 'import/resolver': { typescript: {} } },
  rules: { 'import/no-restricted-paths': boundaryRule },
};

export default [
  {
    files: ['**/*.{js,mjs,cjs}'],
    languageOptions: { ecmaVersion: 'latest', sourceType: 'module' },
    ...common,
  },
  {
    files: ['**/*.{ts,tsx,mts,cts}'],
    languageOptions: {
      parser: tsParser,
      ecmaVersion: 'latest',
      sourceType: 'module',
    },
    ...common,
  },
];
