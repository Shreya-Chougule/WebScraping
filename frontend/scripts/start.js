'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { resolveDevelopmentApiBase, resolveDevelopmentPort } = require('./apiConfig');

const workspaceRoot = path.resolve(__dirname, '..', '..');
const rootEnvPath = path.join(workspaceRoot, '.env');
let rootEnvContents = '';
try { rootEnvContents = fs.readFileSync(rootEnvPath, 'utf8'); } catch (error) {
  if (error.code !== 'ENOENT') throw error;
}

process.env.REACT_APP_API_BASE_URL = resolveDevelopmentApiBase({
  explicitApiBase: process.env.SCRAPESCOUT_API_BASE_URL,
  existingApiBase: process.env.REACT_APP_API_BASE_URL,
  rootEnvContents,
});
process.env.PORT = resolveDevelopmentPort(
  process.env.SCRAPESCOUT_FRONTEND_PORT,
  process.env.PORT,
);
// This local development command is deliberately loopback-only. A separate
// reviewed launcher is required before any LAN interface can be exposed.
process.env.HOST = '127.0.0.1';

const reactScriptsStart = require.resolve('react-scripts/scripts/start.js');
const result = spawnSync(process.execPath, [reactScriptsStart, ...process.argv.slice(2)], {
  cwd: path.resolve(__dirname, '..'),
  env: process.env,
  stdio: 'inherit',
});

if (result.error) throw result.error;
process.exit(result.status ?? 1);
