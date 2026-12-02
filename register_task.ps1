param(
    [string]$TaskName = "BIT-Info-Digest-Daily",
    [string]$Time = "20:00"
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BatPath = Join-Path $ProjectDir "run_digest.bat"

if (-not (Test-Path $BatPath)) {
    throw "未找到 $BatPath"
}

$Action = New-ScheduledTaskAction -Execute $BatPath -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -Daily -At $Time
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -WakeToRun

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "每日自动汇总并过滤北京理工大学公众号与教务部通知，发送至个人邮箱" `
    -Force | Out-Null

# 同步注册微信读书 Cookie 自动续期任务（每天 07:50 与 18:50，在 we-mp-rss 同步前自动续期）
$KeepaliveTaskName = "BIT-Info-Digest-Keepalive"
$KeepaliveAction = New-ScheduledTaskAction -Execute $BatPath -Argument "--keepalive-only" -WorkingDirectory $ProjectDir
$KeepaliveTriggers = @(
    (New-ScheduledTaskTrigger -Daily -At "07:50"),
    (New-ScheduledTaskTrigger -Daily -At "18:50")
)
Register-ScheduledTask `
    -TaskName $KeepaliveTaskName `
    -Action $KeepaliveAction `
    -Trigger $KeepaliveTriggers `
    -Settings $Settings `
    -Description "每日定时通过 wr_rt 自动续期微信读书 Cookie，防止 24 小时退出" `
    -Force | Out-Null

Write-Host "已注册 Windows 定时任务 [$TaskName]（每天 $Time 自动发日报）与 [$KeepaliveTaskName]（每天 07:50 / 18:50 自动续期）。"
Write-Host "如需取消，可运行: Unregister-ScheduledTask -TaskName '$TaskName','$KeepaliveTaskName' -Confirm:`$false"
