<#
.SYNOPSIS
    Sets up a Windows 11 laptop to use a shared Pronis guest build, or undoes it.

.DESCRIPTION
    Installs what the guest build needs, each step skipped when already present,
    so running the script twice is safe:

      1. Tailscale (winget), the private network the owner's model is reached on.
      2. uv (Astral's installer, pinned), which the app uses to install the engine.
      3. The Pronis installer found next to this script (Pronis_*-setup.exe).
      4. Tailscale sign-in, in the browser.

    Git and Rust are not needed: the installer carries the engine source and a
    prebuilt Rust wheel.

    uv comes from Astral's installer rather than winget because the app looks
    for uv.exe in fixed folders (~\.local\bin among them) and does not search
    PATH; winget puts uv under WinGet\Links, which the app would not find.

    The script records what it installed in a state file. -Uninstall removes
    only those programs, signs the laptop out of Tailscale first, and deletes
    the app's data (~\.openjarvis and its WebView folder), leaving the laptop
    as it was before.

.PARAMETER Uninstall
    Remove what this script installed, and the app's data.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup-guest.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\setup-guest.ps1 -Uninstall
#>
[CmdletBinding()]
param([switch]$Uninstall)

# Continue, not Stop: Windows PowerShell 5.1 turns a native program's stderr into a
# terminating error under Stop. Every step checks its own result and throws.
$ErrorActionPreference = 'Continue'

# Pinned so a later uv release cannot change what a guest laptop gets untested.
$UvVersion = '0.13.1'
$UvDir = Join-Path $HOME '.local\bin'
$TailscaleExe = Join-Path $env:ProgramFiles 'Tailscale\tailscale.exe'
$UvExe = Join-Path $UvDir 'uv.exe'
$AppDir = Join-Path $env:LOCALAPPDATA 'Pronis'
$AppUninstaller = Join-Path $AppDir 'uninstall.exe'
# Builds before the rename installed as OpenJarvis; uninstalling still removes that copy.
$OldAppUninstaller = Join-Path $env:LOCALAPPDATA 'OpenJarvis\uninstall.exe'
$StateFile = Join-Path $env:LOCALAPPDATA 'openjarvis-guest-setup.json'

function Step([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }
function Done([string]$Text) { Write-Host "   $Text" -ForegroundColor Green }

function Read-State {
    if (Test-Path $StateFile) {
        return @(Get-Content $StateFile -Raw | ConvertFrom-Json)
    }
    return @()
}

function Add-State([string]$Name) {
    $state = @(Read-State) + $Name | Select-Object -Unique
    ConvertTo-Json -InputObject @($state) | Set-Content -Path $StateFile -Encoding UTF8
}

function Install-Winget([string]$Id, [string]$Exe, [string]$Name) {
    Step $Name
    if (Test-Path $Exe) { Done "already installed ($Exe)"; return }
    winget install --exact --id $Id --source winget --silent `
        --accept-package-agreements --accept-source-agreements
    if ($LASTEXITCODE -ne 0) { throw "winget could not install $Id (exit $LASTEXITCODE)" }
    if (-not (Test-Path $Exe)) { throw "$Id installed but $Exe is missing" }
    Add-State $Id
    Done "installed"
}

function Install-Guest {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'winget is missing: install "App Installer" from the Microsoft Store, then run this again.'
    }

    Install-Winget 'Tailscale.Tailscale' $TailscaleExe 'Tailscale'

    Step 'uv'
    if (Test-Path $UvExe) {
        Done "already installed ($UvExe)"
    } else {
        $env:UV_INSTALL_DIR = $UvDir
        Invoke-RestMethod "https://astral.sh/uv/$UvVersion/install.ps1" | Invoke-Expression
        if (-not (Test-Path $UvExe)) { throw "the uv installer finished but $UvExe is missing" }
        Add-State 'uv'
        Done "installed $UvVersion"
    }

    Step 'Pronis'
    if (Test-Path $AppUninstaller) {
        Done "already installed ($AppDir)"
    } else {
        $setup = Get-ChildItem -Path $PSScriptRoot -Filter 'Pronis_*-setup.exe' |
            Sort-Object LastWriteTime -Descending | Select-Object -First 1
        if (-not $setup) { throw "no Pronis_*-setup.exe next to this script in $PSScriptRoot" }
        Start-Process -FilePath $setup.FullName -ArgumentList '/S' -Wait
        if (-not (Test-Path $AppUninstaller)) { throw "the installer ran but $AppUninstaller is missing" }
        Add-State 'Pronis'
        Done "installed from $($setup.Name)"
    }

    Step 'Tailscale sign-in'
    & $TailscaleExe status > $null
    if ($LASTEXITCODE -eq 0) {
        Done 'already signed in'
    } else {
        Write-Host '   Sign in with the account the owner shared his computer with: a browser'
        Write-Host '   window opens, or a link is printed below; open it.'
        & $TailscaleExe up
        if ($LASTEXITCODE -ne 0) { throw "tailscale up failed (exit $LASTEXITCODE)" }
        Done 'signed in'
    }

    Write-Host "`nReady. Open Pronis from the Start menu; the first start takes a few minutes." -ForegroundColor Green
}

function Uninstall-Guest {
    $state = @(Read-State)

    Step 'Pronis'
    $removed = $false
    # An OpenJarvis install this script made updates itself into the Pronis folder, so that copy is ours too.
    if (($state -contains 'Pronis' -or $state -contains 'OpenJarvis') -and (Test-Path $AppUninstaller)) {
        Start-Process -FilePath $AppUninstaller -ArgumentList '/S' -Wait
        $removed = $true
    }
    if ($state -contains 'OpenJarvis' -and (Test-Path $OldAppUninstaller)) {
        Start-Process -FilePath $OldAppUninstaller -ArgumentList '/S' -Wait
        $removed = $true
    }
    if ($removed) { Done 'removed' } else { Done 'not installed by this script, left alone' }

    Step 'App data'
    foreach ($dir in @((Join-Path $HOME '.openjarvis'),
                       (Join-Path $env:LOCALAPPDATA 'com.openjarvis.desktop'),
                       (Join-Path $env:APPDATA 'com.openjarvis.desktop'))) {
        if (Test-Path $dir) { Remove-Item -Recurse -Force $dir; Done "deleted $dir" }
    }

    Step 'uv'
    if ($state -contains 'uv' -and (Test-Path $UvExe)) {
        & $UvExe cache clean > $null
        # The app's uv sync also fetched a managed Python; uv keeps it under these two.
        foreach ($path in @($UvExe, (Join-Path $UvDir 'uvx.exe'), (Join-Path $UvDir 'uvw.exe'),
                           (Join-Path $env:APPDATA 'uv'), (Join-Path $env:LOCALAPPDATA 'uv'))) {
            if (Test-Path $path) { Remove-Item -Recurse -Force $path }
        }
        Done 'removed'
    } else { Done 'not installed by this script, left alone' }

    Step 'Tailscale'
    if ($state -contains 'Tailscale.Tailscale') {
        if (Test-Path $TailscaleExe) { & $TailscaleExe logout > $null }
        winget uninstall --exact --id Tailscale.Tailscale --silent
        Done 'signed out and removed'
    } else { Done 'not installed by this script, left alone' }

    # Only laptops set up before the installer carried the engine have Git from here.
    Step 'Git'
    if ($state -contains 'Git.Git') {
        winget uninstall --exact --id Git.Git --silent
        Done 'removed'
    } else { Done 'not installed by this script, left alone' }

    if (Test-Path $StateFile) { Remove-Item -Force $StateFile }
    Write-Host "`nDone: the laptop is back as it was before the setup." -ForegroundColor Green
}

if ($Uninstall) { Uninstall-Guest } else { Install-Guest }
