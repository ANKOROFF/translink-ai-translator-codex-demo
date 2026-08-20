param(
  # Optional explicit interpreter. When omitted, the Windows Python Launcher
  # is preferred and only Python 3.12+ candidates are considered.
  [string]$Python = "",
  [string]$Output = "dist"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Invoke-Checked {
  param(
    [Parameter(Mandatory = $true)][string]$File,
    [Parameter(Mandatory = $false)][string[]]$Arguments = @()
  )
  & $File @Arguments
  if ($LASTEXITCODE -ne 0) {
    throw "Command failed with exit code ${LASTEXITCODE}: $File $($Arguments -join ' ')"
  }
}

function Get-Version {
  param(
    [Parameter(Mandatory = $true)][string]$File,
    [Parameter(Mandatory = $false)][string[]]$PrefixArguments = @()
  )
  $versionText = & $File @PrefixArguments -c "import sys; print('.'.join(map(str, sys.version_info[:3])))" 2>&1
  if ($LASTEXITCODE -ne 0) {
    return $null
  }
  try {
    return [version]($versionText | Select-Object -Last 1)
  } catch {
    return $null
  }
}

function Find-Python312 {
  # An explicitly supplied interpreter is still checked; it is never trusted
  # merely because it is named "python".
  if ($Python) {
    $explicit = Get-Command $Python -ErrorAction SilentlyContinue
    if ($null -eq $explicit) {
      throw "Requested Python interpreter was not found: $Python"
    }
    $version = Get-Version $explicit.Source
    if ($null -eq $version -or $version -lt [version]'3.12') {
      throw "Python >= 3.12 is required; requested interpreter is $version"
    }
    return @{ File = $explicit.Source; Prefix = @(); Version = $version }
  }

  $launcher = Get-Command py -ErrorAction SilentlyContinue
  if ($null -ne $launcher) {
    foreach ($selector in @('-3.14', '-3.13', '-3.12')) {
      $version = Get-Version $launcher.Source @($selector)
      if ($null -ne $version -and $version -ge [version]'3.12') {
        return @{ File = $launcher.Source; Prefix = @($selector); Version = $version }
      }
    }
  }

  $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
  if ($null -ne $pythonCommand) {
    $version = Get-Version $pythonCommand.Source
    if ($null -ne $version -and $version -ge [version]'3.12') {
      return @{ File = $pythonCommand.Source; Prefix = @(); Version = $version }
    }
  }
  throw "Python >= 3.12 was not found. Install it or use -Python with an explicit interpreter."
}

$selected = Find-Python312
Write-Host "Using Python $($selected.Version): $($selected.File) $($selected.Prefix -join ' ')"

$buildVenv = Join-Path $root ".build-venv"
$venvPython = Join-Path $buildVenv "Scripts\python.exe"
$existingVenvVersion = if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
  Get-Version $venvPython
} else {
  $null
}
if ($null -ne $existingVenvVersion -and $existingVenvVersion -lt [version]'3.12') {
  Remove-Item -LiteralPath $buildVenv -Recurse -Force
  $existingVenvVersion = $null
}
if ($null -eq $existingVenvVersion) {
  Invoke-Checked $selected.File ($selected.Prefix + @("-m", "venv", $buildVenv))
}
$venvVersion = Get-Version $venvPython
if ($null -eq $venvVersion -or $venvVersion -lt [version]'3.12') {
  throw "Build virtual environment does not provide Python >= 3.12: $venvVersion"
}
Write-Host "Using isolated build environment: $venvPython (Python $venvVersion)"

# Absolute paths only: PyInstaller resolves relative --paths/--add-data
# source arguments relative to --specpath (the generated .spec's own
# location), not the process's current directory -- passing "src" and
# "src/translink/mvp/static;translink/mvp/static" as-is made PyInstaller
# look for "<root>\build\src\translink\mvp\static" and fail. Every
# source/data path handed to PyInstaller below is therefore built from
# $ProjectRoot up front, never left relative.
$ProjectRoot = $root
$SrcPath = Join-Path $ProjectRoot "src"
$StaticPath = Join-Path $SrcPath "translink\mvp\static"
$LauncherPath = Join-Path $ProjectRoot "scripts\translink_launcher.py"
$DistPath = Join-Path $ProjectRoot $Output
$BuildPath = Join-Path $ProjectRoot "build"
$SpecPath = $BuildPath

# Preflight: fail closed before invoking PyInstaller at all if any required
# real input is missing, rather than letting PyInstaller fail mid-build.
if (-not (Test-Path -LiteralPath $StaticPath -PathType Container)) {
  throw "Required static asset directory is missing: $StaticPath"
}
$staticIndexSource = Join-Path $StaticPath "index.html"
if (-not (Test-Path -LiteralPath $staticIndexSource -PathType Leaf)) {
  throw "Required static asset is missing: $staticIndexSource"
}
if (-not (Test-Path -LiteralPath $LauncherPath -PathType Leaf)) {
  throw "Required launcher script is missing: $LauncherPath"
}

$outputRoot = $DistPath
$package = Join-Path $outputRoot "TranslinkTranslator"
$zip = Join-Path $outputRoot "TranslinkTranslator.zip"
$buildRoot = $BuildPath
# Only build products are removed; customer input/output/data are untouched.
Remove-Item -LiteralPath $package -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath (Join-Path $buildRoot "pyinstaller") -Recurse -Force -ErrorAction SilentlyContinue
# A stale generated .spec at $SpecPath must never be able to preserve the
# old bad relative --add-data path from a previous run.
Remove-Item -LiteralPath (Join-Path $SpecPath "TranslinkTranslator.spec") -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force -Path $outputRoot | Out-Null

Invoke-Checked $venvPython @("-m", "pip", "install", "--upgrade", "pip")
Invoke-Checked $venvPython @("-m", "pip", "install", ".", "pyinstaller")
Invoke-Checked $venvPython @(
  "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
  "--name", "TranslinkTranslator", "--distpath", $DistPath,
  "--workpath", (Join-Path $BuildPath "pyinstaller"), "--specpath", $SpecPath,
  "--paths", $SrcPath, "--add-data", "$StaticPath;translink/mvp/static",
  $LauncherPath
)

$exe = Join-Path $package "TranslinkTranslator.exe"
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) {
  throw "PyInstaller completed but expected executable is missing: $exe"
}
$staticAsset = Join-Path $package "translink\mvp\static\index.html"
if (-not (Test-Path -LiteralPath $staticAsset -PathType Leaf)) {
  throw "Bundled UI asset is missing: $staticAsset"
}
New-Item -ItemType Directory -Force -Path (Join-Path $package "input"), (Join-Path $package "output"), (Join-Path $package "data"), (Join-Path $package "logs") | Out-Null

Compress-Archive -Path (Join-Path $package "*") -DestinationPath $zip -Force
if (-not (Test-Path -LiteralPath $zip -PathType Leaf)) {
  throw "ZIP creation failed: $zip"
}

$zipInfo = Get-Item -LiteralPath $zip
Write-Host "Python version: $venvVersion"
Write-Host "EXE: $exe"
Write-Host "ZIP: $zip"
Write-Host "ZIP size: $($zipInfo.Length) bytes"
