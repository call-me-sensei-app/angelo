# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# ANGELO_WINDOWS_ORDINARY_PROOF=1
# ANGELO_WINDOWS_ORDINARY_TERMINAL_SCHEMA=2
# Loaded from the verified source. Only the explicit ordinary capability uses these functions.
$script:OrdinaryEncoding = [Text.UTF8Encoding]::new($false, $true)

function Get-OrdinaryHash([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
}

function New-OrdinaryFile([string]$Path, [byte[]]$Bytes) {
    $file = [IO.File]::Open($Path, 'CreateNew', 'Write', 'None')
    try { $file.Write($Bytes, 0, $Bytes.Length); $file.Flush($true) }
    finally { $file.Dispose() }
}

function Get-OrdinaryJson($Record) {
    ConvertTo-Json -InputObject $Record -Depth 6 -Compress
}

function Write-OrdinaryRecord([string]$Path, $Record) {
    New-OrdinaryFile $Path ($script:OrdinaryEncoding.GetBytes((Get-OrdinaryJson $Record)))
}

function Get-OrdinaryInstanceValue([string]$Path) {
    [string](Invoke-RestMethod -TimeoutSec 5 -ErrorAction Stop -Headers @{ 'Metadata-Flavor' = 'Google' } -Uri (
        "http://metadata.google.internal/computeMetadata/v1/$Path"))
}

function Get-OrdinaryContext([string]$Root, [string]$Bucket, [string]$Source, [string]$Gcloud) {
    $config = Get-Meta 'angelo-ordinary-proof' '-'
    if ($config -ceq '-') { return }
    if ($config -cnotmatch '\A(release|t4-desktop|t4-system)\|([0-9a-f]{40})\|(-|[0-9a-f]{64})\z') {
        throw 'Invalid ordinary proof metadata'
    }
    $mode, $candidate, $sha = $Matches[1], $Matches[2], $Matches[3]
    $nonce = Get-Meta 'angelo-src-nonce'
    $commit = Get-Meta 'angelo-src-commit'
    $lock = Get-Meta 'angelo-lock'
    $lease = Get-Meta 'angelo-lock-generation'
    $stages = Get-Meta 'angelo-stages'
    $revision = Get-Meta 'angelo-ordinary-terminal-schema' '-'
    if ($nonce -cnotmatch '\A[0-9]+-[0-9]+-[0-9a-f]{32}\z' -or
        $commit -cnotmatch '\A[0-9a-f]{40}\z' -or $lease -cnotmatch '\A[1-9][0-9]*\z' -or
        $lock -cnotmatch '\A(cut220-[A-Za-z0-9._-]{1,53}) [0-9]+ [^\s|]+\z' -or
        $Bucket -cnotmatch '\A[a-z0-9._-]+\z' -or (Get-SentCommit $Source) -cne $commit -or
        $revision -cnotin '-', '2' -or (Get-Meta 'angelo-named-t4-command' '') -or
        ($mode -ceq 'release' -and ($stages -cne 'release' -or $candidate -cne $commit -or $sha -cne '-')) -or
        ($mode -ceq 't4-desktop' -and ($stages -cne 'gui' -or $sha -ceq '-')) -or
        ($mode -ceq 't4-system' -and ($stages -cne 'none' -or $sha -ceq '-'))) {
        throw 'Ordinary proof context disagrees with this boot'
    }
    $request = $lock.Split(' ')[0]
    $boot = (Get-CimInstance Win32_OperatingSystem -ErrorAction Stop).LastBootUpTime.ToUniversalTime().Ticks.ToString()
    $context = [ordered]@{
        mode = $mode; request = $request; boot_nonce = $nonce; boot_id = $boot
        source_commit = $commit; lease_generation = $lease; candidate_commit = $candidate; candidate_sha256 = $sha
    }
    $p = @{
        Root = $Root; Bucket = $Bucket; Gcloud = $Gcloud; Config = $config
        Context = $context; Lock = $lock; Dir = (Join-Path $env:ProgramFiles "AngeloOrdinaryProof\$nonce\$boot")
        Url = "gs://$Bucket/ordinary-proof/v1/$nonce/$boot"; Attribute = "angelo-ordinary-v1/$nonce"
        Revision = $revision
        InstanceId = Get-OrdinaryInstanceValue 'instance/id'
        LeaseRecord = (@((Get-OrdinaryInstanceValue 'project/project-id'), ((Get-OrdinaryInstanceValue 'instance/zone') -split '/')[-1],
                        (Get-OrdinaryInstanceValue 'instance/name'), $Bucket, 'receipt', $commit, $nonce, $lock) -join '|')
    }
    Assert-OrdinaryOwner $p
    return $p
}

function Assert-OrdinaryOwner($Proof) {
    $c = $Proof.Context
    if ((Get-Meta 'angelo-ordinary-proof') -cne $Proof.Config -or
        (Get-Meta 'angelo-ordinary-terminal-schema' '-') -cne $Proof.Revision -or
        (Get-Meta 'angelo-src-nonce') -cne $c.boot_nonce -or (Get-Meta 'angelo-src-commit') -cne $c.source_commit -or
        (Get-Meta 'angelo-lock') -cne $Proof.Lock -or (Get-Meta 'angelo-lock-generation') -cne $c.lease_generation -or
        (Get-Meta 'angelo-bucket') -cne $Proof.Bucket -or
        (Get-Meta 'angelo-dispatch-failed') -or (Get-Meta 'angelo-named-t4-command' '')) {
        throw 'Ordinary proof owner changed'
    }
    $url = "gs://$($Proof.Bucket)/angelo-windows-lease"
    $fields = @(Invoke-OrdinaryNative $Proof @('storage','cat',"$url#$($c.lease_generation)"))
    if ($fields.Count -ne 1 -or $fields[0] -cne $Proof.LeaseRecord -or
        (Get-OrdinaryGeneration $Proof $url) -cne $c.lease_generation) {
        throw 'Ordinary proof lease is unavailable'
    }
}

function Assert-OrdinaryPath([string]$Path, [bool]$Directory, [bool]$Private = $false, [string]$DesktopSid = '') {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    if ($item.PSIsContainer -ne $Directory -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Unexpected ordinary proof path $Path"
    }
    $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
    $raw = [Security.AccessControl.RawSecurityDescriptor]::new($acl.GetSecurityDescriptorBinaryForm(), 0)
    $trusted = @('S-1-5-18', 'S-1-5-32-544')
    if (-not $Private) { $trusted += 'S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464' } # TrustedInstaller
    if ($Private -and $DesktopSid) { $trusted += $DesktopSid }
    # The volume root can allow creation of new entries. Protect existing path components from replacement.
    $mask = if ($Private) { -1 } elseif ($item.Parent) { 0x500D0156 } else { 0x500D0150 }
    if ($null -eq $raw.DiscretionaryAcl -or $raw.Owner.Value -notin $trusted) { throw "Unprotected proof path $Path" }
    foreach ($ace in $raw.DiscretionaryAcl) {
        if ($ace -isnot [Security.AccessControl.QualifiedAce]) { throw "Unknown ACL on $Path" }
        if ($ace.AceQualifier -eq 'AccessAllowed' -and $ace.SecurityIdentifier.Value -notin $trusted -and
            -not ($ace.AceFlags -band [Security.AccessControl.AceFlags]::InheritOnly) -and ($ace.AccessMask -band $mask)) {
            throw "Untrusted replacement access to $Path"
        }
    }
}

function Initialize-OrdinaryDirectory($Proof, [switch]$ExistingOnly) {
    $base = Join-Path $env:ProgramFiles 'AngeloOrdinaryProof'
    Assert-OrdinaryPath ([IO.Path]::GetPathRoot($base)) $true
    Assert-OrdinaryPath $env:ProgramFiles $true
    foreach ($path in $base, (Split-Path -Parent $Proof.Dir), $Proof.Dir) {
        if (-not (Test-Path -LiteralPath $path)) {
            if ($ExistingOnly) { throw "Missing SYSTEM proof path $path" }
            Assert-OrdinarySystem
            $acl = [Security.AccessControl.DirectorySecurity]::new()
            $acl.SetSecurityDescriptorSddlForm('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)')
            [void][IO.Directory]::CreateDirectory($path, $acl)
        }
        Assert-OrdinaryPath $path $true $true
    }
}

function Invoke-OrdinaryNative($Proof, [string[]]$Arguments) {
    $result = Invoke-NativeCapture $Proof.Gcloud $Arguments
    if ($result.Code -ne 0) { throw "Ordinary proof transport failed ($($result.Code)): $($result.Text)" }
    $result.Out
}

function Get-OrdinaryObject($Proof, [string]$Uri) {
    $rows = @(Invoke-OrdinaryNative $Proof @('storage','objects','describe',$Uri,'--raw','--format=json'))
    $object = ConvertFrom-Json -InputObject ($rows -join "`n") -ErrorAction Stop
    $name = "gs://$($object.bucket)/$($object.name)"
    if ($object -isnot [pscustomobject] -or [string]$object.generation -cnotmatch '\A[1-9][0-9]*\z' -or
        [string]$object.contentEncoding -cnotin '', 'identity' -or
        ($Uri -cne $name -and $Uri -cne "$name#$($object.generation)")) { throw "Wrong object: $Uri" }
    return $object
}

function Get-OrdinaryGeneration($Proof, [string]$Uri) {
    [string](Get-OrdinaryObject $Proof $Uri).generation
}

function Read-OrdinaryObject($Proof, [string]$Uri, [string]$Generation, [string]$Hash, [string]$Path, [switch]$CheckAcl) {
    if ((Get-OrdinaryGeneration $Proof "$Uri#$Generation") -cne $Generation -or
        (Get-OrdinaryGeneration $Proof $Uri) -cne $Generation) { throw "Generation changed: $Uri" }
    Invoke-OrdinaryNative $Proof @('storage','cp','--quiet',"$Uri#$Generation",$Path) | Out-Null
    if ($CheckAcl) { Assert-OrdinaryPath $Path $false $true $Proof.DesktopSid }
    if ((Get-OrdinaryHash $Path) -cne $Hash -or (Get-OrdinaryGeneration $Proof $Uri) -cne $Generation) {
        throw "Readback changed: $Uri"
    }
}

function Get-OrdinaryTicket($Proof, [string]$Uri, [string]$Ticket) {
    $object = Get-OrdinaryObject $Proof $Uri
    if ([string]$object.metageneration -cne '1' -or $object.metadata.'angelo-proof-ticket' -cne $Ticket) {
        throw "Publication origin is unavailable: $Uri"
    }
    [string]$object.generation
}

function Publish-OrdinaryObject($Proof, [string]$Name, [string]$Path, [string]$Uri = '') {
    Assert-OrdinaryOwner $Proof
    if (-not $Uri) { $Uri = "$($Proof.Url)/$Name" }
    Assert-OrdinaryPath $Path $false $true $Proof.DesktopSid
    $hash = Get-OrdinaryHash $Path
    $intent = Join-Path $Proof.Dir "$Name.intent"
    $receipt = Join-Path $Proof.Dir "$Name.generation"
    $prior = Test-Path -LiteralPath $intent
    if ($prior) {
        Assert-OrdinaryPath $intent $false $true $Proof.DesktopSid
        $saved = [IO.File]::ReadAllText($intent)
        if ($saved -cnotmatch "\A([0-9a-f]{32})\|$hash\z") { throw "Different publication is already pending: $Name" }
        $ticket = $Matches[1]
        if (-not (Test-Path -LiteralPath $receipt -PathType Leaf)) { throw "Original creation is unconfirmed: $uri" }
    } else {
        $ticket = [guid]::NewGuid().ToString('N')
        New-OrdinaryFile $intent ($script:OrdinaryEncoding.GetBytes("$ticket|$hash"))
        # An uncertain reply leaves the exact intent and bytes for read-only reconciliation.
        $create = Invoke-NativeCapture $Proof.Gcloud @('storage','cp','--quiet','--if-generation-match=0',
            '--print-created-message',"--custom-metadata=angelo-proof-ticket=$ticket",$Path,$uri)
        if ($create.Code -ne 0) { throw "Unconfirmed publication: $uri" }
        $output = @($create.Lines)
        $created = @($output | Where-Object { $_.StartsWith('Created:', [StringComparison]::Ordinal) })
        $pattern = '\ACreated: ' + [regex]::Escape($uri) + '#([1-9][0-9]*)\z'
        if ($created.Count -ne 1 -or $created[0] -cnotmatch $pattern) { throw "Unconfirmed create: $uri" }
        $acknowledged = $Matches[1]
        New-OrdinaryFile $receipt ($script:OrdinaryEncoding.GetBytes($acknowledged))
    }
    Assert-OrdinaryPath $receipt $false $true $Proof.DesktopSid
    $generation = [IO.File]::ReadAllText($receipt)
    if ($generation -cnotmatch '\A[1-9][0-9]*\z' -or (Get-OrdinaryTicket $Proof $uri $ticket) -cne $generation) {
        throw "Create generation changed: $uri"
    }
    $check = Join-Path $Proof.Dir ("readback-" + [guid]::NewGuid().ToString('N'))
    try {
        Read-OrdinaryObject $Proof $uri $generation $hash $check -CheckAcl
        if ((Get-OrdinaryTicket $Proof "$uri#$generation" $ticket) -cne $generation -or
            (Get-OrdinaryTicket $Proof $uri $ticket) -cne $generation) { throw "Create origin changed: $uri" }
    } finally { Remove-Item -LiteralPath $check -Force -ErrorAction SilentlyContinue }
    return [ordered]@{ generation = $generation; ticket = $ticket; sha256 = $hash }
}

function Get-OrdinaryRecord($Proof, [string]$Kind) {
    $record = [ordered]@{ schema = 1; kind = $Kind }
    foreach ($key in $Proof.Context.Keys) { $record[$key] = $Proof.Context[$key] }
    return $record
}

function Publish-OrdinaryAttribute($Proof, [string]$Kind, [string]$Body, [byte[]]$Record) {
    Assert-OrdinaryOwner $Proof
    New-OrdinaryFile (Join-Path $Proof.Dir "attribute-$Kind.intent") ($script:OrdinaryEncoding.GetBytes($Body))
    Confirm-OrdinaryAuthority $Proof 'producer' $Kind $Body $Record
    $uri = "http://metadata.google.internal/computeMetadata/v1/instance/guest-attributes/$($Proof.Attribute)-$Kind"
    $options = @{ UseBasicParsing = $true; Uri = $uri; Headers = @{ 'Metadata-Flavor' = 'Google' }
                  TimeoutSec = 5; ErrorAction = 'Stop' }
    $null = Invoke-WebRequest @options -Method Put -Body $Body -ContentType 'text/plain; charset=utf-8'
    $content = (Invoke-WebRequest @options).Content
    if ($content -is [byte[]]) { $content = $script:OrdinaryEncoding.GetString($content) }
    if ($content -cne $Body) { throw "Guest evidence readback differs: $Kind" }
}

function Format-OrdinaryPin($Proof, $Pin) {
    "$($Proof.Context.boot_id)|$($Pin.generation)|$($Pin.ticket)|$($Pin.sha256)"
}

function Wait-OrdinaryMetadata([string]$Key, [string]$Pattern, [int]$Minutes) {
    $deadline = [DateTime]::UtcNow.AddMinutes($Minutes)
    do {
        $value = Get-Meta $Key '-'
        if ($value -cne '-') {
            if ($value -cnotmatch $Pattern) { throw "Wrong boot or proof in $Key" }
            return $value
        }
        Start-Sleep -Seconds 10
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $Key"
}

function Save-OrdinaryValidation($Proof, [int]$ExitCode) {
    Assert-OrdinarySystem
    if ($ExitCode -ne 0) { throw "Ordinary validation failed: $ExitCode" }
    Initialize-OrdinaryDirectory $Proof
    Write-OrdinaryRecord (Join-Path (Split-Path -Parent $Proof.Dir) 'validation.json') ([ordered]@{
        owner = $Proof.Lock; nonce = $Proof.Context.boot_nonce; lease = $Proof.Context.lease_generation
        source = $Proof.Context.source_commit; boot = $Proof.Context.boot_id; exit = $ExitCode
    })
}

function Get-OrdinaryValidateExit($Proof, [string]$State) {
    Initialize-OrdinaryDirectory $Proof
    $path = Join-Path (Split-Path -Parent $Proof.Dir) 'validation.json'
    Assert-OrdinaryPath $path $false $true
    $record = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($path)) -ErrorAction Stop
    $raw = [IO.File]::ReadAllText((Join-Path $State 'validate.exit'))
    $boot = if ($Proof.Context.mode -ceq 't4-desktop') { $Proof.SetupBoot } else { $Proof.Context.boot_id }
    if ($raw -cnotmatch '\A0(?:\r?\n)?\z' -or $record.exit -cne 0 -or
        $record.owner -cne $Proof.Lock -or $record.nonce -cne $Proof.Context.boot_nonce -or
        $record.lease -cne $Proof.Context.lease_generation -or $record.source -cne $Proof.Context.source_commit -or
        -not $boot -or $record.boot -cne $boot) {
        throw 'Owned validation exit is unavailable or failed'
    }
    return 0
}

function Start-OrdinaryReady($Proof, [string]$State) {
    Assert-OrdinarySystem
    $null = Get-OrdinaryValidateExit $Proof $State
    if ($Proof.Context.mode -ceq 'release') {
        $dir = Join-Path $Proof.Root 'results\release'
        $manifest = Get-Content -LiteralPath (Join-Path $dir 'angelo-release-build.json') -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
        if ($manifest.source_commit -cne $Proof.Context.source_commit -or
            $manifest.msi.name -cnotmatch '\A[A-Za-z0-9_][A-Za-z0-9._-]*\.msi\z' -or $manifest.msi.sha256 -cnotmatch '\A[0-9a-f]{64}\z' -or
            (Get-OrdinaryHash (Join-Path $dir $manifest.msi.name)) -cne $manifest.msi.sha256) {
            throw 'The validated release does not have the exact candidate'
        }
        $Proof.Context.candidate_sha256 = $manifest.msi.sha256
        if ($Proof.Revision -ceq '2') { $Proof.Artifacts = Publish-OrdinaryReleaseArtifacts $Proof $dir $manifest.msi.name }
    } elseif ($Proof.Revision -ceq '2') {
        $null = New-Item -ItemType Directory -Path (Join-Path $Proof.Dir 't4-input') -ErrorAction Stop
    }
    # One readiness declaration per source nonce, even after an unexpected restart.
    $body = Get-OrdinaryJson (Get-OrdinaryRecord $Proof 'ready')
    New-OrdinaryFile (Join-Path (Split-Path -Parent $Proof.Dir) 'ready.intent') ($script:OrdinaryEncoding.GetBytes($body))
    Publish-OrdinaryAttribute $Proof 'ready' $body
    $pending = Join-Path $Proof.Dir 'ready.pending'
    New-OrdinaryFile $pending ($script:OrdinaryEncoding.GetBytes($body))
    [IO.File]::Move($pending, (Join-Path $Proof.Dir 'ready.json'))
}

function Publish-OrdinaryFreeze($Proof, $Command, [string]$Log) {
    $c = $Proof.Context
    $prefix = "gs://$($Proof.Bucket)/frozen/$($c.source_commit)/"
    $lines = @(Get-Content -LiteralPath $Log -ErrorAction Stop)
    $sum, $pin, $pass = @(), @(), @()
    for ($index = 0; $index -lt $lines.Count; $index++) {
        switch -CaseSensitive -Regex ($lines[$index]) {
            '^\[[0-9:]+\] sum .*  manifest\.json$' { $sum += $index }
            '^\[[0-9:]+\] freeze manifest ' { $pin += $index }
            '^\[[0-9:]+\] PASS freeze: ' { $pass += $index }
        }
    }
    if ($sum.Count -ne 1 -or $pin.Count -ne 1 -or $pass.Count -ne 1 -or $sum[0] -ge $pin[0] -or
        $pin[0] -ge $pass[0] -or $lines[$pass[0]] -cnotmatch ('^\[[0-9:]+\] PASS freeze: ' + [regex]::Escape($prefix) + '$') -or
        $lines[$pin[0]] -cnotmatch '^\[[0-9:]+\] freeze manifest ([1-9][0-9]*) ([0-9a-f]{64})$') {
        throw 'The checked freeze transcript did not commit one manifest generation and digest'
    }
    $generation, $hash = $Matches[1], $Matches[2]
    if ($lines[$sum[0]] -cnotmatch "^\[[0-9:]+\] sum $hash  manifest\.json$") { throw 'Freeze transcript digests differ' }
    $uri = $prefix + 'manifest.json'
    $raw = Join-Path $Proof.Dir 'freeze-manifest.json'
    Read-OrdinaryObject $Proof $uri $generation $hash $raw -CheckAcl
    $parsed = Get-Content -LiteralPath $raw -Raw -Encoding UTF8 -ErrorAction Stop | ConvertFrom-Json
    if ($parsed.commit -cne $c.source_commit -or $parsed.msi.sha256 -cne $c.candidate_sha256) {
        throw 'The freeze manifest does not bind this candidate'
    }
    $record = Get-OrdinaryRecord $Proof 'freeze'
    $record.command = $Command
    $record.manifest = [ordered]@{ generation = $generation; sha256 = $hash }
    $record.raw_manifest = Publish-OrdinaryObject $Proof 'freeze-manifest.json' $raw
    $path = Join-Path $Proof.Dir 'freeze.json'
    Write-OrdinaryRecord $path $record
    Publish-OrdinaryObject $Proof 'freeze.json' $path
}

function Invoke-OrdinaryCommand($Proof, [int]$Minutes, [string]$Shell = 'powershell.exe') {
    $boot = $Proof.Context.boot_id
    $value = Wait-OrdinaryMetadata 'angelo-ordinary-command' "\A$boot\|[1-9][0-9]*\|[0-9a-f]{32}\|[0-9a-f]{64}\z" $Minutes
    $ignore, $generation, $ticket, $hash = $value.Split('|')
    Assert-OrdinaryOwner $Proof
    Confirm-OrdinaryAuthority $Proof 'controller' 'angelo-ordinary-command' $value
    $uri = "$($Proof.Url)/command.ps1"
    $local = Join-Path $Proof.Dir 'command.ps1'
    # Never dispatch again after a started or interrupted attempt.
    New-OrdinaryFile (Join-Path $Proof.Dir 'dispatch.intent') ($script:OrdinaryEncoding.GetBytes($value))
    if ((Get-OrdinaryTicket $Proof $uri $ticket) -cne $generation) { throw 'Command origin changed' }
    Read-OrdinaryObject $Proof $uri $generation $hash $local -CheckAcl
    $file = [IO.File]::Open($local, 'Open', 'Read', 'Read')
    $log = Join-Path $Proof.Dir 'command.log'
    $exit = Join-Path $Proof.Dir 'command.exit'
    try {
        if ((Get-OrdinaryHash $local) -cne $hash) { throw 'Local command changed' }
        $tokens = $null; $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($local, [ref]$tokens, [ref]$errors)
        if ($errors.Count) { throw 'Admitted command could not be parsed' }
        Assert-OrdinaryOwner $Proof
        if ((Get-Meta 'angelo-ordinary-command') -cne $value -or (Get-OrdinaryTicket $Proof $uri $ticket) -cne $generation) {
            throw 'Command admission changed before launch'
        }
        $start = @{ ArgumentList = ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $local)
                    RedirectStandardOutput = $log; RedirectStandardError = "$log.err"; PassThru = $true
                    ErrorAction = 'Stop' }
        if ($env:OS -eq 'Windows_NT') { $start.WindowStyle = 'Hidden' }
        $previous = $env:ANGELO_WINDOWS_ORDINARY_ARTIFACT_DIR
        try {
            if ($Proof.Context.mode -cne 'release') { $env:ANGELO_WINDOWS_ORDINARY_ARTIFACT_DIR = Join-Path $Proof.Dir 't4-input' }
            $child = Start-Process $Shell @start
        } finally { $env:ANGELO_WINDOWS_ORDINARY_ARTIFACT_DIR = $previous }
        if ($child -isnot [Diagnostics.Process]) { throw 'No checked child process' }
        try {
            $null = $child.Handle
            $timedOut = -not $child.WaitForExit(150 * 60000)
            if ($timedOut) {
                try { Invoke-OrdinaryNative @{ Gcloud = 'taskkill.exe' } @('/T','/F','/PID',"$($child.Id)") | Out-Null }
                catch { Write-Host "Ordinary command termination failed: $_" }
                $null = $child.WaitForExit(30000)
            }
            $code = if ($timedOut) { 124 } else { $child.WaitForExit(); $child.ExitCode }
            if ($code -isnot [int]) { throw 'No integer child exit' }
        } finally { $child.Dispose() }
        if (Test-Path -LiteralPath "$log.err") { Get-Content -LiteralPath "$log.err" -ErrorAction Stop | Add-Content -LiteralPath $log -ErrorAction Stop }
        New-OrdinaryFile $exit ($script:OrdinaryEncoding.GetBytes("$code`n"))
        $command = [ordered]@{ generation = $generation; ticket = $ticket; sha256 = $hash }
        $record = Get-OrdinaryRecord $Proof 'execution'
        $record.command = $command
        $record.log = Publish-OrdinaryObject $Proof 'command.log' $log
        $record.exit = Publish-OrdinaryObject $Proof 'command.exit' $exit
        $record.exit_code = $code
        $record.timed_out = $timedOut
        $record.freeze = if ($Proof.Context.mode -ceq 'release' -and $code -eq 0) { Publish-OrdinaryFreeze $Proof $command $log } else { $null }
        $path = Join-Path $Proof.Dir 'execution.json'
        Write-OrdinaryRecord $path $record
        $pin = Publish-OrdinaryObject $Proof 'execution.json' $path
        $anchor = Format-OrdinaryPin $Proof $pin
        if ($Proof.Context.mode -ceq 't4-desktop') {
            Write-OrdinaryDesktopMarker $Proof 'desktop-execution' (Get-Process -Id $PID -ErrorAction Stop).SessionId $Proof.DesktopSid $pin
        } else {
            Publish-OrdinaryAttribute $Proof 'execution' $anchor
        }
        if ($code -ne 0 -or $timedOut) { throw "Ordinary command failed ($code, timeout $timedOut)" }
        $null = Wait-OrdinaryMetadata 'angelo-ordinary-release' ('\A' + [regex]::Escape($anchor) + '\z') $Minutes
        Assert-OrdinaryOwner $Proof
        Confirm-OrdinaryAuthority $Proof 'controller' 'angelo-ordinary-release' $anchor
        return $pin
    } finally { $file.Dispose() }
}

function Complete-OrdinaryBoot($Proof, [string]$State, [int]$Minutes) {
    Assert-OrdinarySystem
    if ($Proof.Revision -cne '2') { throw 'A fresh terminal requires schema 2' }
    $record = Get-OrdinaryRecord $Proof 'terminal'
    $record.schema = 2
    $record.validate_exit = Get-OrdinaryValidateExit $Proof $State
    if (-not $Proof.Execution) { throw 'Ordinary execution did not settle' }
    $record.desktop = if ($Proof.Context.mode -ceq 't4-desktop') {
        if (-not $Proof.DesktopSettled) { throw 'Ordinary desktop did not settle' }
        'complete'
    } else { 'not-requested' }
    $record.release_confirmed = $true
    $record.execution = $Proof.Execution
    $artifacts = if ($Proof.Context.mode -ceq 'release') { $Proof.Artifacts } else { Publish-OrdinaryT4Inventory $Proof }
    if (-not $artifacts) { throw 'Ordinary terminal artifacts are unavailable' }
    $done = Join-Path $Proof.Dir 'DONE'
    New-OrdinaryFile $done ($script:OrdinaryEncoding.GetBytes("validate exit code: 0`r`n"))
    $record.done = Publish-OrdinaryObject $Proof 'DONE' $done "gs://$($Proof.Bucket)/result/DONE"
    $record.artifacts = $artifacts
    $path = Join-Path $Proof.Dir 'terminal.json'
    Write-OrdinaryRecord $path $record
    $terminal = Publish-OrdinaryObject $Proof 'terminal.json' $path
    $anchor = Format-OrdinaryPin $Proof $terminal
    Publish-OrdinaryAttribute $Proof 'terminal' $anchor
    $authorization = Wait-OrdinaryMetadata 'angelo-ordinary-finish' ('\A' + [regex]::Escape($anchor) + '\z') $Minutes
    Assert-OrdinaryOwner $Proof
    Confirm-OrdinaryAuthority $Proof 'controller' 'angelo-ordinary-finish' $authorization
    New-OrdinaryFile (Join-Path $Proof.Root 'DONE') ([IO.File]::ReadAllBytes($done))
    Publish-OrdinaryFinishConsumption $Proof $terminal $authorization
}

function Send-OrdinaryResults($Proof) {
    $folder = Join-Path $Proof.Root 'results'
    if ($Proof.Context.mode -ceq 'release') {
        foreach ($file in Get-ChildItem -LiteralPath $folder -Recurse -File -ErrorAction Stop) {
            $relative = $file.FullName.Substring($folder.Length + 1).Replace('\', '/')
            if ($relative -cin $Proof.ReleasePaths) { continue }
            Invoke-OrdinaryNative $Proof @('storage','cp','--quiet',$file.FullName,"gs://$($Proof.Bucket)/result/$relative") | Out-Null
        }
    } elseif (Get-ChildItem -LiteralPath $folder -Recurse -File -ErrorAction Stop | Select-Object -First 1) {
        Invoke-OrdinaryNative $Proof @('storage','cp','--quiet','--recursive',"$folder\*","gs://$($Proof.Bucket)/result/") | Out-Null
    }
}
