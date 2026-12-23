# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  Build the patched OpenAI Codex agent runtime for Windows x64 from a checkout of the Codex fork.

.DESCRIPTION
  Windows counterpart of scripts/angelo/build_agent_runtime_macos.sh and build_agent_runtime_linux.sh.
  Defaults to the Wave 4C slimmed size-optimized build:
    - codex.exe: built from `codex-angelo` (omits TUI/ratatui/syntect/GenerateTs), opt-level=z,
      fat LTO, single CGU, panic=abort, /OPT:REF /OPT:ICF.
    - codex-code-mode-host.exe: built with `--no-default-features` (drops OTEL/WS telemetry),
      opt-level=z, fat LTO, single CGU, panic=unwind (required by V8 isolate isolation), /OPT:REF /OPT:ICF.
    - codex-windows-sandbox-setup.exe: opt-level=z, fat LTO, single CGU, panic=abort, /OPT:REF /OPT:ICF.
  Keeps .pdb symbol files out of OutDir (saved to -DebugDir when given) and remaps local paths out
  of Rust panic strings via CARGO_ENCODED_RUSTFLAGS. Optionally validates and copies OpenAI's unchanged,
  OpenAI-signed codex-command-runner.exe via -CommandRunnerExe.

.EXAMPLE
  .\scripts\angelo\build_agent_runtime_windows.ps1 -ForkCheckout C:\angelo\codex -OutDir C:\angelo\agent-runtime `
      -CommandRunnerExe C:\angelo\upstream-codex\codex-command-runner.exe
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$ForkCheckout,
    [Parameter(Mandatory = $true)]
    [string]$OutDir,
    [string[]]$Binaries = @("codex", "codex-code-mode-host", "codex-windows-sandbox-setup"),
    # Optional path to OpenAI's unchanged signed release asset codex-command-runner.exe.
    [string]$CommandRunnerExe = "",
    # Optional folder for .pdb files (never bundled in OutDir).
    [string]$DebugDir = "",
    # Disable slim mode (builds full upstream `codex` + default-feature host with ThinLTO).
    [switch]$NoSlim,
    [string]$Target = "x86_64-pc-windows-msvc"
)
$ErrorActionPreference = "Stop"

if ($env:OS -ne "Windows_NT") {
    throw "This recipe is for Windows x64; use build_agent_runtime_macos.sh or build_agent_runtime_linux.sh elsewhere."
}
if ($env:PROCESSOR_ARCHITECTURE -ne "AMD64") {
    throw "This recipe builds x64 on an x64 machine (found $env:PROCESSOR_ARCHITECTURE)."
}

$SourceDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Fork = (Resolve-Path $ForkCheckout).Path
New-Item -ItemType Directory -Force $OutDir | Out-Null
$Out = (Resolve-Path $OutDir).Path
$DebugOut = ""
if ($DebugDir) {
    New-Item -ItemType Directory -Force $DebugDir | Out-Null
    $DebugOut = (Resolve-Path $DebugDir).Path
}

$SlimMode = (-not $NoSlim) -and ($env:ANGELO_CODEX_SLIM -ne "0")
$CodexRs = Join-Path $Fork "codex-rs"
if (-not (Test-Path (Join-Path $CodexRs "Cargo.toml") -PathType Leaf)) {
    throw "$ForkCheckout does not contain codex-rs\Cargo.toml"
}

$CargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE ".cargo" }
$RustupHome = if ($env:RUSTUP_HOME) { $env:RUSTUP_HOME } else { Join-Path $env:USERPROFILE ".rustup" }

# Remap local builder paths out of Rust panic locations (both backslash and forward-slash forms).
$rustFlagParts = New-Object System.Collections.Generic.List[string]
if ($env:CARGO_ENCODED_RUSTFLAGS) {
    foreach ($part in ($env:CARGO_ENCODED_RUSTFLAGS -split ([char]0x1F))) {
        if ($part) { $rustFlagParts.Add($part) }
    }
} elseif ($env:RUSTFLAGS) {
    foreach ($part in ($env:RUSTFLAGS -split "\s+")) {
        if ($part) { $rustFlagParts.Add($part) }
    }
}
$remapPairs = @(
    @($env:USERPROFILE, "/build/home"),
    @($Fork, "/build/codex"),
    @($CargoHome, "/build/cargo"),
    @($RustupHome, "/build/rustup"),
    @($env:TEMP, "/build/tmp"),
    @($Out, "/build/out")
)
foreach ($pair in $remapPairs) {
    $raw = $pair[0]
    $dst = $pair[1]
    if (-not $raw) { continue }
    $clean = $raw.TrimEnd('\', '/')
    $rustFlagParts.Add("--remap-path-prefix=$clean=$dst")
    $fwd = $clean.Replace('\', '/')
    if ($fwd -ne $clean) {
        $rustFlagParts.Add("--remap-path-prefix=$fwd=$dst")
    }
}
$sep = [string][char]0x1F
$baseEncodedFlags = $rustFlagParts -join $sep

function Invoke-CargoBuild {
    param(
        [string[]]$CargoArgs,
        [hashtable]$ExtraEnv
    )
    $saved = @{}
    foreach ($k in $ExtraEnv.Keys) {
        $saved[$k] = [System.Environment]::GetEnvironmentVariable($k, "Process")
        [System.Environment]::SetEnvironmentVariable($k, $ExtraEnv[$k], "Process")
    }
    try {
        & cargo @CargoArgs
        if ($LASTEXITCODE -ne 0) {
            throw "cargo $($CargoArgs -join ' ') failed ($LASTEXITCODE)"
        }
    } finally {
        foreach ($k in $saved.Keys) {
            [System.Environment]::SetEnvironmentVariable($k, $saved[$k], "Process")
        }
    }
}

Push-Location $CodexRs
try {
    $gitCommit = (& git rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $gitCommit) {
        throw "git rev-parse HEAD failed in $CodexRs"
    }
    $targetRoot = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $CodexRs "target" }
    $releaseDir = Join-Path $targetRoot "$Target\release"

    Write-Host ("Building Windows agent runtime at {0} (target={1} slim={2})..." -f $gitCommit.Substring(0, 12), $Target, $SlimMode)

    $commonEnv = @{
        "STABLE_GIT_COMMIT"             = $gitCommit
        "CARGO_NET_GIT_FETCH_WITH_CLI"  = "true"
        "CARGO_ENCODED_RUSTFLAGS"       = $baseEncodedFlags
        "CARGO_PROFILE_RELEASE_DEBUG"   = "0"
        "CARGO_PROFILE_RELEASE_STRIP"   = "symbols"
    }
    if ($SlimMode) {
        $commonEnv["CARGO_PROFILE_RELEASE_OPT_LEVEL"]     = "z"
        $commonEnv["CARGO_PROFILE_RELEASE_LTO"]           = "fat"
        $commonEnv["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"] = "1"
    } else {
        $commonEnv["CARGO_PROFILE_RELEASE_LTO"]           = "thin"
        $commonEnv["CARGO_PROFILE_RELEASE_CODEGEN_UNITS"] = "4"
    }

    $linkArgs = @("-C", "link-arg=/OPT:REF", "-C", "link-arg=/OPT:ICF")
    foreach ($binary in $Binaries) {
        $binEnv = @{}
        foreach ($k in $commonEnv.Keys) { $binEnv[$k] = $commonEnv[$k] }
        if ($SlimMode -and $binary -eq "codex") {
            $binEnv["CARGO_PROFILE_RELEASE_PANIC"] = "abort"
            Invoke-CargoBuild -CargoArgs (@("rustc", "--target", $Target, "--release", "-p", "codex-cli", "--bin", "codex-angelo", "--") + $linkArgs) -ExtraEnv $binEnv
            $srcName = "codex-angelo"
        } elseif ($SlimMode -and $binary -eq "codex-code-mode-host") {
            # Keep panic=unwind for V8 isolate isolation, matching macOS and Linux slim builds.
            $binEnv["CARGO_PROFILE_RELEASE_PANIC"] = "unwind"
            Invoke-CargoBuild -CargoArgs (@("rustc", "--target", $Target, "--release", "-p", "codex-code-mode-host", "--no-default-features", "--bin", "codex-code-mode-host", "--") + $linkArgs) -ExtraEnv $binEnv
            $srcName = "codex-code-mode-host"
        } elseif ($SlimMode) {
            $binEnv["CARGO_PROFILE_RELEASE_PANIC"] = "abort"
            Invoke-CargoBuild -CargoArgs (@("rustc", "--target", $Target, "--release", "--bin", $binary, "--") + $linkArgs) -ExtraEnv $binEnv
            $srcName = $binary
        } else {
            Invoke-CargoBuild -CargoArgs @("build", "--target", $Target, "--release", "--bin", $binary) -ExtraEnv $binEnv
            $srcName = $binary
        }

        $srcExe = Join-Path $releaseDir "$srcName.exe"
        if (-not (Test-Path $srcExe -PathType Leaf)) {
            throw "Expected built binary missing: $srcExe"
        }
        $dstExe = Join-Path $Out "$binary.exe"
        Copy-Item -LiteralPath $srcExe -Destination $dstExe -Force
        if ($DebugOut) {
            $srcPdb = Join-Path $releaseDir ($srcName.Replace('-', '_') + ".pdb")
            if (Test-Path $srcPdb -PathType Leaf) {
                Copy-Item -LiteralPath $srcPdb -Destination (Join-Path $DebugOut "$binary.pdb") -Force
            }
        }
    }
} finally {
    Pop-Location
}

if ($CommandRunnerExe) {
    $runnerPath = (Resolve-Path $CommandRunnerExe).Path
    $runtimePin = Get-Content (Join-Path $SourceDir "scripts\addons_core\angelo_agent\agent_runtime.json") -Raw | ConvertFrom-Json
    $expectedSigner = $runtimePin.platforms.windows.upstream_signer
    $sig = Get-AuthenticodeSignature -LiteralPath $runnerPath
    $signerName = if ($sig.SignerCertificate) {
        $sig.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
    } else { "" }
    if ($sig.Status -ne "Valid" -or $signerName -ne $expectedSigner) {
        throw "$runnerPath must carry $expectedSigner's valid signature (found $($sig.Status), signer '$signerName')"
    }
    Copy-Item -LiteralPath $runnerPath -Destination (Join-Path $Out "codex-command-runner.exe") -Force
}

$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if ($pythonCmd) {
    $releaseChecks = Join-Path $SourceDir "scripts\angelo\release_checks.py"
    & $pythonCmd.Source -I -B $releaseChecks builder-paths $Out --identity-path $Fork
    if ($LASTEXITCODE -ne 0) {
        throw "builder-paths scan failed on $Out"
    }
}

Get-ChildItem -LiteralPath $Out -Filter "*.exe" | Sort-Object Name | ForEach-Object {
    Write-Host ("  {0,-34} {1,6:N1} MB" -f $_.Name, ($_.Length / 1MB))
}
Write-Host "Windows agent runtime ready: $Out"
