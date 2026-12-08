# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Queue and result journal published only by a Studio signing hold.

# The signing queue's Cloud Storage calls run without worker processes, as the release kit's workstation side does.
$env:CLOUDSDK_STORAGE_PROCESS_COUNT = '1'
$env:CLOUDSDK_STORAGE_THREAD_COUNT = '1'

# The bootstrap capture also serves other release steps. Clear the native status
# here so a failed launch cannot inherit the preceding command's exit code.
function Read-AngeloSigningStorage([string]$Gcloud, [string[]]$Arguments) {
    $previous = $global:LASTEXITCODE
    try {
        $global:LASTEXITCODE = $null
        $read = @(Invoke-NativeCapture $Gcloud $Arguments)
        if ($read.Count -eq 1 -and $global:LASTEXITCODE -is [int] -and
            $read[0].Code -is [int] -and $read[0].Code -eq $global:LASTEXITCODE) { return $read[0] }
    } finally { $global:LASTEXITCODE = $previous }
}

# Copies and deletes run in a child PowerShell with a per-call deadline.
# The SDK writes progress to stderr even on a confirmed exit zero.
function Invoke-AngeloSigningStorage([string]$Gcloud, [string[]]$Arguments, [int]$Seconds = 600) {
    $definition = foreach ($name in @('Invoke-NativeCapture', 'Read-AngeloSigningStorage')) {
        (Get-Command $name -CommandType Function -ErrorAction Stop).ScriptBlock.Ast.Extent.Text
    }
    $job = Start-Job -ErrorAction Stop -ScriptBlock {
        param($definition, $gcloud, $arguments)
        . ([scriptblock]::Create($definition))
        Read-AngeloSigningStorage $gcloud $arguments
    } -ArgumentList ($definition -join "`n"), $Gcloud, $Arguments
    try {
        if (-not (Wait-Job $job -Timeout $Seconds -ErrorAction Stop)) {
            Stop-Job $job
            return
        }
        if ($job.State -ne 'Completed') { return }
        $read = @(Receive-Job $job -ErrorAction Stop)
        if ($read.Count -eq 1 -and $read[0].Code -is [int]) { return $read[0] }
    } finally { Remove-Job $job -Force -ErrorAction SilentlyContinue }
}

function Get-AngeloSigningObject([string]$Gcloud, [string]$Uri) {
    $read = Read-AngeloSigningStorage $Gcloud @('storage', 'objects', 'describe', $Uri, '--format=json')
    if (-not $read -or $read.Code -ne 0 -or $read.Err.Count -ne 0) { return }
    try { $record = ($read.Out -join "`n") | ConvertFrom-Json -ErrorAction Stop } catch { return }
    if ("$($record.generation)" -cnotmatch '\A[1-9][0-9]*\z' -or "$($record.metageneration)" -cne '1' -or
        $record.storage_url -cne "${Uri}#$($record.generation)") { return }
    return $record
}

function Get-AngeloSigningQueueListing([string]$Gcloud, [string]$Uri, [switch]$Recursive) {
    $arguments = @('storage', 'ls')
    if ($Recursive) { $arguments += '--recursive' }
    $read = Read-AngeloSigningStorage $Gcloud ($arguments + $Uri)
    if (-not $read) { return }
    if ($read.Code -eq 1 -and $read.Out.Count -eq 0 -and $read.Err.Count -eq 1 -and
        $read.Err[0] -ceq 'ERROR: (gcloud.storage.ls) One or more URLs matched no objects.') {
        return @{ Entries = @() }
    }
    if ($read.Code -eq 0 -and $read.Err.Count -eq 0 -and $read.Out.Count -gt 0 -and $read.Out -cnotcontains '') {
        return @{ Entries = $read.Out }
    }
}

function Get-AngeloSigningQueueTransfer([string]$Gcloud, [string]$Object, [string]$Name) {
    $record = Get-AngeloSigningObject $Gcloud $Object
    if (-not $record) { return }
    $fields = $record.custom_fields
    $label, $transfer = ($Name -split '-')[-2, -1]
    if ($label -cin @('ready', 'repack') -or $script:SigningQueueTransfer -ceq '0') {
        if ($fields -and $fields.PSObject.Properties.Name) { return }
        $fields = [pscustomobject]@{
            'angelo-signing-transfer' = $transfer
            'angelo-signing-request' = '0' * 64
            'angelo-signing-submission' = $transfer
        }
    }
    if (@($fields.PSObject.Properties).Count -ne 3 -or
        $fields.'angelo-signing-transfer' -cne $transfer -or
        $fields.'angelo-signing-request' -cnotmatch '\A[0-9a-f]{64}\z' -or
        $fields.'angelo-signing-submission' -cnotmatch '\A[0-9a-f]{32}\z') { return }
    return @{ Object = $record.storage_url; Generation = [string]$record.generation; Fields = $fields }
}

function Get-AngeloSigningQueueJournal([string]$Work) {
    try {
        $nonce = (Get-Content -LiteralPath 'C:\angelo\state\src.nonce' -Raw -ErrorAction Stop).Trim()
        $cut = (Get-Content -LiteralPath 'C:\angelo\state\sent.commit' -Raw -ErrorAction Stop).Trim()
        $live = Invoke-RestMethod -Headers @{ 'Metadata-Flavor' = 'Google' } -ErrorAction Stop -TimeoutSec 5 -Uri (
            'http://metadata.google.internal/computeMetadata/v1/instance/attributes/angelo-signing-hold')
        if ($nonce -cne $script:SigningQueueNonce -or $cut -cne $script:SigningQueueCut -or $live -cne $nonce) { return }
        $journal = Join-Path $Work "signing-queue-$nonce"
        New-Item -ItemType Directory -Force $journal -ErrorAction Stop | Out-Null
        return $journal
    } catch { Write-Host "== signing queue journal unavailable: $_" }
}

function Start-AngeloSigningQueueCommand([string]$Journal, [string]$Name) {
    # Keep an exclusive claim even if the process stops before sealing its outcome.
    try {
        [IO.File]::Open((Join-Path $Journal "$Name.started"), [IO.FileMode]::CreateNew).Dispose()
        return $true
    } catch { return $false }
}

function Save-AngeloSigningQueueResult([string]$Journal, [string]$Name, $Transfer, [string]$CommandHash, [string]$Log) {
    $fields = $Transfer.Fields
    $logHash = (Get-FileHash -LiteralPath $Log -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $statusHash = (Get-FileHash -LiteralPath "$Log.exit" -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
    $metadata = @(
        "angelo-signing-transfer=$($fields.'angelo-signing-transfer')"
        "angelo-signing-request=$($fields.'angelo-signing-request')"
        "angelo-signing-submission=$($fields.'angelo-signing-submission')"
        "angelo-signing-command-generation=$($Transfer.Generation)"
        "angelo-signing-command-sha256=$CommandHash"
        "angelo-signing-log-sha256=$logHash"
        "angelo-signing-status-sha256=$statusHash"
    )
    $result = @{ Generation = $Transfer.Generation; Metadata = $metadata; LogHash = $logHash; StatusHash = $statusHash }
    $stage = Join-Path $Journal "$Name.partial"
    [IO.File]::WriteAllText($stage, ($result | ConvertTo-Json -Compress))
    [IO.File]::Move($stage, (Join-Path $Journal "$Name.json"))
}

function Test-AngeloSigningQueueSidecar([string]$Gcloud, [string]$Uri, $Metadata, [string]$Digest,
                                       [string]$Generation = "") {
    try {
        $record = Get-AngeloSigningObject $Gcloud $Uri
        if (-not $record -or ($Generation -and [string]$record.generation -cne $Generation) -or
            @($record.custom_fields.PSObject.Properties).Count -ne $Metadata.Count) { return $false }
        foreach ($pair in $Metadata) {
            $key, $value = $pair -split '=', 2
            if ($record.custom_fields.$key -cne $value) { return $false }
        }
        $temp = [IO.Path]::GetTempFileName()
        try {
            $read = Invoke-AngeloSigningStorage $Gcloud @('storage', 'cp', '--quiet', $record.storage_url, $temp)
            return $read -and $read.Code -eq 0 -and
                (Get-FileHash -LiteralPath $temp -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() -ceq $Digest
        } finally { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
    } catch { return $false }
}

function Publish-AngeloSigningQueueSidecar([string]$Gcloud, [string]$Uri, $Metadata, [string]$File, [string]$Digest) {
    if (Test-AngeloSigningQueueSidecar $Gcloud $Uri $Metadata $Digest) { return $true }
    if ((Get-FileHash -LiteralPath $File -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant() -cne $Digest) {
        throw "saved signing queue bytes changed at $File"
    }
    $headers = $Metadata -join ','
    $created = Invoke-AngeloSigningStorage $Gcloud @('storage', 'cp', '--quiet', '--if-generation-match=0',
                                                      "--custom-metadata=$headers", $File, $Uri)
    if (-not $created) { return $false }
    # Read back even when the copy reply was lost. A conflict only counts when
    # the original generation and bytes are actually visible.
    return (Test-AngeloSigningQueueSidecar $Gcloud $Uri $Metadata $Digest)
}

function Remove-AngeloSigningQueueInput([string]$Gcloud, [string]$Uri, [string]$Generation, [string]$Claim) {
    if (Test-Path -LiteralPath "$Claim.conflict") { return $false }
    $listing = Get-AngeloSigningQueueListing $Gcloud $Uri
    if (-not $listing) { return $false }
    if ($listing.Entries.Count -eq 0) {
        return (Test-Path -LiteralPath "$Claim.deleting" -PathType Leaf) -and
            [IO.File]::ReadAllText("$Claim.deleting") -ceq $Generation
    }
    if ($listing.Entries.Count -ne 1 -or $listing.Entries[0] -cne $Uri) { return $false }
    $live = Get-AngeloSigningObject $Gcloud $Uri
    if (-not $live) { return $false }
    if ([string]$live.generation -cne $Generation) {
        [IO.File]::WriteAllText("$Claim.conflict", [string]$live.generation)
        return $false
    }
    # Only an observed native attempt allows later absence to resolve this delete.
    [IO.File]::WriteAllText("$Claim.deleting", "pending:$Generation")
    $removed = Invoke-AngeloSigningStorage $Gcloud @('storage', 'rm', '--quiet', "--if-generation-match=$Generation", $Uri)
    if (-not $removed) { return $false }
    # Both shapes of the Cloud SDK's definite rejections: `ERROR: HTTPError 412: ...` (current releases print no
    # command prefix) and the no-match line, which current releases word as "The following URLs matched no objects".
    $rejected = ('^ERROR: (\(gcloud\.storage\.rm\) )?(HTTPError (404|412):|One or more URLs matched no objects\.$|' +
                 'The following URLs matched no objects or files:$)')
    if ($removed.Code -ne 0 -and @($removed.Lines -cmatch $rejected).Count) {
        [IO.File]::WriteAllText("$Claim.conflict", $Generation)
        return $false
    }
    [IO.File]::WriteAllText("$Claim.deleting", $Generation)
    $listing = Get-AngeloSigningQueueListing $Gcloud $Uri
    return $listing -and $listing.Entries.Count -eq 0
}

function Resume-AngeloSigningQueueResults([string]$Gcloud, [string]$Bucket, [string]$Journal, [string]$Logs) {
    foreach ($file in (Get-ChildItem -LiteralPath $Journal -Filter '*.json' -File -ErrorAction Stop)) {
        $name = $file.BaseName
        if (-not (Test-AngeloSigningCommandName $name)) { continue }
        try {
            $result = Get-Content -LiteralPath $file.FullName -Raw -ErrorAction Stop | ConvertFrom-Json -ErrorAction Stop
            if (-not (Test-Path -LiteralPath (Join-Path $Journal "$name.started") -PathType Leaf) -or
                $result.Generation -cnotmatch '\A[1-9][0-9]*\z') { throw 'invalid saved queue generation' }
            $object = "gs://$Bucket/cmd/$name.ps1"
            $log = Join-Path $Logs "cmd-cmd-$name.log"
            $uri = "gs://$Bucket/cmd-out/cmd-cmd-$name.log"
            $metadata = $result.Metadata
            $logReady = Publish-AngeloSigningQueueSidecar $Gcloud $uri $metadata $log $result.LogHash
            $statusReady = Publish-AngeloSigningQueueSidecar $Gcloud "$uri.exit" $metadata "$log.exit" $result.StatusHash
            if ($logReady -and $statusReady -and (Remove-AngeloSigningQueueInput $Gcloud $object $result.Generation (Join-Path $Journal $name)) -and
                (Publish-AngeloSigningQueueSidecar $Gcloud "$uri.consumed" $metadata "$log.exit" $result.StatusHash)) {
                [IO.File]::Move($file.FullName, (Join-Path $Journal "$name.done"))
            }
        } catch { Write-Host "== signing queue result unresolved for ${name}: $_" }
    }
}

function Test-AngeloSigningCommandName([string]$Name) {
    return $Name -cmatch ('\A' + $script:SigningQueueSlug + '-(ready|repack|verify|bp|rec)-[0-9a-f]{32}\z')
}

function Test-AngeloSigningQueueDrained([string]$Gcloud, [string]$Bucket, [string]$Journal) {
    $listing = Get-AngeloSigningQueueListing $Gcloud "gs://$Bucket/cmd/" -Recursive
    if (-not $listing -or $listing.Entries.Count -ne 0) { return $false }
    foreach ($file in Get-ChildItem -LiteralPath $Journal -Force -ErrorAction Stop) {
        if ($file.PSIsContainer) { return $false }
        if ($file.Name -ceq 'release-deleted') { continue }
        $name = $file.BaseName
        if (-not (Test-AngeloSigningCommandName $name) -or $file.Extension -cnotin @('.started', '.deleting', '.done') -or
            -not (Test-Path -LiteralPath (Join-Path $Journal "$name.started") -PathType Leaf) -or
            -not (Test-Path -LiteralPath (Join-Path $Journal "$name.done") -PathType Leaf)) { return $false }
    }
    return $true
}

function Invoke-AngeloSigningQueue([string]$Gcloud, [string]$Bucket, [string]$Journal, [string]$Logs, [string]$Work,
                                    [string]$Shell) {
    Resume-AngeloSigningQueueResults $Gcloud $Bucket $Journal $Logs
    $listing = Get-AngeloSigningQueueListing $Gcloud "gs://$Bucket/cmd/" -Recursive
    if (-not $listing) { return }
    $sealed = $false
    foreach ($object in ($listing.Entries | Sort-Object)) {
        $name = [IO.Path]::GetFileNameWithoutExtension(($object -split '/')[-1])
        if (-not (Test-AngeloSigningCommandName $name) -or $object -cne "gs://$Bucket/cmd/$name.ps1" -or
            (Test-Path -LiteralPath (Join-Path $Journal "$name.started"))) { continue }
        $transfer = Get-AngeloSigningQueueTransfer $Gcloud $object $name
        if (-not $transfer) { continue }
        $local = Join-Path $Work "$name-$([guid]::NewGuid().ToString('N')).ps1"
        try {
            $global:LASTEXITCODE = $null
            $why = Get-QueuedCommand $Gcloud $transfer.Object $local
            if ($why) { Write-QueueProblem $Gcloud $Bucket 'cmd' "$name ${why}"; continue }
            if ($global:LASTEXITCODE -isnot [int] -or $global:LASTEXITCODE -ne 0) { continue }
            $commandHash = (Get-FileHash -LiteralPath $local -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
            # A removed or replaced input must not launch from a stale fetch.
            $live = Get-AngeloSigningQueueTransfer $Gcloud $object $name
            if (-not $live -or $live.Object -cne $transfer.Object) { continue }
            if (-not (Start-AngeloSigningQueueCommand $Journal $name)) { continue }
            New-Item -ItemType Directory -Force $Logs -ErrorAction Stop | Out-Null
            $log = Join-Path $Logs "cmd-cmd-$name.log"
            Write-Host "== remote command cmd/$name ($(Get-Date -Format o))"
            $hidden = if ($env:OS -eq "Windows_NT") { @{ WindowStyle = "Hidden" } } else { @{} }
            $process = Start-Process $Shell -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$local`"" `
                -RedirectStandardOutput $log -RedirectStandardError "$log.err" -PassThru -ErrorAction Stop @hidden
            $null = $process.Handle
            if (-not $process.WaitForExit(150 * 60000)) {
                & taskkill.exe /T /F /PID $process.Id 2>&1 | Out-Null
                Add-Content -LiteralPath $log 'TIMED OUT after 150 minutes' -ErrorAction Stop
            }
            $process.WaitForExit()
            if (Test-Path -LiteralPath "$log.err") {
                Get-Content -LiteralPath "$log.err" -ErrorAction Stop | Add-Content -LiteralPath $log -ErrorAction Stop
                Remove-Item -LiteralPath "$log.err" -ErrorAction SilentlyContinue
            }
            if ($null -eq $process.ExitCode) { throw 'no native queue exit code' }
            Set-Content -LiteralPath "$log.exit" -Value ([string]$process.ExitCode) -ErrorAction Stop
            Save-AngeloSigningQueueResult $Journal $name $transfer $commandHash $log
            $sealed = $true
        } catch { Write-Host "== signing queue could not seal result for ${name}: $_" }
        finally { Remove-Item -LiteralPath $local -Force -ErrorAction SilentlyContinue }
    }
    if ($sealed) { Resume-AngeloSigningQueueResults $Gcloud $Bucket $Journal $Logs }
}

function Wait-QueuedCommands([string]$Gcloud, [string]$Bucket, [string]$Prefix, [string]$Logs, [string]$Work,
                             [int]$IdleMinutes, [string]$Shell = 'powershell.exe') {
    if ($Prefix -cne 'cmd') {
        Wait-OrdinaryQueuedCommands $Gcloud $Bucket $Prefix $Logs $Work $IdleMinutes
        return
    }
    $deadline = (Get-Date).AddMinutes($IdleMinutes)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        while ((Get-Date) -lt $deadline) {
            try {
                $journal = Get-AngeloSigningQueueJournal $Work
                if ($journal) {
                    [void](Invoke-AngeloSigningQueue $Gcloud $Bucket $journal $Logs $Work $Shell)
                    if ((Get-Date) -lt $deadline -and (Test-AngeloSigningQueueDrained $Gcloud $Bucket $journal) -and
                        (Get-AngeloSigningQueueJournal $Work) -ceq $journal -and
                        (Complete-AngeloSigningRelease $Gcloud $Bucket $journal)) {
                        Write-Host '== cmd released'
                        return
                    }
                }
            } catch { Write-Host "== signing queue poll unresolved: $_" }
            Start-Sleep -Seconds 15
        }
        Write-Host '== signing queue retired incomplete: no confirmed drain before the hold deadline'
    } finally { $ErrorActionPreference = $old }
}
