param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [Parameter(Mandatory = $true)][int]$AppId,
    [switch]$ShowErrors
)

$ErrorActionPreference = 'Stop'
$install = (Get-Item -LiteralPath $InstallDir).FullName
$stage = (Get-Item -LiteralPath $PSScriptRoot).FullName
if ((Split-Path -Parent $stage) -ne $install -or
    (Split-Path -Leaf $stage) -notlike '.tabatab-update-*' -or
    (Get-Item -LiteralPath $stage).LinkType) {
    throw 'Unsafe update staging directory.'
}

$exeName = 'TABaTAB Cash.exe'
$exe = Join-Path $install $exeName
$bundle = Join-Path $stage 'bundle'
$backup = Join-Path $stage 'backup'
$saved = @()
$placed = @()
$committed = $false
function Open-Application {
    $startup = New-Object System.Diagnostics.ProcessStartInfo
    $startup.FileName = $exe
    $startup.WorkingDirectory = $install
    $startup.UseShellExecute = $true
    [Diagnostics.Process]::Start($startup) | Out-Null
}
try {
    $running = Get-Process -Id $AppId -ErrorAction SilentlyContinue
    if ($running -and -not $running.WaitForExit(90000)) {
        throw 'TABaTAB Cash est toujours ouvert.'
    }
    $others = Get-Process -Name 'TABaTAB Cash' -ErrorAction SilentlyContinue
    if ($others | Where-Object { $_.Path -eq $exe }) {
        throw 'Fermez les autres fenêtres TABaTAB Cash de ce dossier et relancez la mise à jour.'
    }
    foreach ($name in @($exeName, '_internal')) {
        foreach ($parent in @($install, $bundle)) {
            $item = Get-Item -LiteralPath (Join-Path $parent $name)
            if ($item.LinkType) {
                throw 'Un composant de TABaTAB est un lien et ne peut pas être remplacé.'
            }
        }
    }
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    foreach ($name in @($exeName, '_internal')) {
        Move-Item -LiteralPath (Join-Path $install $name) -Destination (Join-Path $backup $name)
        $saved += $name
    }
    foreach ($name in @('_internal', $exeName)) {
        Move-Item -LiteralPath (Join-Path $bundle $name) -Destination (Join-Path $install $name)
        $placed += $name
    }
    Open-Application
    $committed = $true
}
catch {
    $problem = $_.Exception.Message
    try {
        foreach ($name in $placed) {
            Move-Item -LiteralPath (Join-Path $install $name) -Destination (Join-Path $bundle $name)
        }
        foreach ($name in $saved) {
            Move-Item -LiteralPath (Join-Path $backup $name) -Destination (Join-Path $install $name)
        }
        if ($saved.Count -gt 0) {
            Open-Application
        }
    }
    catch {
        $problem += "`nLes anciens fichiers disponibles sont dans $backup.`n$($_.Exception.Message)"
    }
    Write-Error $problem -ErrorAction Continue
    if ($ShowErrors) {
        Add-Type -AssemblyName System.Windows.Forms
        [Windows.Forms.MessageBox]::Show($problem, 'Mise à jour de TABaTAB Cash', 'OK', 'Error') | Out-Null
    }
    exit 1
}
finally {
    if ($committed) {
        # Never walk into links from the replaced runtime while cleaning up.
        $directories = [Collections.Generic.Stack[string]]::new()
        $directories.Push($stage)
        $containsLinks = $false
        while ($directories.Count -gt 0 -and -not $containsLinks) {
            foreach ($item in (Get-ChildItem -LiteralPath $directories.Pop() -Force)) {
                if ($item.LinkType) {
                    $containsLinks = $true
                    break
                }
                if ($item.PSIsContainer) { $directories.Push($item.FullName) }
            }
        }
        if (-not $containsLinks) {
            Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
