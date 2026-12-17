param($Root,$Dest,$Mode)
$env:Path = "$PSHOME;$env:SystemRoot\System32;$env:SystemRoot"
function Invoke-WebRequest {
    param($Uri,$Headers,$OutFile,[switch]$UseBasicParsing)
    Write-Host "MOCK $([IO.Path]::GetFileName($Uri))"
    if ($Mode -eq 'offline') { throw 'offline' }
    if ($OutFile) { [IO.File]::WriteAllBytes($OutFile,[byte[]]@(42)); return }
    $hash = '0' * 64
    [pscustomobject]@{Content="$hash  analyze-windows-x64.exe`n$hash  status-windows-x64.exe"}
}
& "$Root\install.ps1" -InstallDir $Dest -Force
exit $LASTEXITCODE
