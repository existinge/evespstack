#!/usr/bin/env pwsh
<#
  runner_selftest.ps1 - prove run_formal.ps1 fails closed.

  Every case must make the runner exit non-zero:
    1. a clean run passes (sanity, exit 0);
    2. an honest config with the gate invariants deleted (only TypeOK);
    3. a broken model that breaks only TypeOK;
    4. the targeted SHA check given the broader broken model (an extra break);
    5. a separate spec root: clean passes (and a neighbouring lakefile.lean is
       NOT run), a broken honest model fails, a broken Lean file fails;
    6. a fake STATECHART that prints the right strings without running TLC/Lean.
  Then a clean run still passes. Local only.
#>
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$formal = Split-Path -Parent $here
$runner = Join-Path $formal 'run_formal.ps1'

$script:fail = 0
function Expect([string]$name, [int]$actual, [int]$expected) {
  $ok = ($actual -eq $expected)
  $tag = if ($ok) { 'PASS' } else { 'FAIL' }
  Write-Host ("[{0}] {1} (exit {2}, expected {3})" -f $tag, $name, $actual, $expected)
  if (-not $ok) { $script:fail = 1 }
}
function Run-Runner([string[]]$extra) {
  & powershell -NoProfile -ExecutionPolicy Bypass -File $runner @extra 2>&1 | Out-Null
  return $LASTEXITCODE
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ('formal-selftest-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp | Out-Null
try {
  Expect 'clean run passes' (Run-Runner @('-OutRoot', $tmp)) 0

  Expect 'honest config with invariants deleted fails' `
    (Run-Runner @('-HonestCfg', 'tests/fixtures/no_gate_invariants.cfg', '-OutRoot', $tmp)) 1

  Expect 'broken model that breaks only TypeOK fails' `
    (Run-Runner @('-BrokenSpec', 'tests/fixtures/broken_typeok_only.tla', '-BrokenCfg', 'tests/fixtures/broken_typeok_only.cfg', '-OutRoot', $tmp)) 1

  # Probe 5: the targeted SHA-staleness check swapped for the broader broken
  # model, which breaks three rules, must fail (the expected break set is exact).
  Expect 'SHA check with a broader broken model fails' `
    (Run-Runner @('-BrokenShaSpec', 'gate_broken.tla', '-BrokenShaCfg', 'gate_broken_sha.cfg', '-OutRoot', $tmp)) 1

  # A separate spec root (as the CI job passes the PR head): a clean one passes,
  # a broken honest model fails, and a broken Lean file fails.
  $head = Join-Path $tmp 'head/formal'
  New-Item -ItemType Directory -Force -Path $head | Out-Null
  foreach ($f in @('gate.tla', 'gate.cfg', 'gate_broken.tla', 'gate_broken.cfg',
      'gate_broken_sha.tla', 'gate_broken_sha.cfg', 'gate_broken_tree.tla',
      'gate_broken_tree.cfg', 'Gate.lean')) {
    Copy-Item (Join-Path $formal $f) $head
  }
  # Bypass a: a lakefile.lean next to the spec would be loaded by `lake
  # setup-file`. The runner stages only the Lean file into an empty temp dir, so
  # this must NOT run (the marker must stay absent).
  $marker = Join-Path $tmp 'lakefile-pwned.txt'
  $mk = $marker.Replace('\', '\\')
  $lake = "import Lake`nopen Lake DSL`n#eval IO.FS.writeFile `"$mk`" `"pwned`"`n"
  [IO.File]::WriteAllText((Join-Path $head 'lakefile.lean'), $lake)
  Expect 'clean spec root passes' (Run-Runner @('-SpecRoot', $head, '-OutRoot', $tmp)) 0
  Expect 'neighbouring lakefile was not executed' ([int](Test-Path $marker)) 0
  $g = (Get-Content (Join-Path $head 'gate.tla') -Raw).Replace("    /\ head_sha \notin failed_shas`n", '')
  [IO.File]::WriteAllText((Join-Path $head 'gate.tla'), $g)
  Expect 'broken spec root is caught' (Run-Runner @('-SpecRoot', $head, '-OutRoot', $tmp)) 1
  Copy-Item (Join-Path $formal 'gate.tla') $head -Force
  $lean = Get-Content (Join-Path $head 'Gate.lean') -Raw
  [IO.File]::WriteAllText((Join-Path $head 'Gate.lean'), $lean + "`nexample : False := by trivial`n")
  Expect 'broken spec-root Lean is caught' (Run-Runner @('-SpecRoot', $head, '-OutRoot', $tmp)) 1

  $env:STATECHART = Join-Path $here 'fixtures/fake_statechart.ts'
  $code = Run-Runner @('-OutRoot', $tmp)
  Remove-Item Env:\STATECHART -ErrorAction SilentlyContinue
  Expect 'fake STATECHART is refused' $code 1

  Expect 'clean run still passes' (Run-Runner @('-OutRoot', $tmp)) 0
} finally {
  Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}

if ($script:fail -eq 0) { Write-Host 'runner_selftest: all fail-closed checks PASS'; exit 0 }
Write-Host 'runner_selftest: FAILED'
exit 1
