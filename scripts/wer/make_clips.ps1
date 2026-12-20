# Genera los 5 clips TTS de scripts/wer/referencias.txt para la metrica WER.
# Usa el TTS de Windows (SAPI / System.Speech). Sabina (es-MX) es la unica
# voz en espanol instalada; la velocidad varia por clip para dar variedad.
# Uso:  powershell -ExecutionPolicy Bypass -File scripts\wer\make_clips.ps1
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$refPath = Join-Path $root 'referencias.txt'
$outDir = Join-Path $root 'clips'
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

$textos = @(
    [IO.File]::ReadAllText($refPath, [Text.Encoding]::UTF8) -split "`r`n|`n" |
        Where-Object { $_.Trim() -ne '' }
)
if ($textos.Count -ne 5) {
    throw "Se esperaban 5 referencias en referencias.txt, se encontraron $($textos.Count)"
}

$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voz = $synth.GetInstalledVoices() |
    Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es*' } |
    Select-Object -First 1
if (-not $voz) {
    throw 'No hay voz TTS en espanol instalada (Configuracion -> Hora e idioma -> Voz)'
}
$synth.SelectVoice($voz.VoiceInfo.Name)
Write-Host "Voz: $($voz.VoiceInfo.Name)"

$rates = @(0, -1, 1, -2, 2)   # velocidad distinta por clip
for ($i = 0; $i -lt $textos.Count; $i++) {
    $path = Join-Path $outDir ("clip{0}.wav" -f ($i + 1))
    $synth.Rate = $rates[$i]
    $synth.SetOutputToWaveFile($path)
    $synth.Speak($textos[$i])
    $synth.SetOutputToNull()
    Write-Host ("clip{0}.wav  rate={1,3}  {2} chars" -f ($i + 1), $rates[$i], $textos[$i].Length)
}
$synth.Dispose()
Write-Host "Listos 5 clips en $outDir"
