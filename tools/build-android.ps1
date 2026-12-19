$ErrorActionPreference = 'Stop'
$base = Join-Path $env:LOCALAPPDATA 'ScopeSense'
$env:JAVA_HOME = Join-Path $base 'jdk'
$env:ANDROID_HOME = Join-Path $base 'android'
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
$env:GRADLE_USER_HOME = Join-Path $base 'gradle'
$env:Path = "$env:JAVA_HOME\bin;$env:ANDROID_HOME\platform-tools;$env:Path"
Push-Location (Join-Path $PSScriptRoot '..\mobile')
try {
    flutter pub get
    if ($LASTEXITCODE) {throw 'Package resolution failed'}
    flutter analyze
    if ($LASTEXITCODE) {throw 'Analysis failed'}
    flutter test
    if ($LASTEXITCODE) {throw 'Tests failed'}
    flutter build apk --release
    if ($LASTEXITCODE) {throw 'Build failed'}
    & "$env:ANDROID_HOME\build-tools\36.0.0\apksigner.bat" verify 'build\app\outputs\flutter-apk\app-release.apk'
    if ($LASTEXITCODE) {throw 'Signature verification failed'}
    Copy-Item -LiteralPath 'build\app\outputs\flutter-apk\app-release.apk' -Destination '..\ScopeSense.apk'
} finally {
    Pop-Location
}
