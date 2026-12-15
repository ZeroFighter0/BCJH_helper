# 重新编译入口 exe（改完 BCJH.cs 后执行）
$ErrorActionPreference = 'Stop'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$out = Join-Path $PSScriptRoot '..\BCJH.exe'
& $csc /nologo /target:exe /platform:anycpu /codepage:65001 /out:"$out" "$PSScriptRoot\BCJH.cs"
if ($LASTEXITCODE -ne 0) { throw "编译失败: $LASTEXITCODE" }
Get-Item $out | Select-Object Name, Length, LastWriteTime
