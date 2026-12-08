# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

function Assert-OrdinarySystem {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    if ($sid -cne 'S-1-5-18' -or (Get-Process -Id $PID -ErrorAction Stop).SessionId -ne 0) {
        throw 'Ordinary settlement requires LocalSystem in session zero'
    }
}

function Confirm-OrdinaryAuthority($Proof, [string]$Operation, [string]$Name, [string]$Value, [byte[]]$Record) {
    if ($Proof.Revision -cne '2' -or $Proof.Authority -isnot [scriptblock] -or $Proof.InstanceId -cnotmatch '\A[1-9][0-9]*\z') {
        throw 'Ordinary runtime authority is unavailable'
    }
    if ($Operation -ceq 'producer') {
        Assert-OrdinarySystem
        if (-not $Record) {
            $Record = if ($Name -ceq 'ready') { $script:OrdinaryEncoding.GetBytes($Value) } else {
                [IO.File]::ReadAllBytes((Join-Path $Proof.Dir "$Name.json"))
            }
        }
    }
    $accepted = & $Proof.Authority $Proof $Operation $Name $Value $Record
    if ($accepted -isnot [bool] -or -not $accepted) { throw "Unproven ordinary $Operation for $Name" }
}

function Publish-OrdinaryReleaseArtifacts($Proof, [string]$Directory, [string]$MsiName) {
    Assert-OrdinarySystem
    foreach ($path in $Proof.Root, (Split-Path -Parent $Directory), $Directory) {
        Assert-OrdinaryPath $path $true
    }
    $paths = [ordered]@{
        release_manifest = 'angelo-release-build.json'
        release_results = 'release-results.json'
        msi = $MsiName
    }
    $pins = [ordered]@{}
    $Proof.ReleasePaths = @()
    foreach ($key in $paths.Keys) {
        $leaf = $paths[$key]
        $local = Join-Path $Directory $leaf
        Assert-OrdinaryPath $local $false
        $private = Join-Path $Proof.Dir $leaf
        [IO.File]::Copy($local, $private)
        if ($key -ceq 'msi' -and (Get-OrdinaryHash $private) -cne $Proof.Context.candidate_sha256) {
            throw 'The release MSI changed before producer publication'
        }
        $pins[$key] = Publish-OrdinaryObject $Proof $leaf $private "gs://$($Proof.Bucket)/result/release/$leaf"
        $Proof.ReleasePaths += "release/$leaf"
    }
    $manifest = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText((Join-Path $Proof.Dir $paths.release_manifest)))
    if ($manifest.source_commit -cne $Proof.Context.source_commit -or $manifest.msi.name -cne $MsiName -or
        $manifest.msi.sha256 -cne $pins.msi.sha256) { throw 'The release manifest changed before producer publication' }
    return $pins
}

function Publish-OrdinaryT4Inventory($Proof) {
    Assert-OrdinarySystem
    $inputDir = Join-Path $Proof.Dir 't4-input'
    Assert-OrdinaryPath $inputDir $true $true
    $leaf = 't4-artifacts.json'
    $inputPath = Join-Path $inputDir $leaf
    Assert-OrdinaryPath $inputPath $false $true $Proof.DesktopSid
    $inventoryPath = Join-Path $Proof.Dir $leaf
    New-OrdinaryFile $inventoryPath ([IO.File]::ReadAllBytes($inputPath))
    $inventory = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($inventoryPath)) -ErrorAction Stop
    $context = $Proof.Context
    $tag = "t4-gpu-$($context.request)"
    $root = "gs://$($Proof.Bucket)/cmd-out/$tag-$($context.source_commit.Substring(0, 12))"
    $files = @('gui-summary.json', 'gui-summary.txt', 'summary.json', 'summary.txt', 'gpu-backend.json')
    if ($inventory.schema -isnot [int] -or $inventory.schema -ne 1 -or $inventory.commit -cne $context.source_commit -or
        $inventory.tag -cne $tag -or @($inventory.files.PSObject.Properties).Count -ne $files.Count) {
        throw 'Wrong T4 inventory context or file set'
    }
    foreach ($name in $files) {
        $entry = @($inventory.files.PSObject.Properties | Where-Object Name -CEQ $name)
        if ($entry.Count -ne 1 -or $entry[0].Value -isnot [string] -or $entry[0].Value -cnotmatch '\A[0-9a-f]{64}\z') {
            throw "T4 inventory does not bind $name"
        }
        $uri = "$root/$name"
        $path = Join-Path $Proof.Dir $name
        Read-OrdinaryObject $Proof $uri (Get-OrdinaryGeneration $Proof $uri) $entry[0].Value $path -CheckAcl
        if ($name -ceq 'gpu-backend.json' -and
            (ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($path)) -ErrorAction Stop).backend -cne 'VULKAN') {
            throw 'T4 did not draw with Vulkan'
        }
    }
    return [ordered]@{ t4_inventory = Publish-OrdinaryObject $Proof $leaf $inventoryPath "$root/$leaf" }
}

function Publish-OrdinaryFinishConsumption($Proof, $Terminal, [string]$Authorization) {
    Assert-OrdinarySystem
    Assert-OrdinaryOwner $Proof
    if ((Format-OrdinaryPin $Proof $Terminal) -cne $Authorization -or
        (Get-Meta 'angelo-ordinary-finish') -cne $Authorization) { throw 'Finish authorization changed before consumption' }
    $record = Get-OrdinaryRecord $Proof 'finish_consumed'
    $record.schema = 2
    $record.terminal = $Terminal
    $record.authorization = $Authorization
    $path = Join-Path $Proof.Dir 'finish_consumed.json'
    Write-OrdinaryRecord $path $record
    $pin = Publish-OrdinaryObject $Proof 'finish_consumed.json' $path
    Publish-OrdinaryAttribute $Proof 'finish_consumed' (Format-OrdinaryPin $Proof $pin)
    $Proof.FinishConsumed = $pin
}

function Request-OrdinaryShutdown($Proof) {
    Assert-OrdinarySystem
    Assert-OrdinaryOwner $Proof
    if (-not $Proof.FinishConsumed -or (Get-Meta 'angelo-stop-when-done') -cne '1') {
        throw 'Owned native shutdown is unavailable'
    }
    Confirm-OrdinaryAuthority $Proof 'shutdown_request' 'finish_consumed' (Format-OrdinaryPin $Proof $Proof.FinishConsumed)
    Stop-Computer -Force -ErrorAction Stop
}
