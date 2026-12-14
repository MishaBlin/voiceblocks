# Launch live 1C bench from PowerShell (no git-bash needed).
# Run from repo root:  powershell -ExecutionPolicy Bypass -File benchmark\run1c.ps1
# Picks the dshow audio device containing "CORSAIR" (override: -MicContains <text>)
# and passes its ASCII @device GUID to ffmpeg, avoiding Cyrillic name encoding entirely.
param([string]$MicContains = 'CORSAIR', [Parameter(ValueFromRemainingArguments = $true)][string[]]$ExtraArgs)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$ErrorActionPreference = 'Continue'  # ffmpeg writes device list to stderr; PS5.1 would throw on it
$sources = (ffmpeg -hide_banner -sources dshow 2>&1 | Out-String)
$ErrorActionPreference = 'Stop'

$guid = $null; $firstGuid = $null; $display = $null
foreach ($line in ($sources -split "`r?`n")) {
    $m = [regex]::Match($line, '(@device_\S+)\s+\[([^\]]+)\]\s*\(audio\)')
    if ($m.Success) {
        if (-not $firstGuid) { $firstGuid = $m.Groups[1].Value }
        if ($m.Groups[2].Value -like "*$MicContains*") { $guid = $m.Groups[1].Value; $display = $m.Groups[2].Value; break }
    }
}
if (-not $guid) { $guid = $firstGuid }
if (-not $guid) { throw 'No dshow audio device found. List with: ffmpeg -hide_banner -sources dshow' }

$env:BENCH_MIC = "audio=$guid"
Write-Host "Mic: $display"
Write-Host 'Speak after the bench1c banner appears. Ctrl+C to stop.'
Write-Host 'On Ctrl+C ffmpeg prints "Error submitting a packet to the muxer"/"Error writing trailer": that is'
Write-Host 'ffmpeg losing the pipe as docker exits, not a recognition failure.'
# cmd /c owns the pipe: a native PowerShell pipeline would re-encode binary PCM as text.
$extra = ($ExtraArgs -join ' ')  # e.g. --gate-cur
cmd /c "ffmpeg -hide_banner -loglevel error -f dshow -i `"%BENCH_MIC%`" -ac 1 -ar 16000 -f s16le -acodec pcm_s16le - | docker compose run --rm -T bench1c --model /models/ru-small $extra"
