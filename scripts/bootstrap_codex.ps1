param(
  [Parameter(Mandatory = $true)]
  [string]$RepoUrl,
  [string]$RepoDir = (Join-Path ([Environment]::GetFolderPath("Desktop")) "translink-ai-translator")
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Write-Step([string]$Message) {
  Write-Host "[Translink bootstrap] $Message"
}

function Fail-User([string]$Message) {
  Write-Error $Message
  exit 1
}

function Invoke-Checked {
  param(
    [string]$File,
    [string[]]$Arguments,
    [string]$WorkingDirectory = (Get-Location).Path
  )
  $previous = Get-Location
  try {
    Set-Location -LiteralPath $WorkingDirectory
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) {
      throw "Command failed: $File $($Arguments -join ' ')"
    }
  }
  finally {
    Set-Location -LiteralPath $previous
  }
}

function Find-Python312 {
  $launcher = Get-Command py -ErrorAction SilentlyContinue
  if ($null -ne $launcher) {
    & $launcher.Source -3.12 -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0) {
      return @{ File = $launcher.Source; Prefix = @("-3.12") }
    }
  }
  $python = Get-Command python -ErrorAction SilentlyContinue
  if ($null -ne $python) {
    & $python.Source -c "import sys; raise SystemExit(0 if sys.version_info >= (3,12) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) {
      return @{ File = $python.Source; Prefix = @() }
    }
  }
  return $null
}

function Get-DefaultRemoteBranch([string]$GitExe, [string]$Repository) {
  $head = & $GitExe -C $Repository symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>$null
  if ($LASTEXITCODE -eq 0 -and $head) {
    return ($head -replace '^origin/', '')
  }
  $remote = & $GitExe -C $Repository remote show origin 2>$null
  if ($LASTEXITCODE -eq 0) {
    foreach ($line in $remote) {
      if ($line -match 'HEAD branch:\s+(.+)$') {
        return $Matches[1].Trim()
      }
    }
  }
  Fail-User "Не удалось определить основную ветку origin. Проверьте, что репозиторий доступен и remote origin настроен корректно."
}

function Parse-StatusHeader([string]$StatusText) {
  $lines = $StatusText -split "`r?`n" | Where-Object { $_.Trim() -ne "" }
  if ($lines.Count -eq 0 -or -not $lines[0].StartsWith("## ")) {
    Fail-User "Не удалось разобрать статус git."
  }
  $header = $lines[0]
  $dirty = $lines.Count -gt 1
  $ahead = 0
  $behind = 0
  if ($header -match 'ahead (\d+)') { $ahead = [int]$Matches[1] }
  if ($header -match 'behind (\d+)') { $behind = [int]$Matches[1] }
  return @{
    Header = $header
    Dirty = $dirty
    Ahead = $ahead
    Behind = $behind
  }
}

$git = Get-Command git -ErrorAction SilentlyContinue
if ($null -eq $git) {
  Fail-User "Git не найден. Установите Git for Windows и повторите запуск."
}

$python = Find-Python312
if ($null -eq $python) {
  Fail-User "Python 3.12+ не найден. Установите Python 3.12 или новее и повторите запуск."
}

if (-not (Test-Path -LiteralPath $RepoDir)) {
  Write-Step "Клонирую репозиторий в $RepoDir"
  Invoke-Checked $git.Source @("clone", $RepoUrl, $RepoDir)
}
elseif (-not (Test-Path -LiteralPath (Join-Path $RepoDir ".git"))) {
  Fail-User "Папка $RepoDir уже существует, но это не git-репозиторий. Укажите другую папку или очистите текущую."
}

Write-Step "Проверяю обновления в git"
Invoke-Checked $git.Source @("-C", $RepoDir, "fetch", "--prune", "origin")
$defaultBranch = Get-DefaultRemoteBranch $git.Source $RepoDir
$statusText = (& $git.Source -C $RepoDir status --short --branch) -join "`n"
if ($LASTEXITCODE -ne 0) {
  Fail-User "Не удалось получить git status."
}
$status = Parse-StatusHeader $statusText

if ($status.Dirty -and $status.Behind -gt 0) {
  Fail-User "В репозитории есть локальные изменения и одновременно доступны обновления. Автообновление остановлено, чтобы не затереть работу. Сначала сохраните или уберите локальные изменения."
}
if ($status.Ahead -gt 0 -and $status.Behind -gt 0) {
  Fail-User "Локальная ветка расходится с origin/$defaultBranch. Автоматическое обновление остановлено. Нужна ручная синхронизация."
}
if (-not $status.Dirty -and $status.Behind -gt 0) {
  Write-Step "Подтягиваю обновления fast-forward"
  Invoke-Checked $git.Source @("-C", $RepoDir, "checkout", $defaultBranch)
  Invoke-Checked $git.Source @("-C", $RepoDir, "merge", "--ff-only", "origin/$defaultBranch")
}

$venv = Join-Path $RepoDir ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
foreach ($folder in @("input", "work", "output", "prompts", "templates")) {
  New-Item -ItemType Directory -Path (Join-Path $RepoDir $folder) -Force | Out-Null
}
if (-not (Test-Path -LiteralPath $venvPython)) {
  Write-Step "Создаю локальную .venv"
  Invoke-Checked $python.File ($python.Prefix + @("-m", "venv", $venv)) $RepoDir
}

Write-Step "Обновляю pip и ставлю зависимости"
Invoke-Checked $venvPython @("-m", "pip", "install", "--upgrade", "pip") $RepoDir
Invoke-Checked $venvPython @("-m", "pip", "install", "-e", ".[dev]") $RepoDir

Write-Step "Прогоняю health-check"
$env:PYTHONPATH = (Join-Path $RepoDir "src")
Invoke-Checked $venvPython @("-m", "translink.bootstrap", "healthcheck", "--repo-root", $RepoDir) $RepoDir

Write-Step "Готово. Репозиторий обновлён, .venv настроена, health-check пройден."
