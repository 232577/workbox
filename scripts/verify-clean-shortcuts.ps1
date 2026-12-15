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
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using System.Threading;

[ComImport, Guid("00021401-0000-0000-C000-000000000046")]
class ShellLink {}

[ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IShellLinkNative {
    void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder path, int max, IntPtr findData, uint flags);
    void GetIDList(out IntPtr item);
    void SetIDList(IntPtr item);
    void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int max);
    void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
    void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int max);
    void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
    void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder args, int max);
}
public static class ReadWorkBoxShortcut {
    public static string[] Read(string file) {
        string[] fields = null; Exception error = null;
        var task = new Thread(() => {
            object shell = null;
            try {
                shell = new ShellLink();
                ((IPersistFile)shell).Load(file, 0);
                var link = (IShellLinkNative)shell;
                var target = new StringBuilder(32768);
                var work = new StringBuilder(32768);
                var args = new StringBuilder(32768);
                link.GetPath(target,target.Capacity,IntPtr.Zero,0);
                link.GetWorkingDirectory(work,work.Capacity);
                link.GetArguments(args,args.Capacity);
                fields = new [] {target.ToString(),work.ToString(),args.ToString()};
            } catch(Exception ex) { error = ex; }
            finally { if(shell != null) Marshal.FinalReleaseComObject(shell); }
        });
        task.SetApartmentState(ApartmentState.STA);
        task.Start(); task.Join();
        if(error != null) throw error;
        return fields;
    }
}
'@
$linkViolations = @()
foreach($link in @($desktopLink,$startLink)){
  if(-not (Test-Path -LiteralPath $link -PathType Leaf)) { throw 'Missing shortcut' }
  $fields = [ReadWorkBoxShortcut]::Read($link)
  $l = [pscustomobject]@{TargetPath=$fields[0];WorkingDirectory=$fields[1];Arguments=$fields[2]}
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
$null = Wait-Element '项目工作根目录'
$null = Wait-Element 'ZIP 归档根目录'
Invoke-Button '首次设置下一步' '下一步'
$null = Wait-Element '通用模式（推荐）'
$null = Wait-Element '自动交付模式'
Invoke-Button '首次设置下一步' '下一步'
$null = Wait-Element '首次设置确认摘要'
$null = Wait-Element '完成首次设置'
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
