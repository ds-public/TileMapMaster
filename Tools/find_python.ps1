# PATH の python を実行できないときの案内。環境は変更しない。
# Windows PowerShell 5.1 が日本語を読めるよう、このファイルは BOM 付き UTF-8 で保存する。
# 検出処理のコピー元: SpriteMaster spritemaster.cmd (f105b4b762642f1ff7da77ef20ec388ed25eb849)
$ErrorActionPreference = 'SilentlyContinue'
$paths = @(Get-ChildItem -Path @(
	"$env:LOCALAPPDATA\Python\pythoncore-*\python.exe"
	"$env:LOCALAPPDATA\Programs\Python\Python*\python.exe"
	"$env:ProgramFiles\Python*\python.exe"
) | Select-Object -ExpandProperty FullName)
if (Get-Command py.exe) { $paths += @(py list --format=exe 2>$null) }
foreach ($root in 'HKCU:\Software\Python\PythonCore', 'HKLM:\Software\Python\PythonCore', 'HKLM:\Software\WOW6432Node\Python\PythonCore') {
	foreach ($key in Get-ChildItem $root) {
		$install = Get-Item ($key.PSPath + '\InstallPath')
		if ($install) { $paths += Join-Path $install.GetValue('') 'python.exe' }
	}
}
$latest = $paths | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Get-Item |
	Sort-Object { $_.VersionInfo.ProductVersionRaw } -Descending | Select-Object -First 1

$lines = @('エラー: PATH から python を実行できません。')
if ($latest) {
	$folder = $latest.DirectoryName
	$lines += "検出した Python: $($latest.FullName)"
	$lines += '次の手順で PATH に追加し、ターミナルを開き直してください。'
	$lines += '  1. スタートメニューで「環境変数を編集」を開く'
	$lines += '  2. ユーザー環境変数の Path を選び、「編集」「新規」の順に押す'
	$lines += "  3. $folder を追加して OK を押す"
} else {
	$lines += 'インストール済みの Python も見つかりませんでした。Python 3.15 以上をインストールしてください。'
}
foreach ($line in $lines) { [Console]::Error.WriteLine($line) }
