# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

function Invoke-OrdinaryDesktopWorker([string]$Source, [scriptblock]$Authority) {
    if (-not $Authority) { throw 'Ordinary desktop runtime authority is unavailable' }
    $verified = & $Authority $Source 'first_use' 'desktop' $null $null
    if ($verified -isnot [bool] -or -not $verified) { throw 'Ordinary desktop dependency custody is unavailable' }
    function Get-Meta([string]$Name, [string]$Default = '') {
        try {
            Invoke-RestMethod -TimeoutSec 5 -ErrorAction Stop -Headers @{ 'Metadata-Flavor' = 'Google' } -Uri (
                "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$Name")
        } catch {
            if ($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 404) { return $Default }
            throw
        }
    }
    . (Join-Path $Source 'scripts\angelo\windows_ordinary_proof.ps1')
    . (Join-Path $Source 'scripts\angelo\windows_ordinary_settlement.ps1')
    . (Join-Path $Source 'scripts\angelo\windows_source_send.ps1')
    . (Join-Path $Source 'scripts\angelo\windows_native_call.ps1')
    . (Join-Path $Source 'scripts\angelo\windows_session_start.ps1')
    $gcloud = @('C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd',
                'C:\Program Files\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd') |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    $proof = Get-OrdinaryContext 'C:\angelo' (Get-Meta 'angelo-bucket') $Source $gcloud
    $minutes = [int](Get-Meta 'angelo-hold-minutes')
    if (-not $proof -or $proof.Context.mode -cne 't4-desktop' -or $minutes -le 0) {
        throw 'Wrong ordinary desktop context'
    }
    $proof.Authority = $Authority
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $sid = $identity.User.Value
    $sessionId = (Get-Process -Id $PID -ErrorAction Stop).SessionId
    if ($sessionId -le 0 -or
        -not ([Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'The worker is outside the selected elevated desktop session'
    }
    $proof.DesktopSid = $sid
    $ready = Join-Path $proof.Dir 'ready.json'
    if (-not (Wait-SessionStarted $ready $minutes @())) { throw 'SYSTEM did not complete ordinary readiness' }
    if ($sid -cne (Get-OrdinaryDesktopAccount $proof)) { throw 'Wrong ordinary desktop account' }
    Assert-OrdinaryPath $ready $false $true
    if ([IO.File]::ReadAllText($ready) -cne (Get-OrdinaryJson (Get-OrdinaryRecord $proof 'ready'))) {
        throw 'SYSTEM readiness is for a different desktop boot'
    }
    Write-OrdinaryDesktopMarker $proof 'desktop-started' $sessionId $sid
    try {
        $execution = Invoke-OrdinaryCommand $proof $minutes
        Write-OrdinaryDesktopMarker $proof 'desktop' $sessionId $sid $execution
    } catch {
        Write-OrdinaryDesktopMarker $proof 'desktop-failed' $sessionId $sid
        throw
    }
}

function Get-OrdinaryDesktopAccountPath($Proof) {
    Join-Path (Split-Path -Parent $Proof.Dir) 'desktop-account.json'
}

function Save-OrdinaryDesktopAccount($Proof, [string]$Sid) {
    Assert-OrdinarySystem
    Initialize-OrdinaryDirectory $Proof
    $record = [ordered]@{ nonce = $Proof.Context.boot_nonce; lease = $Proof.Context.lease_generation
                          setup_boot = $Proof.Context.boot_id; sid = $Sid }
    Write-OrdinaryRecord (Get-OrdinaryDesktopAccountPath $Proof) $record
}

function Get-OrdinaryDesktopAccount($Proof) {
    Initialize-OrdinaryDirectory $Proof -ExistingOnly
    $path = Get-OrdinaryDesktopAccountPath $Proof
    Assert-OrdinaryPath $path $false $true
    $record = ConvertFrom-Json -InputObject ([IO.File]::ReadAllText($path)) -ErrorAction Stop
    if ($record.nonce -cne $Proof.Context.boot_nonce -or $record.lease -cne $Proof.Context.lease_generation -or
        $record.setup_boot -cnotmatch '\A[1-9][0-9]{14,18}\z' -or $record.setup_boot -ceq $Proof.Context.boot_id -or
        $record.sid -cnotmatch '\AS-1-5-21-(?:[0-9]+-){3}[0-9]+\z') {
        throw 'The desktop account is not bound to the setup boot'
    }
    $Proof.SetupBoot = $record.setup_boot
    return $record.sid
}

function Write-OrdinaryDesktopMarker($Proof, [string]$Kind, [int]$SessionId, [string]$Sid, $Execution = $null) {
    $record = Get-OrdinaryRecord $Proof $Kind
    $record.session_id = $SessionId
    $record.user_sid = $Sid
    if ($Execution) { $record.execution = $Execution }
    $temporary = Join-Path $Proof.Dir "$Kind.pending"
    Write-OrdinaryRecord $temporary $record
    [IO.File]::Move($temporary, (Join-Path $Proof.Dir "$Kind.json"))
}

function Get-OrdinaryDesktopMarker($Proof, [string]$Kind, [string]$Sid) {
    $path = Join-Path $Proof.Dir "$Kind.json"
    Assert-OrdinaryPath $path $false $true $Sid
    $raw = [IO.File]::ReadAllText($path)
    $desktop = ConvertFrom-Json -InputObject $raw -ErrorAction Stop
    if ($desktop.user_sid -cne $Sid -or $desktop.session_id -isnot [int] -or $desktop.session_id -le 0) {
        throw 'Ordinary desktop marker has the wrong session'
    }
    $expected = Get-OrdinaryRecord $Proof $Kind
    $expected.session_id = $desktop.session_id
    $expected.user_sid = $Sid
    if ($Kind -cin 'desktop', 'desktop-execution') {
        $expected.execution = [ordered]@{
            generation = $desktop.execution.generation; ticket = $desktop.execution.ticket; sha256 = $desktop.execution.sha256
        }
    }
    if ($raw -cne (Get-OrdinaryJson $expected)) { throw 'Ordinary desktop marker has the wrong boot context' }
    return $expected
}

function Remove-OrdinaryDesktop([string]$User, [string]$Winlogon, [int]$SessionId, [string]$Sid) {
    $run = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'
    $system = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
    Set-ItemProperty $Winlogon AutoAdminLogon '0' -ErrorAction Stop
    if ((Get-Item $Winlogon -ErrorAction Stop).Property -contains 'DefaultPassword') {
        Remove-ItemProperty $Winlogon DefaultPassword -ErrorAction Stop
    }
    if ((Get-Item $run -ErrorAction Stop).Property -contains 'AngeloGuiChecks') {
        Remove-ItemProperty $run AngeloGuiChecks -ErrorAction Stop
    }
    Set-ItemProperty $system EnableLUA 1 -Type DWord -ErrorAction Stop
    if (-not $Sid) { return }   # Setup can fail before the throwaway account is created.
    if ($SessionId -gt 0) {
        $logoff = Invoke-NativeCapture logoff.exe @("$SessionId")
        if ($logoff.Code -ne 0) { throw "Ordinary desktop logoff failed ($($logoff.Code))" }
    }
    $deadline = [DateTime]::UtcNow.AddMinutes(2)
    do {
        $profiles = @(Get-CimInstance Win32_UserProfile -Filter "SID='$Sid'" -ErrorAction Stop)
        if (-not ($profiles | Where-Object Loaded)) { break }
        if ([DateTime]::UtcNow -ge $deadline) { throw 'Ordinary desktop profile is still loaded' }
        Start-Sleep -Seconds 2
    } while ($true)
    $profiles | Remove-CimInstance -ErrorAction Stop
    Remove-LocalUser -SID ([Security.Principal.SecurityIdentifier]::new($Sid)) -ErrorAction Stop
    if ((Get-LocalUser -ErrorAction Stop | Where-Object Name -eq $User) -or
        (Get-CimInstance Win32_UserProfile -Filter "SID='$Sid'" -ErrorAction Stop) -or
        (Get-ItemPropertyValue $Winlogon AutoAdminLogon -ErrorAction Stop) -cne '0' -or
        (Get-ItemPropertyValue $system EnableLUA -ErrorAction Stop) -ne 1 -or
        (Get-Item $Winlogon -ErrorAction Stop).Property -contains 'DefaultPassword' -or
        (Get-Item $run -ErrorAction Stop).Property -contains 'AngeloGuiChecks') {
        throw 'Ordinary desktop teardown did not verify'
    }
}

function Invoke-OrdinaryDesktopStage($Proof, [string]$State, [string]$User, [string]$Winlogon, [int]$Minutes) {
    Assert-OrdinarySystem
    Initialize-OrdinaryDirectory $Proof
    $sid = Get-OrdinaryDesktopAccount $Proof
    $sessionId = 0
    try {
        if ((Get-LocalUser -Name $User -ErrorAction Stop).SID.Value -cne $sid) { throw 'The desktop account changed' }
        $Proof.DesktopSid = $sid
        Start-OrdinaryReady $Proof $State
        $startMinutes = [int](Get-Meta 'angelo-session-start-minutes' '2')
        if ($startMinutes -le 0) { $startMinutes = 2 }
        if (-not (Wait-SessionStarted (Join-Path $Proof.Dir 'desktop-started.json') $startMinutes @())) {
            throw 'Ordinary desktop session did not start'
        }
        $sessionId = (Get-OrdinaryDesktopMarker $Proof 'desktop-started' $sid).session_id
        $result = Wait-OrdinaryDesktopMarker $Proof 'desktop-execution' $sid (150 + 2 * $Minutes)
        $execution = $result.execution
        $anchor = Format-OrdinaryPin $Proof $execution
        $boot = $Proof.Context.boot_id
        $uri = "$($Proof.Url)/execution.json"
        if ($result.session_id -ne $sessionId -or $anchor -cnotmatch "\A$boot\|[1-9][0-9]*\|[0-9a-f]{32}\|[0-9a-f]{64}\z" -or
            (Get-OrdinaryTicket $Proof $uri $execution.ticket) -cne $execution.generation) {
            throw 'Ordinary desktop execution is unavailable'
        }
        $readback = Join-Path $Proof.Dir 'system-execution.json'
        Read-OrdinaryObject $Proof $uri $execution.generation $execution.sha256 $readback -CheckAcl
        if ((Get-OrdinaryTicket $Proof "$uri#$($execution.generation)" $execution.ticket) -cne $execution.generation -or
            (Get-OrdinaryTicket $Proof $uri $execution.ticket) -cne $execution.generation) {
            throw 'Ordinary desktop execution publication changed'
        }
        Publish-OrdinaryAttribute $Proof 'execution' $anchor ([IO.File]::ReadAllBytes($readback))
        $result = Wait-OrdinaryDesktopMarker $Proof 'desktop' $sid $Minutes
        if ($result.session_id -ne $sessionId -or (Format-OrdinaryPin $Proof $result.execution) -cne $anchor -or
            (Get-Meta 'angelo-ordinary-release') -cne $anchor) { throw 'Ordinary desktop release is unavailable' }
        Confirm-OrdinaryAuthority $Proof 'controller' 'angelo-ordinary-release' $anchor
        $Proof.Execution = $execution
    } finally { Remove-OrdinaryDesktop $User $Winlogon $sessionId $sid }
    $Proof.DesktopSettled = $true
}

function Wait-OrdinaryDesktopMarker($Proof, [string]$Kind, [string]$Sid, [int]$Minutes) {
    $path = Join-Path $Proof.Dir "$Kind.json"
    $deadline = [DateTime]::UtcNow.AddMinutes($Minutes)
    while (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        if (Test-Path -LiteralPath (Join-Path $Proof.Dir 'desktop-failed.json')) { throw 'Ordinary desktop worker failed' }
        if ([DateTime]::UtcNow -ge $deadline) { throw "Missing ordinary marker: $Kind" }
        Start-Sleep -Seconds 5
    }
    Get-OrdinaryDesktopMarker $Proof $Kind $Sid
}
