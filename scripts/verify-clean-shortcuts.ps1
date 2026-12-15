$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_REPOSITORY -ne '232577/workbox' -or $env:GITHUB_REF -ne 'refs/heads/qa/workbox-clean-start-20261214-r1') { throw 'Hosted disposable QA only' }
if (Test-Path Env:GH_TOKEN) { throw 'Do not expose draft token to installer' }
if (-not [Environment]::UserInteractive -or (Get-Process -Id $PID).SessionId -eq 0) { throw 'Interactive Windows desktop unavailable' }
$target = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Programs\WorkBox'
$app = Join-Path $target 'WorkBox.exe'
if(Test-Path -LiteralPath $target) { throw 'Existing WorkBox program directory' }
$uninstall = '{94062298-8991-4FF2-9E56-6B837B20A5FD}_is1'
foreach($h in @('HKCU','HKLM')) {
  if(Test-Path -LiteralPath ("${h}:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$uninstall")) { throw 'Existing WorkBox registration' }
}
$setup = Join-Path $env:RUNNER_TEMP 'wb-clean-input\WorkBox-1.0.0-Setup-x64-20261214-r1.exe'
$expectedSetup = 'c0c192f1e45f6ed0d23d16d841420b1d55be756df02e030a89383c068bfcf9f6'
$expectedApp = '7c9abb8df990a389d156034a2520b7855b1a7727510155463d23b674e2b7d375'
if((Get-FileHash -LiteralPath $setup).Hash -ne $expectedSetup) {throw 'Setup hash mismatch'}
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$programs = [Environment]::GetFolderPath('Programs')
$linkName = 'WorkBox 工作箱.lnk'
if(-not $desktop -or -not $programs) { throw 'Known user folders unavailable' }
if(Test-Path -LiteralPath (Join-Path $desktop $linkName)) { throw 'Existing desktop shortcut' }
if(@(Get-ChildItem -LiteralPath $programs -Recurse -File -Filter $linkName -ErrorAction SilentlyContinue).Count) { throw 'Existing Start shortcut' }
$log = Join-Path $env:RUNNER_TEMP 'wb-clean-install.log'
$p = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/TASKS=desktopicon',('/LOG="' + $log + '"')) -WindowStyle Hidden -PassThru
if(-not $p.WaitForExit(120000) -or $p.ExitCode -ne 0) { throw 'Normal Setup failed or timed out' }
if((Get-FileHash -LiteralPath $app).Hash -ne $expectedApp) { throw 'Installed app hash mismatch' }
if(-not (Test-Path -LiteralPath ("HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$uninstall"))) { throw 'Missing normal per-user registration' }
$startLinks = @(Get-ChildItem -LiteralPath $programs -Recurse -File -Filter $linkName)
if($startLinks.Count -ne 1) { throw 'Expected one user Start link' }
$desktopLink = Join-Path $desktop $linkName
$startLink = $startLinks[0].FullName
$wsh = New-Object -ComObject WScript.Shell
$linkViolations = @()
foreach($link in @($desktopLink,$startLink)){
  if(-not (Test-Path -LiteralPath $link -PathType Leaf)) { throw 'Missing shortcut' }
  $l = $wsh.CreateShortcut($link)
  function Normalize-LinkPath([string]$p) {
    if([string]::IsNullOrWhiteSpace($p)){return ''}
    return [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($p)).TrimEnd('\')
  }
  $targetOK = (Normalize-LinkPath $l.TargetPath) -eq (Normalize-LinkPath $app)
  $workDirOK = (Normalize-LinkPath $l.WorkingDirectory) -eq (Normalize-LinkPath $target)
  $argsEmpty = [string]::IsNullOrWhiteSpace([string]$l.Arguments)
  $which = if($link -eq $desktopLink){'Desktop'}else{'Start'}
  Write-Host "$which shortcut: exact_target=$targetOK exact_working_directory=$workDirOK no_arguments=$argsEmpty"
  if(-not ($targetOK -and $workDirOK -and $argsEmpty)) {
    $profile = [Environment]::GetFolderPath('UserProfile')
    $report = [ordered]@{ kind=$which; expected=$app; target=[string]$l.TargetPath; workdir=[string]$l.WorkingDirectory; linkSize=(Get-Item -LiteralPath $link).Length }
    $sanitized = ($report | ConvertTo-Json -Compress).Replace($profile.Replace('\','\\'), '<runner-profile>')
    Write-Host $sanitized
    $linkViolations += $which
  }
}
if($linkViolations.Count){throw ('Shortcut contract failed: ' + ($linkViolations -join ', '))}
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
function Get-ExactAppPids {
  @(Get-Process -Name WorkBox -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $app } | ForEach-Object Id)
}
function Find-Element([string]$name) {
  $pids = @(Get-ExactAppPids)
  if(-not $pids.Count) { return }
  $condition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty,$name)
  foreach($top in [Windows.Automation.AutomationElement]::RootElement.FindAll([Windows.Automation.TreeScope]::Children,[Windows.Automation.Condition]::TrueCondition)){
    if($top.Current.ProcessId -notin $pids -or $top.Current.IsOffscreen) { continue }
    if($top.Current.Name -eq $name){return $top}
    foreach($found in $top.FindAll([Windows.Automation.TreeScope]::Descendants,$condition)){
      if(-not $found.Current.IsOffscreen){return $found}
    }
  }
}
function Wait-Element([string]$name) {
  $deadline = [DateTime]::UtcNow.AddSeconds(30)
  do { $found = Find-Element $name; if($found){return $found}; Start-Sleep -Milliseconds 400 } until([DateTime]::UtcNow -ge $deadline)
  throw ('Expected visible UI missing: ' + $name)
}
function Invoke-Button([string]$accessible,[string]$fallback) {
  $el = Find-Element $accessible
  if(-not $el){ $el = Wait-Element $fallback }
  $el.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}
if(@(Get-ExactAppPids).Count) {throw 'Silent Setup unexpectedly launched WorkBox'}
Start-Process -FilePath $desktopLink
$null = Wait-Element '欢迎使用 WorkBox · 首次设置'
$null = Wait-Element '第 1 步，共 3 步 · 选择保存位置'
Invoke-Button '首次设置下一步' '下一步'
$null = Wait-Element '第 2 步，共 3 步 · 选择工作模式'
Invoke-Button '首次设置下一步' '下一步'
$null = Wait-Element '第 3 步，共 3 步 · 开始使用'
Invoke-Button '完成首次设置' '完成设置'
$deadline = [DateTime]::UtcNow.AddSeconds(10)
while((Find-Element '欢迎使用 WorkBox · 首次设置') -and [DateTime]::UtcNow -lt $deadline){Start-Sleep -Milliseconds 300}
if(Find-Element '欢迎使用 WorkBox · 首次设置'){throw 'Wizard did not finish'}
$first = @(Get-ExactAppPids)
if($first.Count -ne 1){throw 'Expected existing WorkBox process after setup'}
Start-Process -FilePath $startLink
foreach($name in @('待开发','待交付','已完成')){$null = Wait-Element $name}
$final = @(Get-ExactAppPids)
if($final.Count -ne 1 -or $final[0] -ne $first[0]) {throw 'Start shortcut did not reuse the exact installed WorkBox instance'}
[ordered]@{ status='passed'; source='46bc52d59d5f11823a14ea99c529d151e7c960ca'; setup_sha256=$expectedSetup; app_sha256=$expectedApp; clean_install=$true; desktop_first_run=$true; start_same_process_board=$true; used_real_customer_data=$false } | ConvertTo-Json -Compress
