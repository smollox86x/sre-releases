"""Voce locale S.R.E.: Kokoro in Casa Luce via WSL, nessun cloud."""
import subprocess
def parla_kokoro(testo: str) -> bool:
    testo = testo.replace('"','')[:500]
    cmd = f'cd ~/casa-luce && strumenti/kokoro/venv/bin/python -c "from kokoro import KPipeline;import soundfile as sf;p=KPipeline(lang_code=\'i\');[sf.write(\'strumenti/kokoro/risposta.wav\',a,24000) for _,_,a in p(\'{testo}\',voice=\'if_sara\')]" && cp strumenti/kokoro/risposta.wav /mnt/c/Users/dunca/Downloads/sre-risposta.wav'
    try:
        subprocess.run(['wsl','-d','Ubuntu-24.04','--','bash','-lc',cmd],timeout=120,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        subprocess.Popen(['powershell','-WindowStyle','Hidden','-NoProfile','-Command','(New-Object Media.SoundPlayer "$env:USERPROFILE\\Downloads\\sre-risposta.wav").PlaySync()'],creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        return True
    except Exception:
        return False
