# mb-patrol-sentinel 计划任务注册（#289④ 硬化批；形态对齐 register-patrol-task.ps1）
# 每 30 分钟错峰 :17/:47（gate 轮 :07/:27/:47 之后 10 分钟），365 天滚动；
# StartWhenAvailable：机器唤醒/恢复后补跑一轮——哨兵恰是「机器休眠导致巡检停摆」的发现线。
$ErrorActionPreference = "Stop"
$start = (Get-Date -Hour 0 -Minute 17 -Second 0)
$t = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 30) -RepetitionDuration (New-TimeSpan -Days 365)
$s = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -MultipleInstances IgnoreNew -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
$a = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "C:\Github\mb-workers\_dispatch\patrol-sentinel.vbs"
Register-ScheduledTask -TaskName "mb-patrol-sentinel" -Action $a -Trigger $t -Settings $s -Force | Out-Null
Write-Output "OK registered mb-patrol-sentinel, start=$start interval=30min"
