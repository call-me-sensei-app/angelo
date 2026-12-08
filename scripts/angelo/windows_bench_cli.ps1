# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
<#
.SYNOPSIS
  Where the bench's two CLIs live, how the machine PATH names them, and Angelo's own check of them (dot-sourced by
  windows_bench_tools.ps1: functions only; doc/angelo/final_runs.rst, "On the Windows machine").

.DESCRIPTION
  The gates' CLIs live outside C:\angelo\bench. The bench group's recursive Modify grant there makes every program in
  it one Angelo's own trust rule refuses to run (cli_windows / windows_private.program_place: no account outside
  SYSTEM, Administrators, TrustedInstaller or the running user may change a program, its folder or what is above).
  Maintainer ruling 2026-12-01: an administrators-only folder (owner Administrators, SYSTEM and Administrators write,
  Users read and execute), recorded in the receipt, judged by Angelo's own rule before anything billed.
    Protect-BenchCliFolder  the ruled access on the root and a CLI's folder, what it holds reset to inherit it, read back;
    New-BenchCliStage       an administrators-only staging folder for downloads and npm (nothing run or unpacked from
                            the bench's writable folders);
    Set-BenchCliPath        this preparation's CLI folders first on the machine PATH, earlier CLI installs' folders off;
    Assert-BenchCliTrusted  bench_cli_trust.py's verdict, required to name every installed program and PATH's copies;
    Assert-BenchSessionClis the session's check, as its user, and a resumed campaign's programs against the receipt;
    Write-/Read-BenchFacts  the receipt the session, the sign-in and pre-boot read, in this folder (bench user: read
                            only), checked before it is trusted (bench\state's copy is the one uploaded).
  The installers and the ACL tool run from System32 and Program Files by full path, never found on PATH: earlier
  preparations put the bench's writable folders on the machine PATH.
#>

$BenchCliRoot = Join-Path $env:ProgramFiles "AngeloBenchCli"
$BenchCliSddl = "O:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
$BenchCliFacts = Join-Path $BenchCliRoot "bench-facts.json"
$BenchAdministrators = "S-1-5-32-544"
# The ruled list as Windows reads each entry back: SYSTEM and Administrators full control, Users read and execute.
$BenchCliRules = "S-1-5-18=2032127,S-1-5-32-544=2032127,S-1-5-32-545=1179817"
$BenchIcacls = Join-Path $env:SystemRoot "System32\icacls.exe"
$BenchTar = Join-Path $env:SystemRoot "System32\tar.exe"
$BenchNpm = Join-Path $env:ProgramFiles "nodejs\npm.cmd"
$BenchNode = Join-Path $env:ProgramFiles "nodejs\node.exe"

# A file's hard-link count (a second name outside the CLI tree would carry an ACL repair out of it) and an atomic
# same-folder replace (a reader sees the old receipt or the new one, never none).
if (-not ("AngeloBenchFs" -as [type])) {
    Add-Type -TypeDefinition @"
using System; using System.IO; using System.Runtime.InteropServices;
public static class AngeloBenchFs {
    [StructLayout(LayoutKind.Sequential)]
    struct Info { public uint Attributes, C1, C2, A1, A2, W1, W2, Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow; }
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandle(Microsoft.Win32.SafeHandles.SafeFileHandle handle, out Info info);
    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool MoveFileEx(string from, string to, int flags);
    public static uint Links(string path) {
        using (FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
            Info info;
            if (!GetFileInformationByHandle(stream.SafeFileHandle, out info)) { throw new IOException("cannot read " + path, Marshal.GetLastWin32Error()); }
            return info.Links;
        }
    }
    public static void Replace(string from, string to) {
        if (!MoveFileEx(from, to, 1 | 8)) { throw new IOException("cannot replace " + to, Marshal.GetLastWin32Error()); }
    }
}
"@
}

function Assert-BenchCliNoLink([string]$Path) {
    # No junction or symbolic link, and no file with a second name: a repair or a read never reaches outside the tree.
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "$Path is a link: the CLI folders hold none" }
    if ($item -and -not $item.PSIsContainer -and [AngeloBenchFs]::Links($item.FullName) -gt 1) { throw "$Path has another name (a hard link): the CLI folders hold none" }
}

function Set-BenchCliAcl([string]$Folder) {
    Assert-BenchCliNoLink $Folder   # Before anything is written through it.
    New-Item -ItemType Directory -Force $Folder -ErrorAction Stop | Out-Null
    $acl = Get-Acl -LiteralPath $Folder -ErrorAction Stop
    $acl.SetSecurityDescriptorSddlForm($BenchCliSddl)
    Set-Acl -LiteralPath $Folder -AclObject $acl -ErrorAction Stop
}

function Protect-BenchCliFolder([string]$Folder) {
    # The root and the folder get exactly the ruled list (nothing inherited from above); what the folder holds inherits
    # only that and is owned by Administrators. Applied on every preparation, so a changed folder is put back before it
    # is judged; read back after, so a write Windows did not make stops the preparation here.
    $ErrorActionPreference = "Stop"   # This function's scope: the install functions run with Continue.
    # Before the first inheritable write: nothing in the root (the folder included) is a link or has a second name, so
    # no write below propagates to a file outside the tree.
    foreach ($top in @($BenchCliRoot, $Folder | Select-Object -Unique)) {
        Assert-BenchCliNoLink $top
        if (Test-Path -LiteralPath $top) { Get-ChildItem -LiteralPath $top -Recurse -Force | ForEach-Object { Assert-BenchCliNoLink $_.FullName } }
    }
    Set-BenchCliAcl $BenchCliRoot
    if ($Folder -ne $BenchCliRoot) { Set-BenchCliAcl $Folder }
    $held = @(Get-ChildItem -LiteralPath $Folder -Recurse -Force)
    $held | ForEach-Object { Assert-BenchCliNoLink $_.FullName }   # No link is followed by the repair below.
    if ($held) {
        & $BenchIcacls (Join-Path $Folder "*") /reset /T /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not reset the access of what $Folder holds" }
        & $BenchIcacls (Join-Path $Folder "*") /setowner "*$BenchAdministrators" /T /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not give what $Folder holds to Administrators" }
    }
    Assert-BenchCliAcl $Folder
}

function Get-BenchCliRuleProblem([string]$Path, [bool]$Ruled) {
    # "" when $Path is owned by Administrators and carries exactly the ruled entries: its own protected list ($Ruled:
    # the root and a CLI's folder) or the same entries inherited and nothing of its own (what they hold). Else why not.
    # Each entry is compared whole: account, rights, and how it applies (a folder's entries apply to it and propagate
    # to what it holds: ContainerInherit|ObjectInherit, no propagation flag; a file's apply to it alone).
    $acl = Get-Acl -LiteralPath $Path
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
    $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]) | ForEach-Object {
        if ("$($_.AccessControlType)" -ne "Allow") { "deny:$($_.IdentityReference.Value)" }
        else { "$($_.IdentityReference.Value)=$([int]$_.FileSystemRights)=$([int]$_.InheritanceFlags)=$([int]$_.PropagationFlags)" }
    } | Sort-Object -Unique) -join ","
    $applies = if ((Get-Item -LiteralPath $Path -Force).PSIsContainer) { "=3=0" } else { "=0=0" }
    $expected = @($BenchCliRules.Split(",") | ForEach-Object { $_ + $applies }) -join ","
    $own = @($acl.GetAccessRules($true, $false, [Security.Principal.SecurityIdentifier])).Count
    $form = if ($Ruled) { $acl.AreAccessRulesProtected -and $own } else { -not $acl.AreAccessRulesProtected -and -not $own }
    if ($owner -eq $BenchAdministrators -and $rules -eq $expected -and $form) { return "" }
    return "$Path does not carry the ruled access (owner $owner; entries $rules; protected $($acl.AreAccessRulesProtected), $own of its own)"
}

function Assert-BenchCliAcl([string]$Folder) {
    # Read back: the root and the folder carry the ruled owner and list; everything below is owned by Administrators,
    # inherits exactly that list and adds nothing of its own; no link redirects any of it.
    $ErrorActionPreference = "Stop"
    foreach ($level in @($BenchCliRoot, $Folder | Select-Object -Unique)) {
        Assert-BenchCliNoLink $level
        $problem = Get-BenchCliRuleProblem $level $true; if ($problem) { throw $problem }
    }
    foreach ($item in @(Get-ChildItem -LiteralPath $Folder -Recurse -Force)) {
        Assert-BenchCliNoLink $item.FullName
        $problem = Get-BenchCliRuleProblem $item.FullName $false; if ($problem) { throw $problem }
    }
}

$script:benchCliRootBefore = $null
function Test-BenchCliProtected([string]$Folder) {
    # Whether the root, the folder and everything in it carried the ruled access before this preparation touched them:
    # a cache whose protection cannot be established is installed again, never repaired and reused (its files and its
    # PROVENANCE.json could have changed together). The root is judged once, at the first call, before any repair.
    if ($null -eq $script:benchCliRootBefore) {
        $script:benchCliRootBefore = try { Assert-BenchCliNoLink $BenchCliRoot; "$(Get-BenchCliRuleProblem $BenchCliRoot $true)" } catch { "$_" }
    }
    if ($script:benchCliRootBefore) { Write-Host "== $Folder is installed again: the CLI root was not protected ($script:benchCliRootBefore)"; return $false }
    try { Assert-BenchCliAcl $Folder; return $true } catch { Write-Host "== $Folder is installed again: $_"; return $false }
}

function Get-BenchCliAcl([string]$Folder) {
    # For the receipt (facts.json): the CLI folder's owner and access list as Windows reports them.
    $acl = Get-Acl -LiteralPath $Folder
    return [ordered]@{ folder = $Folder; owner = $acl.GetOwner([Security.Principal.SecurityIdentifier]).Value
        sddl = $acl.GetSecurityDescriptorSddlForm([Security.AccessControl.AccessControlSections]::Access) }
}

function New-BenchCliStage([string]$Name) {
    # Downloads and npm installs land here, administrators-only, and are checked and unpacked here: never in
    # C:\angelo\bench, where the bench user could change a file between its check and its use. Earlier stages go.
    $ErrorActionPreference = "Stop"
    Get-ChildItem -LiteralPath $BenchCliRoot -Directory -Force -Filter ".stage-*" -ErrorAction SilentlyContinue |
        ForEach-Object { Assert-BenchCliNoLink $_.FullName; Remove-Item -LiteralPath $_.FullName -Recurse -Force }
    $stage = Join-Path $BenchCliRoot (".stage-$Name-" + [guid]::NewGuid().ToString("N"))
    Protect-BenchCliFolder $stage
    return $stage
}

function Get-BenchCliInventory([string]$Folder) {
    # {relative path: SHA-256} of every file a CLI folder holds but its own PROVENANCE.json (that one path only): what
    # was installed, checked again at every preparation. Any file it cannot list or hash stops the preparation.
    $ErrorActionPreference = "Stop"
    $receipt = Join-Path $Folder "PROVENANCE.json"
    $inventory = [ordered]@{}
    Get-ChildItem -LiteralPath $Folder -Recurse -File -Force | Where-Object { $_.FullName -ne $receipt } |
        Sort-Object FullName | ForEach-Object { $inventory[$_.FullName.Substring($Folder.Length + 1)] = Get-Sha256 $_.FullName }
    return $inventory
}

function Test-BenchCliInstalled([string]$Folder, [string]$Version) {
    # Installed by this design (staged administrators-only, files recorded) and unchanged since; an install an earlier
    # preparation took from the bench's writable folders has no such record and is installed again.
    $receipt = Join-Path $Folder "PROVENANCE.json"
    if (-not (Test-Path -LiteralPath $receipt)) { return $false }
    $recorded = Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json
    if ($recorded.staged -ne "administrators-only" -or $recorded.version -ne $Version -or -not $recorded.files) { return $false }
    $now = Get-BenchCliInventory $Folder
    $was = @($recorded.files.PSObject.Properties | ForEach-Object { "$($_.Name)=$($_.Value)" })
    return (@($now.Keys | ForEach-Object { "$_=$($now[$_])" }) -join "`n") -eq ($was -join "`n")
}

function Get-BenchPathEntry([string]$Entry) { $Entry.Trim().Trim('"').TrimEnd("\") }

function Use-BenchSafePath([string]$Bench) {
    # This process (SYSTEM) finds no program in the bench's folders, which the bench user may change: its PATH is the
    # machine's and the user's without them. The machine PATH itself is not changed here (a session may be starting).
    Refresh-Path
    $env:Path = @($env:Path.Split(";") | Where-Object { $entry = Get-BenchPathEntry $_
        $entry -and $entry -ne $Bench -and -not $entry.StartsWith("$Bench\", [StringComparison]::OrdinalIgnoreCase) }) -join ";"
}

function Set-BenchCliPath([string]$Bench, [string[]]$Folders) {
    # This preparation's CLI folders, first on the machine PATH, so Angelo's PATH search finds the copies the receipt
    # names: one write, and none when it already reads so (a later boot of a request, while its session starts). Taken
    # off: only the folders CLI installs registered (bench\cli and bench\codex-stock-<version>\... by 2.1.0, any folder in
    # the CLI root by later ones). Unrelated entries stay.
    $old = @(("^" + [regex]::Escape("$Bench\cli") + "$"), ("^" + [regex]::Escape("$Bench\codex-stock-") + "\d+(\.\d+)+([-+][\w.+-]+)?(\\|$)"),
        ("^" + [regex]::Escape("$BenchCliRoot\")))
    $machine = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $current = @($Folders | ForEach-Object { Get-BenchPathEntry $_ })
    $kept = @($machine.Split(";") | Where-Object { $entry = Get-BenchPathEntry $_
        $entry -and $entry -notin $current -and -not @($old | Where-Object { $entry -match $_ }).Count })
    $path = (@($Folders) + $kept) -join ";"
    if ($path -ne $machine) { [Environment]::SetEnvironmentVariable("Path", $path, "Machine") }
    Use-BenchSafePath $Bench
}

function Get-BenchCliPrograms($Facts) {
    # Every program the two installs recorded (PROVENANCE.json: Codex starts its helpers from its package, code-mode
    # host, command runner, sandbox setup, rg), plus those a run needs: named whether or not they are there now, so a
    # missing one is refused, never left out.
    $programs = @($Facts.claude, $Facts.codex, (Join-Path (Split-Path $Facts.codex) "codex-code-mode-host.exe"))
    foreach ($cli in $Facts.claude, $Facts.codex) {
        if (-not "$cli".StartsWith("${BenchCliRoot}\", [StringComparison]::OrdinalIgnoreCase)) { throw "$cli is not in ${BenchCliRoot}: prepare the bench again" }
        $folder = Join-Path $BenchCliRoot ($cli.Substring($BenchCliRoot.Length + 1).Split("\")[0])
        $recorded = Get-Content -LiteralPath (Join-Path $folder "PROVENANCE.json") -Raw -ErrorAction Stop | ConvertFrom-Json
        $names = @($recorded.files.PSObject.Properties | Where-Object { $_.Value -is [string] -and $_.Value -cmatch '^[0-9a-f]{64}$' } | ForEach-Object { $_.Name })
        $relative = $cli.Substring($folder.Length + 1)   # The receipt's own program, and Codex's host beside it.
        $beside = Split-Path $relative
        $needed = @($relative) + @(if ($cli -eq $Facts.codex) { if ($beside) { Join-Path $beside "codex-code-mode-host.exe" } else { "codex-code-mode-host.exe" } })
        if ($recorded.staged -ne "administrators-only" -or @($needed | Where-Object { $_ -notin $names }).Count) { throw "$folder has no complete recorded inventory: prepare the bench again" }
        $programs += @($names | Where-Object { $_ -like "*.exe" } | ForEach-Object { Join-Path $folder $_ })
    }
    # The session also judges every program the preparation judged (its verdict in the receipt).
    if ($Facts.tools.cli_trust.programs) { $programs += @($Facts.tools.cli_trust.programs.PSObject.Properties.Name) }
    return @($programs | Select-Object -Unique)
}

function Assert-BenchCliTrusted([string]$Python, [string]$AddonsCore, $Facts) {
    # Angelo's own judgement (bench_cli_trust.py loads the given add-on's windows_private) before anything billed: every
    # program accepted as itself, none missing, and PATH's first accepted claude and codex the receipt's. Only a verdict
    # naming every program passes; a checker that could not run or answered anything else stops here. Returns it.
    $programs = Get-BenchCliPrograms $Facts
    if (-not (Test-Path -LiteralPath $Python)) { throw "the bench CLI check could not run: $env:USERNAME cannot reach the Python at $Python (missing, or its folder denies this account)" }
    $checker = Join-Path $PSScriptRoot "bench_cli_trust.py"
    # Its verdict is on stdout; stderr passes straight through (redirected, one line would end a Stop script).
    $output = (& $Python -I -B $checker --addons $AddonsCore --on-path "claude=$($Facts.claude)" --on-path "codex=$($Facts.codex)" @programs) -join "`n"
    $code = $LASTEXITCODE
    Write-Host "bench CLI trust (exit $code): $output"
    $verdict = $null; try { $verdict = $output | ConvertFrom-Json } catch { }
    if ($code -notin 0, 3 -or -not $verdict -or $null -eq $verdict.programs) { throw "the bench CLI check failed to judge (exit $code, Python $Python, add-on $AddonsCore): $output" }
    $refused = @($programs | Where-Object { "$($verdict.programs.$_)" -ne $_ })
    $elsewhere = @("claude", "codex" | Where-Object { "$($verdict.on_path.$_)" -ne $Facts.$_ } | ForEach-Object { "PATH finds $_ at '$($verdict.on_path.$_)', not $($Facts.$_)" })
    if ($code -ne 0 -or $verdict.ok -ne $true -or $refused -or $elsewhere) {
        throw "Angelo would not run the bench's CLIs as recorded: refused, missing or unjudged $($refused -join ', '); $($elsewhere -join '; ')"
    }
    return $verdict
}

function Use-BenchCheckedConfig($Facts, [string]$Python, [string]$Campaign) {
    # A campaign's CONFIG.json runs the programs saved there: each of the four, looked up by its exact name as Python
    # reads it, must be this receipt's, and every later read must be these bytes (final_runs.py load_config,
    # ANGELO_BENCH_CHECKED_CONFIG_SHA256). Called before any key for a resumed campaign, and again before dispatch.
    $config = Join-Path $Campaign "CONFIG.json"
    $raw = [IO.File]::ReadAllBytes($config)
    $was = [Text.Encoding]::UTF8.GetString($raw) | ConvertFrom-Json
    $differ = @(foreach ($pair in @(@("claude", $Facts.claude), @("codex", $Facts.codex), @("python", $Python), @("candidate", $Facts.candidate))) {
        # Exactly one field of that exact (ordinal) name, holding one rooted path string, as Python's dict lookup sees it.
        $named = @($was.PSObject.Properties | Where-Object { [string]::Equals($_.Name, $pair[0], [StringComparison]::Ordinal) })
        $saved = if ($named.Count -eq 1 -and $named[0].Value -is [string]) { $named[0].Value } else { "" }
        $same = $saved -match '^[A-Za-z]:\\' -and [string]::Equals([IO.Path]::GetFullPath($saved), [IO.Path]::GetFullPath($pair[1]), [StringComparison]::OrdinalIgnoreCase)
        if (-not $same) { "$($pair[0]) '$saved' (this preparation: $($pair[1]))" } })
    if ($differ) { throw "the campaign $Campaign was set up with other programs than this preparation's: $($differ -join '; '); name a new campaign (angelo-bench-campaign)" }
    $sha = [Security.Cryptography.SHA256]::Create()
    $env:ANGELO_BENCH_CHECKED_CONFIG_SHA256 = (-join ($sha.ComputeHash($raw) | ForEach-Object { $_.ToString("x2") }))
}

function Assert-BenchSessionClis([string]$Python, $Facts, [string]$Campaign, [string]$Verdict) {
    # The session's check, as its user, with the candidate's own add-on, before any key or trial. Stated limit (release
    # coordinator, 2026-12-01; doc/angelo/final_runs.rst): the candidate's interpreter and add-on are in the bench's
    # folder, verified at the preparation (verify-msi, the whole inventory) or frozen by it. A resumed campaign
    # ($Campaign; empty for a session command, which takes its programs from the receipt) is checked here, before any
    # key (Use-BenchCheckedConfig). The verdict, with the step that refused if one did, is kept for the stage's upload.
    $step = "cli-trust"
    try {
        $addons = Join-Path (Split-Path (Split-Path (Split-Path $Python))) "scripts\addons_core"
        $trust = Assert-BenchCliTrusted $Python $addons $Facts   # Never $verdict: PowerShell names ignore case ($Verdict).
        $step = "resume"
        if ($Campaign -and (Test-Path -LiteralPath (Join-Path $Campaign "CONFIG.json"))) { Use-BenchCheckedConfig $Facts $Python $Campaign }
        [ordered]@{ ok = $true; user = $env:USERNAME; step = "done"; verdict = $trust } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $Verdict
    } catch {
        [ordered]@{ ok = $false; user = $env:USERNAME; step = $step; error = "$_" } | ConvertTo-Json | Set-Content -LiteralPath $Verdict
        throw
    }
}

function Read-BenchSessionFacts([string]$Verdict) {
    # The session's receipt (Read-BenchFacts); a receipt it cannot trust is recorded as the refusing step, as above.
    try { $facts = Read-BenchFacts; if (-not $facts) { throw "no bench receipt at ${BenchCliFacts}: prepare the bench again" }; return $facts }
    catch { [ordered]@{ ok = $false; user = $env:USERNAME; step = "receipt"; error = "$_" } | ConvertTo-Json | Set-Content -LiteralPath $Verdict; throw }
}

function Write-BenchFacts([string]$Json) {
    # A new file, complete and read back under a private name, then put in place by one atomic rename: a session
    # reading meanwhile (a later boot of a request prepares while its session starts) sees the old receipt or this one.
    $ErrorActionPreference = "Stop"
    $temp = Join-Path $BenchCliRoot (".bench-facts-" + [guid]::NewGuid().ToString("N") + ".json")
    try {
        Set-Content -LiteralPath $temp $Json
        & $BenchIcacls $temp /setowner "*$BenchAdministrators" /C /Q | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not give $temp to Administrators" }
        Assert-BenchCliNoLink $temp
        $problem = Get-BenchCliRuleProblem $temp $false; if ($problem) { throw $problem }
        # The same receipt already in place (a later boot of the request): nothing to replace while its session reads.
        $same = (Test-Path -LiteralPath $BenchCliFacts) -and -not (Get-BenchCliRuleProblem $BenchCliFacts $false) -and
            ((Get-FileHash -LiteralPath $temp).Hash -eq (Get-FileHash -LiteralPath $BenchCliFacts).Hash)
        for ($try = 1; -not $same; $try++) {   # A reader's open handle refuses the rename for a moment: try again.
            try { [AngeloBenchFs]::Replace($temp, $BenchCliFacts); break } catch { if ($try -ge 40) { throw }; Start-Sleep -Milliseconds 250 }
        }
    } finally { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
    $problem = Get-BenchCliRuleProblem $BenchCliFacts $false; if ($problem) { throw $problem }
}

function Read-BenchFacts {
    # The receipt, or $null when none was written here yet; trusted only while the folder and the file carry the ruled
    # access (a receipt someone else could have changed stops the caller, naming why).
    if (-not (Test-Path -LiteralPath $BenchCliFacts)) { return $null }
    foreach ($check in @(@($BenchCliRoot, $true), @($BenchCliFacts, $false))) {
        Assert-BenchCliNoLink $check[0]
        $problem = Get-BenchCliRuleProblem $check[0] $check[1]; if ($problem) { throw "the bench receipt is not trusted: $problem" }
    }
    return Get-Content -LiteralPath $BenchCliFacts -Raw | ConvertFrom-Json
}
