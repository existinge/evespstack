import { createRequire } from 'node:module';
import path from 'node:path';

function loadTool(name) {
  const localRequire = createRequire(import.meta.url);
  try {
    return localRequire(name);
  } catch {
    const hygieneDir = process.env.REPO_HYGIENE_DIR;
    if (!hygieneDir) {
      throw new Error(
        `Missing ${name}. Install ESLint devDependencies locally or set REPO_HYGIENE_DIR to repo-hygiene.`,
      );
    }
    const hygieneRequire = createRequire(path.join(hygieneDir, 'package.json'));
    return hygieneRequire(name);
  }
}

const importPlugin = loadTool('eslint-plugin-import');
const tsParser = loadTool('@typescript-eslint/parser');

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
