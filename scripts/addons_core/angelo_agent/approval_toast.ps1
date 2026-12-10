# A corner card for an approval that waits inside Angelo's window, when Angelo is not in front.
# Started by ``approval_attention._toast`` (Blender's own Python has no tkinter; Windows' WinForms needs nothing
# installed). It is a notification, not a dialog: topmost, no taskbar button, gone by itself, and clicking it
# (or OK) closes it. Never a decision: the card in Angelo is the only place to approve.
param(
    [string]$Title = "Angelo needs your approval",
    [string]$Body = "",
    [string]$Context = "",
    [int]$Seconds = 20,
    [int]$OwnerPid = 0
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing

Add-Type -Namespace AngeloToast -Name Native -MemberDefinition @'
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
'@

# Background alerts must not activate a window or take keyboard focus from the person's work.
Add-Type -ReferencedAssemblies ([System.Windows.Forms.Form].Assembly.Location) -TypeDefinition @'
namespace AngeloToast {
    public sealed class PassiveForm : System.Windows.Forms.Form {
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override System.Windows.Forms.CreateParams CreateParams {
            get {
                var parameters = base.CreateParams;
                parameters.ExStyle |= 0x08000000; // WS_EX_NOACTIVATE
                return parameters;
            }
        }
    }
}
'@

$card = [System.Drawing.ColorTranslator]::FromHtml('#191a1e')
$line = [System.Drawing.ColorTranslator]::FromHtml('#33373e')
$teal = [System.Drawing.ColorTranslator]::FromHtml('#2bc4bf')
$ink = [System.Drawing.ColorTranslator]::FromHtml('#0a0e11')
$text = [System.Drawing.ColorTranslator]::FromHtml('#f2f5f7')
$muted = [System.Drawing.ColorTranslator]::FromHtml('#9ea6b0')

$form = New-Object AngeloToast.PassiveForm
$form.FormBorderStyle = [System.Windows.Forms.FormBorderStyle]::None
$form.StartPosition = [System.Windows.Forms.FormStartPosition]::Manual
$form.TopMost = $true
$form.ShowInTaskbar = $false
$form.BackColor = $line
$form.Padding = New-Object System.Windows.Forms.Padding(1)
$form.Width = 380
$form.AutoSize = $false

$panel = New-Object System.Windows.Forms.Panel
$panel.BackColor = $card
$panel.Dock = [System.Windows.Forms.DockStyle]::Fill
$form.Controls.Add($panel)

$accent = New-Object System.Windows.Forms.Panel
$accent.BackColor = $teal
$accent.Width = 3
$accent.Dock = [System.Windows.Forms.DockStyle]::Left
$panel.Controls.Add($accent)

$y = 12
if ($Context) {
    $contextLabel = New-Object System.Windows.Forms.Label
    $contextLabel.Text = $Context
    $contextLabel.Font = New-Object System.Drawing.Font('Segoe UI', 8)
    $contextLabel.ForeColor = $teal
    $contextLabel.AutoSize = $false
    $contextLabel.Location = New-Object System.Drawing.Point(16, $y)
    $contextLabel.Size = New-Object System.Drawing.Size(348, 16)
    $panel.Controls.Add($contextLabel)
    $y += 20
}

$titleLabel = New-Object System.Windows.Forms.Label
$titleLabel.Text = $Title
$titleLabel.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 10)
$titleLabel.ForeColor = $text
$titleLabel.AutoSize = $false
$titleLabel.Location = New-Object System.Drawing.Point(16, $y)
$titleLabel.Size = New-Object System.Drawing.Size(348, 22)
$panel.Controls.Add($titleLabel)
$y += 26

$bodyLabel = New-Object System.Windows.Forms.Label
$bodyLabel.Text = $Body
$bodyLabel.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$bodyLabel.ForeColor = $muted
$bodyLabel.AutoSize = $false
$bodyLabel.Location = New-Object System.Drawing.Point(16, $y)
$bodyLabel.Size = New-Object System.Drawing.Size(348, 40)
$panel.Controls.Add($bodyLabel)
$y += 48

$ok = New-Object System.Windows.Forms.Button
$ok.Text = 'OK'
$ok.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$ok.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
$ok.FlatAppearance.BorderSize = 0
$ok.BackColor = $teal
$ok.ForeColor = $ink
$ok.Size = New-Object System.Drawing.Size(70, 26)
$ok.Location = New-Object System.Drawing.Point(294, $y)
$panel.Controls.Add($ok)

if ($OwnerPid -gt 0) {
    $open = New-Object System.Windows.Forms.Button
    $open.Text = 'Open Angelo'
    $open.Font = New-Object System.Drawing.Font('Segoe UI', 9)
    $open.FlatStyle = [System.Windows.Forms.FlatStyle]::Flat
    $open.FlatAppearance.BorderSize = 0
    $open.BackColor = [System.Drawing.ColorTranslator]::FromHtml('#1f2228')
    $open.ForeColor = $text
    $open.Size = New-Object System.Drawing.Size(110, 26)
    $open.Location = New-Object System.Drawing.Point(178, $y)
    $open.Add_Click({
        try {
            $process = Get-Process -Id $OwnerPid -ErrorAction Stop
            [AngeloToast.Native]::ShowWindow($process.MainWindowHandle, 9) | Out-Null
            [AngeloToast.Native]::SetForegroundWindow($process.MainWindowHandle) | Out-Null
        } catch { }
        $form.Close()
    })
    $panel.Controls.Add($open)
}

$form.Height = $y + 40
$area = [System.Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$form.Location = New-Object System.Drawing.Point(($area.Right - $form.Width - 20), ($area.Bottom - $form.Height - 12))

$close = { $form.Close() }
$ok.Add_Click($close)
foreach ($control in @($panel, $titleLabel, $bodyLabel, $contextLabel)) {
    if ($control) { $control.Add_Click($close) }
}

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = [Math]::Max(5, $Seconds) * 1000
$timer.Add_Tick({
    $timer.Stop()
    $form.Close()
})
$timer.Start()

[System.Media.SystemSounds]::Exclamation.Play() | Out-Null
[System.Windows.Forms.Application]::Run($form)
