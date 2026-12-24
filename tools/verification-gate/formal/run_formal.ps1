#!/usr/bin/env pwsh
<#
  run_formal.ps1 - run the verification gate's formal checks, live.

    1. TLC on formal/gate.tla               -> exit 0, every rule holds
    2. TLC on formal/gate_broken.tla        -> exit 1, each broken rule named
    3. TLC on formal/gate_broken_sha.tla    -> exit 1, SHA-staleness caught
    4. TLC on formal/gate_broken_tree.tla   -> exit 1, tree-staleness caught
    5. Lean 4 on formal/Gate.lean           -> exit 0, closed proof, no sorry

  Fail-closed checks (each SRE probe):
    * the expected rules are pinned here, not read from the config, so deleting
      an invariant from a config fails;
    * each rule must actually HOLD in the honest run and actually BREAK (its own
      "## <rule> breaks" heading) in a broken run - a substring anywhere is not a
      break;
    * the real artifacts (tlc.out, facts.json) must exist and be non-empty;
    * the tool is the VENDORED statechart copy in tool/statechart; if STATECHART
      is set it must resolve to that same file, or the run is refused.

  The specs (the .tla/.cfg/.lean under test) may be taken from a separate tree,
  e.g. a PR head, with -SpecRoot. The runner, the vendored tool and the view stay
  under this directory (trusted); only data files are read from the spec root, and
  an untrusted Lean file that evaluates at elaboration time is refused.

  Reuses the pstack statechart skill (vendored); it does not re-implement TLC or
  Lean. Local only, no deploy.

  Environment (all optional; unset values fall back to the pilot toolchain
  stored beside the OpenBot shared tree, so a checkout there needs no
  machine-specific path):
    LEAN_SYSROOT        Lean 4.34.1 install root (default: ./.toolchain/lean-4.34.1-windows)
    OPENBOT_MISE        path to the mise binary (default: the pilot toolchain's mise)
    MISE_DATA_DIR       mise data dir with TLC + Java (default: the pilot mise-data)
    OPENBOT_MISE_DATA   alternative to MISE_DATA_DIR
#>
param(
  [string]$HonestSpec = 'gate.tla',
  [string]$HonestCfg = 'gate.cfg',
  [string]$BrokenSpec = 'gate_broken.tla',
  [string]$BrokenCfg = 'gate_broken.cfg',
  [string]$BrokenShaSpec = 'gate_broken_sha.tla',
  [string]$BrokenShaCfg = 'gate_broken_sha.cfg',
  [string]$BrokenTreeSpec = 'gate_broken_tree.tla',
  [string]$BrokenTreeCfg = 'gate_broken_tree.cfg',
  [string]$LeanFile = 'Gate.lean',
  [string]$LeanTheorem = 'Gate.reachable_safe',
  [string]$ViewFile = 'gate.view.ts',
  [string]$OutRoot = '',
  [string]$SpecRoot = ''
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
if (-not $here) { $here = Split-Path -Parent $MyInvocation.MyCommand.Path }
$sep = [IO.Path]::PathSeparator

# The specs and the Lean file under test may live in a separate tree (a PR
# head). The runner, the pinned tool and the view stay under $here. Only data
# files are read from $root; the view is never taken from the untrusted tree.
$root = $here
if ($SpecRoot) {
  try { $root = (Resolve-Path -LiteralPath $SpecRoot -ErrorAction Stop).Path }
  catch { Write-Host "FAIL  -SpecRoot '$SpecRoot' does not exist"; exit 1 }
}

# --- pinned expectations (never read from the config under test) ----------
# The rules that must HOLD and the rules that must BREAK, per check. These are
# exact sets: an extra hold or an extra break is a failure, so swapping a
# targeted broken model for a broader one cannot pass (SRE Probe 5).
$HonestRules = @('TypeOK', 'VerifiedOnlyIfReceiptMatches', 'FailedNeverMerges', 'StaleBlocks', 'NoDeadlock')
$BrokenRules = @('VerifiedOnlyIfReceiptMatches', 'FailedNeverMerges', 'StaleBlocks')
$ShaRules    = @('VerifiedOnlyIfReceiptMatches', 'StaleBlocks')
$TreeRules   = @('VerifiedOnlyIfReceiptMatches', 'StaleBlocks')
$BrokenHolds = @('TypeOK', 'NoDeadlock')
$ShaHolds    = @('TypeOK', 'FailedNeverMerges', 'NoDeadlock')
$TreeHolds   = @('TypeOK', 'FailedNeverMerges', 'NoDeadlock')

# --- pin the tool: the vendored statechart copy ---------------------------
$vendored = Join-Path $here 'tool/statechart/statechart.ts'
if (-not (Test-Path $vendored)) { Write-Host "FAIL  vendored statechart.ts missing: $vendored"; exit 1 }
$vendoredReal = (Resolve-Path $vendored).Path
$statechart = $vendoredReal
if ($env:STATECHART) {
  $resolved = $null
  try { $resolved = (Resolve-Path $env:STATECHART -ErrorAction Stop).Path } catch { $resolved = $null }
  if (-not $resolved -or $resolved -ne $vendoredReal) {
    Write-Host "FAIL  STATECHART is set but is not the vendored copy ($vendoredReal); refusing to run untrusted tooling."
    exit 1
  }
  $statechart = $resolved
}

# --- locate the toolchain -------------------------------------------------
$lean = $env:LEAN_SYSROOT
if (-not $lean) {
  foreach ($c in @((Join-Path $here '.toolchain/lean-4.34.1-windows'), (Join-Path $here '.toolchain/lean-4.34.1'))) {
    if (Test-Path (Join-Path $c 'bin')) { $lean = $c; break }
  }
}
if ($lean) {
  $env:LEAN_SYSROOT = $lean
  $env:PATH = (Join-Path $lean 'bin') + $sep + $env:PATH
}

$shared = $env:OPENBOT_SHARED
if (-not $shared) {
  $probe = $here
  while ($probe) {
    $parent = Split-Path -Parent $probe
    if (-not $parent -or $parent -eq $probe) { break }
    if ((Test-Path (Join-Path $parent 'ledger')) -and (Test-Path (Join-Path $parent 'projects'))) { $shared = $parent; break }
    $probe = $parent
  }
}
$pilotMise = $null; $pilotData = $null
if ($shared) {
  $pilotMise = Join-Path $shared 'ledger\results\formal-verification-pilot\toolchain\mise\mise\bin\mise.exe'
  $pilotData = Join-Path $shared 'ledger\results\formal-verification-pilot\mise-data'
}

if (-not (Get-Command mise -ErrorAction SilentlyContinue)) {
  $miseCands = @($env:OPENBOT_MISE, $pilotMise)
  foreach ($c in $miseCands) { if ($c -and (Test-Path $c)) { $env:PATH = (Split-Path -Parent $c) + $sep + $env:PATH; break } }
}
if (-not $env:MISE_DATA_DIR) {
  if ($env:OPENBOT_MISE_DATA -and (Test-Path $env:OPENBOT_MISE_DATA)) { $env:MISE_DATA_DIR = $env:OPENBOT_MISE_DATA }
  elseif ($pilotData -and (Test-Path $pilotData)) { $env:MISE_DATA_DIR = $pilotData }
}
if (-not $env:MISE_CACHE_DIR -and $env:MISE_DATA_DIR) { $env:MISE_CACHE_DIR = Join-Path $env:MISE_DATA_DIR 'cache' }
$env:MISE_YES = '1'

foreach ($t in @('node', 'mise')) {
  if (-not (Get-Command $t -ErrorAction SilentlyContinue)) { Write-Host "FAIL  '$t' not found on PATH"; exit 1 }
}

# --- helpers -------------------------------------------------------------
function Invoke-Skill([string[]]$SkillArgs) {
  $out = & node --disable-warning=ExperimentalWarning $statechart @SkillArgs 2>&1
  return [pscustomobject]@{ Code = $LASTEXITCODE; Text = ($out -join "`n") }
}
function New-Out([string]$name) {
  if ($OutRoot) { $p = Join-Path $OutRoot $name } else { $p = Join-Path $here $name }
  if (Test-Path $p) { Remove-Item -Recurse -Force $p }
  return $p
}
function Get-ReportHolds([string]$reportPath) {
  if (-not (Test-Path $reportPath)) { return @() }
  $lines = @(Get-Content $reportPath)
  $start = -1
  for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i].Trim() -eq '## Rules that hold') { $start = $i; break } }
  if ($start -lt 0) { return @() }
  $names = @()
  for ($i = $start + 1; $i -lt $lines.Count; $i++) {
    $t = $lines[$i].Trim()
    if ($t -match '^## ') { break }
    if ($t) { foreach ($n in ($t -split ',')) { if ($n.Trim()) { $names += $n.Trim() } } }
  }
  return $names
}
function Get-ReportBreaks([string]$reportPath) {
  if (-not (Test-Path $reportPath)) { return @() }
  $names = @()
  foreach ($l in @(Get-Content $reportPath)) { if ($l -match '^## (.+) breaks\s*$') { $names += $matches[1].Trim() } }
  return $names
}
function Get-CfgRules([string]$cfgPath) {
  if (-not (Test-Path $cfgPath)) { return @() }
  $rules = @()
  foreach ($l in @(Get-Content $cfgPath)) { if ($l -match '^\s*INVARIANT\s+(\S+)\s*$') { $rules += $matches[1] } }
  if ((Get-Content $cfgPath -Raw) -match 'CHECK_DEADLOCK\s+TRUE') { $rules += 'NoDeadlock' }
  return $rules
}
# Exact set comparison: report anything expected-but-absent and anything present
# but not expected (so an extra broken rule fails; SRE Probe 5).
function Compare-Sets([string]$label, [string[]]$expected, [string[]]$actual) {
  $missing = @($expected | Where-Object { $actual -notcontains $_ })
  $extra   = @($actual   | Where-Object { $expected -notcontains $_ })
  $out = @()
  if ($missing.Count) { $out += "$label missing $($missing -join ', ')" }
  if ($extra.Count)   { $out += "$label unexpected $($extra -join ', ')" }
  return $out
}

$script:fail = 0
function Report([string]$name, [bool]$ok, [string]$detail) {
  $tag = if ($ok) { 'PASS' } else { 'FAIL' }
  Write-Host ("[{0}] {1}" -f $tag, $name)
  if ($detail) { Write-Host ("        {0}" -f $detail) }
  if (-not $ok) { $script:fail = 1 }
}

function Invoke-TlcCheck {
  param([string]$Name, [string]$Spec, [string]$Cfg, [string]$OutName, [int]$ExpectExit, [string[]]$ExpectHold, [string[]]$ExpectBreak)
  $specPath = Join-Path $root $Spec
  $cfgPath = Join-Path $root $Cfg
  $reasons = @()
  if (-not (Test-Path $specPath)) { Report $Name $false "missing spec $Spec"; return }
  if (-not (Test-Path $cfgPath)) { Report $Name $false "missing config $Cfg"; return }
  $out = New-Out $OutName
  $r = Invoke-Skill @($specPath, '--config', $cfgPath, '--view', (Join-Path $here $ViewFile), '--out', $out)
  $report = Join-Path $out 'report.md'
  $tlc = Join-Path $out 'tlc.out'
  if ($r.Code -ne $ExpectExit) { $reasons += "exit $($r.Code), expected $ExpectExit" }
  if (-not (Test-Path $tlc) -or (Get-Item $tlc).Length -le 0) { $reasons += 'tlc.out missing or empty' }
  $cfgRules = @(Get-CfgRules $cfgPath)
  $wantCfg = @($ExpectHold) + @($ExpectBreak)
  $reasons += Compare-Sets 'config rules' $wantCfg $cfgRules
  $holds = @(Get-ReportHolds $report)
  $breaks = @(Get-ReportBreaks $report)
  $reasons += Compare-Sets 'rules holding' @($ExpectHold) $holds
  $reasons += Compare-Sets 'rules breaking' @($ExpectBreak) $breaks
  $ok = ($reasons.Count -eq 0)
  $detail = if ($ok) { "exit $($r.Code); holds $($holds -join ', '); breaks $(if ($breaks.Count) { $breaks -join ', ' } else { 'none' })" } else { $reasons -join '; ' }
  Report $Name $ok $detail
}

# --- TLC checks ----------------------------------------------------------
Invoke-TlcCheck -Name 'TLC honest model holds (exit 0, all rules)' -Spec $HonestSpec -Cfg $HonestCfg -OutName 'out-honest' -ExpectExit 0 -ExpectHold $HonestRules -ExpectBreak @()
Invoke-TlcCheck -Name 'TLC broken model caught (exit 1, binding + FAIL removed)' -Spec $BrokenSpec -Cfg $BrokenCfg -OutName 'out-broken' -ExpectExit 1 -ExpectHold $BrokenHolds -ExpectBreak $BrokenRules
Invoke-TlcCheck -Name 'TLC SHA-only staleness caught (exit 1)' -Spec $BrokenShaSpec -Cfg $BrokenShaCfg -OutName 'out-broken_sha' -ExpectExit 1 -ExpectHold $ShaHolds -ExpectBreak $ShaRules
Invoke-TlcCheck -Name 'TLC tree-only staleness caught (exit 1)' -Spec $BrokenTreeSpec -Cfg $BrokenTreeCfg -OutName 'out-broken_tree' -ExpectExit 1 -ExpectHold $TreeHolds -ExpectBreak $TreeRules

# --- Lean proof ----------------------------------------------------------
$leanPath = Join-Path $root $LeanFile
$leanName = 'Lean proof closes (exit 0, no sorry, no axioms)'
if (-not (Test-Path $leanPath)) {
  Report $leanName $false "missing $LeanFile under $root"
} else {
  $banned = @()
  if ($root -ne $here) {
    # The trusted base Lean is audited. An untrusted spec-root Lean could run IO
    # at elaboration time, so refuse to compile one that does. Strip comments
    # first so a mention in prose is not a false positive.
    $src = Get-Content $leanPath -Raw
    $code = ($src -replace '(?s)/-.*?-/', '')
    $code = (($code -split '\r?\n') | ForEach-Object { $_ -replace '--.*$', '' }) -join "`n"
    foreach ($m in @('#eval', '#exec', '#reduce', '#compile', 'run_cmd', '@[extern', '@[implemented_by', 'unsafe')) {
      if ($code -match [regex]::Escape($m)) { $banned += $m }
    }
  }
  if ($banned.Count) {
    Report $leanName $false "refusing untrusted Lean that evaluates at elaboration time: $($banned -join ', ')"
  } else {
    # Copy ONLY the target Lean file into an empty temp dir before compiling it,
    # so a lakefile.lean / lakefile.toml / lean-toolchain sitting next to it in
    # the spec tree cannot be discovered and run (SRE bypass a). The statechart
    # tool picks a package root from the file's directory; here that root is the
    # empty temp dir, so it never calls `lake setup-file`.
    $staged = Join-Path ([IO.Path]::GetTempPath()) ('formal-lean-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $staged | Out-Null
    $stagedFile = Join-Path $staged (Split-Path -Leaf $leanPath)
    Copy-Item -LiteralPath $leanPath $stagedFile
    try {
      $out = New-Out 'out-lean'
      $r = Invoke-Skill @($stagedFile, $LeanTheorem, '--out', $out)
      $report = Join-Path $out 'report.md'
      $facts = Join-Path $out 'facts.json'
      $reasons = @()
      if ($r.Code -ne 0) { $reasons += "exit $($r.Code), expected 0" }
      if (-not (Test-Path $facts) -or (Get-Item $facts).Length -le 0) { $reasons += 'facts.json missing or empty' }
      $clean = (Test-Path $report) -and ((Get-Content $report -Raw) -match 'Clean\. Closed proof')
      if (-not $clean) { $reasons += 'proof not reported clean/closed' }
      Report $leanName ($reasons.Count -eq 0) $(if ($reasons.Count) { $reasons -join '; ' } else { "exit $($r.Code); closed proof" })
    } finally {
      Remove-Item -Recurse -Force $staged -ErrorAction SilentlyContinue
    }
  }
}

Write-Host ''
if ($script:fail -eq 0) { Write-Host 'run_formal: all formal checks PASS'; exit 0 }
Write-Host 'run_formal: one or more formal checks FAILED'
exit 1
