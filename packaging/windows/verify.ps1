$ErrorActionPreference = "Stop"
function Invoke-CheckedApp([string]$Path, [string]$Arguments) {
    Write-Host "Validating $Path $Arguments"
    $report = Join-Path $env:RUNNER_TEMP "feishu-ci.json"
    if (Test-Path $report) { Remove-Item -LiteralPath $report }
    $proc = Start-Process -FilePath $Path -ArgumentList $Arguments -PassThru
    if (!$proc.WaitForExit(150000)) { throw "Application did not finish within 150s" }
    if (Test-Path $report) { Get-Content -LiteralPath $report }
    if ($proc.ExitCode -ne 0) { throw "Application failed with exit code $($proc.ExitCode)" }
}
$installer = (Get-ChildItem release/*-setup.exe).FullName
$location = Join-Path $env:GITHUB_WORKSPACE "build/飞书 安装验证"
$archive = Join-Path $env:RUNNER_TEMP "飞书 免安装验证"
$zip = "release/Feishu-Alarm-0.1.0-preview-windows-x64.zip"
Compress-Archive -Path dist/FeishuAlarm -DestinationPath $zip
Expand-Archive -Path $zip -DestinationPath $archive
Invoke-CheckedApp "$archive/FeishuAlarm/FeishuAlarm.exe" "--self-test"
Invoke-CheckedApp $installer "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=`"$location`""
Invoke-CheckedApp "$location/FeishuAlarm.exe" "--self-test"
python -X utf8 packaging/windows/verify_installed.py "$location/FeishuAlarm.exe" fresh
if ($LASTEXITCODE -ne 0) { throw "Installed app startup failed" }
Invoke-CheckedApp $installer "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /DIR=`"$location`""
python -X utf8 packaging/windows/verify_installed.py "$location/FeishuAlarm.exe" upgraded
if ($LASTEXITCODE -ne 0) { throw "Upgraded app startup failed" }
Invoke-CheckedApp "$location/unins000.exe" "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART"
if (Test-Path "$location/FeishuAlarm.exe") { throw "Uninstall did not finish" }
python -X utf8 packaging/windows/verify_installed.py "$location/FeishuAlarm.exe" removed
if ($LASTEXITCODE -ne 0) { throw "Uninstall checks failed" }
Get-ChildItem release -File | Where-Object { $_.Extension -in '.zip','.exe' } |
    ForEach-Object { (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLower() + "  " + $_.Name } |
    Set-Content -Path release/SHA256SUMS.txt -Encoding ascii
