import { execFileSync } from 'node:child_process';
import * as crypto from 'node:crypto';
import * as fs from 'node:fs';
import * as path from 'node:path';
import * as cdk from 'aws-cdk-lib/core';
import * as lambda from 'aws-cdk-lib/aws-lambda';

export const REPO_ROOT = path.join(__dirname, '..', '..');

/** The Python interpreter that runs scripts/build_lambda.py. Override with the PYTHON environment variable. */
function python(): string {
  return process.env.PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
}

/** Files under these paths decide the asset hash, so the Lambda only redeploys when its code or pins change. */
const HASHED = ['app', 'requirements.txt', path.join('scripts', 'build_lambda.py')];
const GEMINI = 'requirements-gemini.txt';

function listFiles(p: string): string[] {
  const stat = fs.statSync(p);
  if (stat.isFile()) return [p];
  return fs
    .readdirSync(p)
    .filter((name) => name !== '__pycache__' && !name.endsWith('.pyc'))
    .flatMap((name) => listFiles(path.join(p, name)));
}

export function sourceHash(gemini = false): string {
  const hash = crypto.createHash('sha256');
  const files = [...HASHED, ...(gemini ? [GEMINI] : [])].flatMap((rel) => listFiles(path.join(REPO_ROOT, rel))).sort();
  for (const file of files) {
    hash.update(path.relative(REPO_ROOT, file).split(path.sep).join('/'));
    hash.update(fs.readFileSync(file));
  }
  return hash.digest('hex');
}

/**
 * The FastAPI app plus its dependencies as Lambda code. Bundling runs scripts/build_lambda.py on this machine
 * (pip fetches Linux arm64 wheels), so no Docker is needed. Docker is only the fallback if that script can't run.
 * "gemini" adds Google's client, which only the public demo uses.
 */
export function pythonAppCode(runtime: lambda.Runtime, gemini = false): lambda.Code {
  const script = path.join(REPO_ROOT, 'scripts', 'build_lambda.py');
  return lambda.Code.fromAsset(path.join(REPO_ROOT, 'app'), {
    assetHashType: cdk.AssetHashType.CUSTOM,
    assetHash: sourceHash(gemini),
    bundling: {
      image: runtime.bundlingImage,
      local: {
        tryBundle(outputDir: string): boolean {
          const args = [script, outputDir, ...(gemini ? ['--gemini'] : [])];
          execFileSync(python(), args, { stdio: ['ignore', process.stderr, process.stderr] });
          return true;
        },
      },
    },
  });
}
