param([string] $Stage)
$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false)
$entry = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot 'tracker.py')).Path
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw)) { throw "Missing pythonw.exe" }
if ($Stage) {
    $target = Join-Path $Stage 'to-spec\SKILL.md'
    $backup = Join-Path $Stage 'backup'
    $desktop = Join-Path $Stage 'desktop'
} else {
    $target = Join-Path $env:USERPROFILE '.codex\skills\to-spec\SKILL.md'
    $backup = Join-Path $env:LOCALAPPDATA 'SpecTracker\backups'
    $desktop = [Environment]::GetFolderPath('Desktop')
}
$shortcut = Join-Path $desktop 'Spec 管理台.lnk'
$wsh = New-Object -ComObject WScript.Shell
$link = $wsh.CreateShortcut($shortcut)
$arguments = '-B "' + $entry + '"'
$exists = Test-Path -LiteralPath $shortcut
if ($exists -and ($link.TargetPath -ne $pythonw -or $link.Arguments -ne $arguments)) {
    throw '已有不同的快捷方式，未覆盖。'
}

$original = [IO.File]::ReadAllText($target, $utf8)
$block = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'to-spec-step.md'), $utf8)
$block = $block.Replace('@PY@',$python.Replace("'","''")).Replace('@ENTRY@',$entry.Replace("'","''"))
$start = '<!-- local-spec-tracker:start -->'
$end = '<!-- local-spec-tracker:end -->'
if ($original.Contains($start) -or $original.Contains($end)) {
    if (!$original.Contains($block)) { throw '现有接入段与本版不同。请保留并核查原文。' }
    $updated = $original
} else {
    $pos = $original.IndexOf('## Validation')
    if ($pos -lt 0) { throw '找不到 to-spec 预期的发布章节。' }
    $updated = $original.Insert($pos, $block + [Environment]::NewLine + [Environment]::NewLine)
}
if ($updated -cne $original) {
    [IO.Directory]::CreateDirectory($backup) | Out-Null
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $saved = Join-Path $backup "to-spec-$stamp.md"
    $temp = Join-Path (Split-Path -Parent $target) "to-spec-$stamp.tmp"
    if ([IO.File]::ReadAllText($target,$utf8) -cne $original) { throw '安装前技能已改变。' }
    [IO.File]::WriteAllText($temp, $updated, $utf8)
    [IO.File]::Replace($temp,$target,$saved)
    if ([IO.File]::ReadAllText($target,$utf8) -cne $updated -or [IO.File]::ReadAllText($saved,$utf8) -cne $original) {
        throw '技能或原始备份核对失败。'
    }
    Write-Output ("Backup " + $saved)
}
if (!$exists) {
    $link.TargetPath = $pythonw
    $link.Arguments = $arguments
    $link.WorkingDirectory = $PSScriptRoot
    $link.Description = '本机 Spec 与直属工单管理台'
    $link.Save()
}
$check = $wsh.CreateShortcut($shortcut)
if ($check.TargetPath -ne $pythonw -or $check.Arguments -ne $arguments -or $check.WorkingDirectory -ne $PSScriptRoot) {
    throw '快捷方式回读不匹配。'
}
Write-Output ("Verified " + $shortcut)
Write-Output ("Verified " + $target)
