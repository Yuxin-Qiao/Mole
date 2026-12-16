$ErrorActionPreference = 'Stop'
$major = $PSVersionTable.PSVersion.Major
$hostExe = (Get-Process -Id $PID).Path
$word = [string][char]0x6d4b + [char]0x8bd5
$temp = Join-Path $env:RUNNER_TEMP "cli $major $word"
New-Item -Type Directory -Path $temp | Out-Null
Write-Host "PowerShell $($PSVersionTable.PSVersion)"
. ./win/lib/core/ui.ps1
. ./win/lib/core/history.ps1
$log = Join-Path $temp 'operations.log'
[IO.File]::WriteAllText("$log.old", "# ========== clean run=a1 session started at 2026-10-15 10:00:00 ==========`n[2026-10-15 10:00:01] [clean run=a1] REMOVED C:\Temp\$word (1KB)")
[IO.File]::WriteAllText($log, "[2026-10-15 10:00:02] [clean run=a1] FAILED C:\Temp\two (refused)`n[2026-10-15 10:00:03] [purge run=b2] REMOVED C:\Temp\three (-)`n[2026-10")
function Digest { (Get-FileHash -LiteralPath @($log,"$log.old")).Hash -join ',' }
$before = Digest
$h = Read-MoleHistory -Path $log
foreach ($limit in 1,2,20) {
    $report = ConvertTo-MoleHistoryJson -History $h -Limit $limit -LogPath $log | ConvertFrom-Json
    $want = @('C:\Temp\three', 'C:\Temp\two', "C:\Temp\$word") | Select-Object -First $limit
    if (($report.operations.path -join ',') -ne ($want -join ',')) { throw "operation order $limit" }
    if ($limit -gt 1 -and ($report.sessions.run_id -join ',') -ne 'b2,a1') { throw 'session order' }
}
if ($before -ne (Digest)) { throw 'history changed' }
Write-Host 'history passed'
function Get-TerminalSize { @{Width=$script:columns; Height=30} }
foreach ($script:columns in 80,120) {
    $label = $word + "e" + [char]0x301 + [char]::ConvertFromUtf32(0x1f431)
    if ((Get-TerminalTextWidth $label) -ne 7) { throw 'unicode cells' }
    $esc = [char]27
    foreach ($name in @($label, ($label * 24), ("$esc[31m" + $label + "$esc[0m"))) {
        $row = Format-SizeListEntry -Name $name -Size '1 MB' -NameWidth 110
        if ($row.Contains($esc) -or (Get-TerminalTextWidth $row) -ne ($columns - 7)) { throw "row width $columns" }
    }
}
Write-Host 'width passed'
$archive = Get-ChildItem ./win/release/*.zip | Select-Object -First 1
$pkg = Join-Path $temp package
Expand-Archive -LiteralPath $archive.FullName -DestinationPath $pkg
$version = (Get-Content ./win/VERSION -Raw).Trim()
foreach ($folder in @((Resolve-Path ./win).Path,$pkg)) {
    $text = & $hostExe -NoProfile -NonInteractive -File "$folder\mole.ps1" --version
    if ($LASTEXITCODE -ne 0 -or ($text -join ' ') -notmatch [regex]::Escape($version)) { throw 'version mismatch' }
}
Write-Host "signature $((Get-AuthenticodeSignature -FilePath "$pkg\mo.exe").Status)"
$installed = Join-Path $temp installed
& $hostExe -NoProfile -NonInteractive -File "$pkg\install.ps1" -InstallDir $installed
if ($LASTEXITCODE -ne 0 -or !(Test-Path "$installed\mo.cmd")) { throw 'install failed' }
$initial = (Get-FileHash "$installed\mole.ps1").Hash
& $hostExe -NoProfile -NonInteractive -File "$pkg\install.ps1" -InstallDir $installed
$refusal = $LASTEXITCODE
if ($refusal -eq 0 -or $initial -ne (Get-FileHash "$installed\mole.ps1").Hash) { throw 'unexpected replacement' }
Write-Host "repeat refusal $refusal, existing installation intact"
exit 0
