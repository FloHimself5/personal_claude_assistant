<#
.SYNOPSIS
  Set up Windows 10/11 for the assistant: git, ffmpeg and uv through winget, Python deps, first config files.
.DESCRIPTION
  Run from the repo root in PowerShell:
      powershell -ExecutionPolicy Bypass -File scripts\bootstrap\windows.ps1 [-WithNode] [-WithTailscale] [-NoVoice]
  Safe to run again. Native Windows is the least tested path (docs/platforms.md): Docker Desktop or WSL2 with
  scripts/bootstrap/linux.sh gives the same setup as a Linux box.
#>
param(
    [switch]$WithNode,
    [switch]$WithTailscale,
    [switch]$NoVoice
)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
    throw "winget not found. Install 'App Installer' from the Microsoft Store, or install Git, FFmpeg and uv by hand."
}

function Install-Package([string]$Id) {
    winget list --id $Id --exact --accept-source-agreements | Out-Null
    if ($LASTEXITCODE -ne 0) {
        winget install --id $Id --exact --silent --accept-package-agreements --accept-source-agreements
    }
}

Install-Package "Git.Git"            # updates, debugger worktrees
Install-Package "Gyan.FFmpeg"        # Opus spoken replies
Install-Package "astral-sh.uv"       # Python + virtualenv + lock file
if ($WithNode) { Install-Package "OpenJS.NodeJS.LTS" }        # only for sub-agents with npx/node MCP servers
if ($WithTailscale) { Install-Package "Tailscale.Tailscale" }  # private HTTPS address for the phone app

# winget changes PATH for new shells only
$env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [Environment]::GetEnvironmentVariable("Path", "User")

$extras = @("--extra", "secrets")                 # mail password from Windows Credential Manager
if (-not $NoVoice) { $extras += @("--extra", "voice") }   # faster-whisper speech-to-text
uv sync @extras
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

$templates = @{ "config.example.yaml" = "config.yaml"; ".env.example" = ".env"; "agents.example.yaml" = "agents.yaml" }
foreach ($src in $templates.Keys) {
    $dst = $templates[$src]
    if (-not (Test-Path $dst)) { Copy-Item $src $dst; Write-Host "created $dst" }
}
if (-not (Test-Path "workspace")) { Copy-Item "workspace.example" "workspace" -Recurse; Write-Host "created workspace\" }

Write-Host @"

Done. Next steps:
  1. Fill in .env and config.yaml (docs\setup.md). Set logging.dir if you want the logs somewhere else
     than %LOCALAPPDATA%\personal-claude-assistant.
  2. Claude login for this user:   uv run jarvis-claude auth login     (or set ANTHROPIC_API_KEY in .env)
  3. Try it:                       uv run assistant -v
  4. Start it at logon:            uv run python scripts\install_service.py   (a Task Scheduler task)
     Several instances:            uv run jarvis-instances new <name>         (docs\instances.md)
     Details and NSSM by hand:     docs\platforms.md, section "Windows"
"@
