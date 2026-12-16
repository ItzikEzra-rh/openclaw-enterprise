#!/bin/bash
# Run from the dependency stage with a fresh store and no network.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# pnpm 11 probes abbreviated registry metadata even with --offline.
# Use a closed loopback endpoint so only the full local cache can answer.
export PNPM_CONFIG_FETCH_RETRIES=0 PNPM_CONFIG_REGISTRY=http://127.0.0.1:1/
export XDG_CACHE_HOME="$work/cache" PNPM_CONFIG_TRUST_LOCKFILE=false
mkdir "$work/import"
node --input-type=module - "$work" <<'JS'
import { createHash } from 'node:crypto'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'

const work = process.argv[2]
const { sha256, times } = JSON.parse(readFileSync('/tmp/release-times.json'))
const digest = createHash('sha256').update(readFileSync('pnpm-lock.yaml')).digest('hex')
if (digest !== sha256) throw Error('Refresh npm publication times for pnpm-lock.yaml')
// Seed only npm time fields in pnpm 11's metadata cache. pnpm itself
// must verify the original lockfile before recording a policy result.
for (const [name, time] of Object.entries(times)) {
  if (!/^(@[a-z0-9_.-]+\/)?[a-z0-9_.-]+$/.test(name)) throw Error('Invalid package name')
  const path = work + '/cache/pnpm/v11/metadata-full/127.0.0.1+1/' + name + '.jsonl'
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, '{}\n' + JSON.stringify({ time }))
}
const config = JSON.parse(readFileSync('/prefetch/output/.build-config.json'))
const locks = config.project_files.filter(f => f.abspath.endsWith('/pnpm-lock.yaml'))
if (locks.length !== 1) throw Error('Expected one Hermeto pnpm lockfile')
writeFileSync(work + '/import/pnpm-lock.yaml', locks[0].template)
JS
# Only the isolated import uses Hermeto's rewritten tarball URLs.
(
    cd "$work/import"
    echo '{"private":true}' >package.json
    echo 'packages: []' >pnpm-workspace.yaml
    PNPM_CONFIG_REGISTRY=file:///prefetch/output/deps/pnpm/npm/ PNPM_CONFIG_TRUST_LOCKFILE=true XDG_CACHE_HOME="$work/seed" \
        pnpm fetch --offline --prod --no-optional --ignore-scripts --store-dir="$work/store"
)
pnpm install --offline --frozen-lockfile --prod --no-optional --ignore-scripts --store-dir="$work/store"
