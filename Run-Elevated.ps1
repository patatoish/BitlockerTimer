# Starts BitlockerTimer under an elevated PowerShell (UAC) if needed.
# Double-click or run:  powershell -ExecutionPolicy Bypass -File .\Run-Elevated.ps1

param()

$ErrorActionPreference = 'Stop'

$pathToSelf = if ($PSCommandPath) { $PSCommandPath } else { $MyInvocation.MyCommand.Path }
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $pathToSelf }

function Test-Administrator {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $p = [Security.Principal.WindowsPrincipal]::new($id)
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Administrator)) {
    $ps = Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe'
    Start-Process -FilePath $ps -Verb RunAs -WorkingDirectory $scriptDir -ArgumentList @(
        '-NoProfile',
        '-ExecutionPolicy', 'Bypass',
        '-File',
        $pathToSelf
    ) | Out-Null
    exit 0
}

Set-Location $scriptDir

$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) {
    Write-Host 'python was not found in PATH. Install Python 3.10+ or add it to PATH.' -ForegroundColor Red
    Read-Host 'Press Enter to close'
    exit 1
}

& python .\BitlockerTimer.py
if ($LASTEXITCODE -ne 0) {
    Read-Host 'Press Enter to close'
}
