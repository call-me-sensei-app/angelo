# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  Loads the remote-command tool (windows_command_queue.ps1) at a machine's boot: the copy the sender published, when it
  checks out, else this tree's.

.DESCRIPTION
  gcp_windows_validate.sh sends this file as the angelo-queue-loader metadata with every up and redo, beside the boot
  script, and publishes its own windows_command_queue.ps1 with a SHA-256 manifest to gs://<bucket>/tools/
  (publish_tools; `gcp_windows_validate.sh tools` alone). windows_cloud_bootstrap.ps1 runs it in its own scope with
  the boot nonce and commit. The manifest must name that commit and the queue bytes must match the boot digest.
  The choice is kept in state\queue-tool.txt for the desktop session (windows_gui_checks.ps1).
#>

function Resolve-QueueTool([string]$Gcloud, [string]$Bucket, [string]$Src, [string]$State, [string]$BootCommit, [string]$BootDigest) {
    # On a pinned boot either copy must be from that boot's full commit.
    if (($BootCommit -or $BootDigest) -and $BootCommit -cnotmatch '^[0-9a-f]{40}([0-9a-f]{24})?$') { throw "Invalid boot commit for the queue tool" }
    if (($BootCommit -or $BootDigest) -and $BootDigest -cnotmatch '^[0-9a-f]{64}$') { throw "Missing or invalid boot digest for the queue tool" }
    $tree = Join-Path $Src "scripts\angelo\windows_command_queue.ps1"
    $dir = Join-Path $State "tools"
    New-Item -ItemType Directory -Force $dir | Out-Null
    $local, $manifest = (Join-Path $dir "windows_command_queue.ps1"), (Join-Path $dir "manifest.json")
    Remove-Item $local, $manifest -Force -ErrorAction SilentlyContinue
    $why, $have = "", ""
    $old = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    $said = @(& $Gcloud storage cp --quiet "gs://$Bucket/tools/windows_command_queue.ps1" "gs://$Bucket/tools/manifest.json" `
                ($dir + [IO.Path]::DirectorySeparatorChar) 2>&1 | ForEach-Object { [string]$_ })
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    if ($code -ne 0 -or -not (Test-Path $local) -or -not (Test-Path $manifest)) {
        $why = "none published, or not fetched (exit $code): " + (($said -join " ").Trim() -replace "\s+", " ")
    } else {
        $entry = $null
        try { $entry = (Get-Content $manifest -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop)."windows_command_queue.ps1" } catch { }
        $want = [string]$entry.sha256
        $have = (Get-FileHash $local -Algorithm SHA256).Hash.ToLower()
        $tokens = $null; $errors = $null
        if ($BootCommit -and $entry.commit -cne $BootCommit) { $why = "the manifest does not name boot commit $BootCommit" }
        elseif ($want -notmatch '^[0-9a-f]{64}$') { $why = "the manifest names no full SHA-256" }
        elseif ($have -ne $want.ToLower()) { $why = "its SHA-256 $have is not the manifest's $want" }
        elseif ($BootDigest -and $have -cne $BootDigest) { $why = "its SHA-256 differs from the boot digest" }
        else {
            [void][System.Management.Automation.Language.Parser]::ParseFile($local, [ref]$tokens, [ref]$errors)
            if ($errors.Count -gt 0) { $why = "it does not parse: " + $errors[0].Message }
        }
    }
    $signingNonce = Get-Variable -Scope Script -Name SigningQueueExpectedNonce -ValueOnly -ErrorAction SilentlyContinue
    if ($signingNonce) {
        # The stock fallback can consume a bare release marker while signing
        # work is still pending. A signing boot must load its own rendered queue.
        $identity = '$script:SigningQueueNonce = ' + "'" + $signingNonce + "'"
        $identityLine = '^' + [regex]::Escape($identity) + '$'
        if ($why -or -not (Select-String -LiteralPath $local -Pattern $identityLine -CaseSensitive -Quiet)) {
            throw "signing queue for $signingNonce unavailable: $why"
        }
    }
    $chosen = if ($why) { $tree } else { $local }
    if ($why) {
        if ($BootCommit -and ((Get-SentCommit $Src) -cne $BootCommit -or -not (Test-Path -LiteralPath $tree -PathType Leaf))) {
            throw "Cannot load a queue tool for boot commit $BootCommit ($why)"
        }
        if ($BootDigest -and (Get-FileHash -LiteralPath $tree -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() -cne $BootDigest) {
            throw "The tree's queue tool does not match the boot digest ($why)"
        }
        Write-Host "== queue tool: FALLING BACK to this tree's copy ($tree): $why"
    }
    else { Write-Host "== queue tool: the published copy (SHA-256 $have)" }
    Set-Content (Join-Path $State "queue-tool.txt") $chosen
    return $chosen
}

if ($wantNonce -and -not $sentCommit) { throw "The queue loader has a boot nonce without a source commit" }
. (Resolve-QueueTool $gcloud $bucket $src $state $sentCommit (Get-Meta "angelo-queue-sha256" ""))
