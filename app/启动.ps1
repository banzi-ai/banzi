param([switch]$Restart)
$ErrorActionPreference='Stop'
$base=(Resolve-Path -LiteralPath $PSScriptRoot).Path
$program=Join-Path $base 'site_app.py'
$python=Join-Path (Split-Path -Parent (Get-Command python.exe).Source) 'pythonw.exe'
if(-not (Test-Path -LiteralPath "$base\工作区\.private\state.sqlite")){throw '尚未初始化'}
$before=@(Get-NetTCPConnection -State Listen|Where-Object LocalPort -eq 16826)
if($before.Count){
 if($before.Count -ne 1 -or $before[0].LocalAddress -ne '127.0.0.1'){throw '端口归属不符'}
 $pidLocal=$before[0].OwningProcess
 $p=Get-CimInstance Win32_Process -Filter "ProcessId=$pidLocal"
 if($p.ExecutablePath -ne $python -or -not $p.CommandLine.Contains($program)){throw '其他服务占用端口'}
 if(-not $Restart){Write-Output '已运行';return}
 $active=& (Get-Command python.exe).Source -B -X utf8 "$base\install.py" idle
 if($LASTEXITCODE -ne 0 -or $active -ne 'idle'){throw '仍有未完成消息，未重启'}
 Stop-Process -Id $pidLocal
 Wait-Process -Id $pidLocal -Timeout 10 -ErrorAction SilentlyContinue
}
$child=Start-Process -FilePath $python -ArgumentList @('-B','-X','utf8',('"{0}"' -f $program)) -WorkingDirectory $base -WindowStyle Hidden -PassThru
foreach($j in 1..24){
 if($child.HasExited){throw '服务退出，请核对安装'}
 try{
  $v=Invoke-WebRequest -Uri 'http://127.0.0.1:16826/' -TimeoutSec 2 -UseBasicParsing
  if($v.StatusCode -eq 200){
   $listen=Get-NetTCPConnection -State Listen -LocalPort 16826
   if($listen.OwningProcess -ne $child.Id -or $listen.LocalAddress -ne '127.0.0.1'){throw '服务不匹配'}
   Write-Output "healthy pid=$($child.Id)";return
  }
 }catch{Start-Sleep -Milliseconds 350}
}
throw '健康检查逾时'
