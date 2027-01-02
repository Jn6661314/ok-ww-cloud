# Local only. No package manager, web client or OK-WW process.
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$files = @('Duel.cs', 'Policy.cs', 'Rollout.cs', 'Forecast.cs', 'Race.cs') | ForEach-Object {Join-Path $PSScriptRoot $_}
Add-Type -Path $files -CompilerOptions '/optimize+'
[DuelLab.Lab]::RacePath((Join-Path $PSScriptRoot 'race.bin.gz'))
[DuelLab.Lab]::LoadDecision((Join-Path $PSScriptRoot 'decision.json.gz'))
[DuelLab.Lab]::Serve()
