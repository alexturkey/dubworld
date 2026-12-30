"""TinyASR adaptörü: ihtiyaç kadar indirme (scripts/modeller.json), ayrı süreçte çalıştırma, sonuç denetimi.

Tek liste `scripts/modeller.json`: adım `tinyasr` (kütüphane, lisans, konuşma ve dil algılama) ve adım
`tinyasr-dil` (dil modelleri; `diller` alanı hangi dillerin o dosyayı kullandığını söyler). Kurulum adımı, iş anı ve
`dubla tinyasr-indir` aynı indiriciyi kullanır (scripts/modelleri_indir.py: sabit adres, sha256, boyut, .part,
süreçler arası kilit). İndirilen dosya her kullanımda yeniden doğrulanır; doğruysa ağa gidilmez.

`DUBLAJ_TINYASR_DLL`: kendi derlediğiniz kütüphanenin yolu (indirme ve sha256 denetimi yapılmaz; docs/motorlar/tinyasr.md).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import math
import os
import platform
import re
import subprocess
import sys
import wave
from functools import lru_cache
from pathlib import Path
from typing import Any

from dublaj_hatti.bolum_00_omurga.runtime.arac_yolu import ffmpeg_yolu, ffprobe_yolu
from dublaj_hatti.bolum_00_omurga.runtime.asset_paths import PROJECT_ROOT

logger = logging.getLogger("dublaj_hatti")

ENGINE_ID = "tinyasr"
MODEL_ID = "tinyasr-zipformer"
COMPUTE_TYPE = "int4"
CONTRACT_VERSION = "tinyasr_v1"
THREADS = 4
BEAM = 4
# Sesten tanınan dil: konuşma bu süreden kısa VE olasılık bu değerden düşükse güvenilmez sayılır.
GUVENLI_KONUSMA_SANIYE = 15.0
GUVENLI_OLASILIK = 0.80
DILSIZ_ETIKETLER = frozenset({"und", "zxx", "mul", "mis"})  # platform etiketi var ama dil söylemiyor
DLL_ENV = "DUBLAJ_TINYASR_DLL"
DLL_ADI = "tinyasr.dll"
REQUEST_NAME = "tinyasr_request.json"
RESULT_NAME = "tinyasr_raw.json"
WORKER = Path(__file__).resolve().parents[2] / "bolum_20_transkripsiyon" / "tinyasr_motoru" / "worker.py"
INDIRICI = PROJECT_ROOT / "scripts" / "modelleri_indir.py"


class TinyAsrHatasi(RuntimeError):
    pass


class TinyAsrYedek(TinyAsrHatasi):
    """TinyASR bu işi yapamıyor; transkripsiyon.motor=auto ise faster-whisper yoluna geçilebilir.
    `neden`: indirme | dil_desteklenmiyor | dil_guvenilmez. Elle seçilen motorda düz bir hatadır."""

    def __init__(self, mesaj: str, neden: str) -> None:
        super().__init__(mesaj)
        self.neden = neden


def manifest_kayitlari() -> list[dict[str, Any]]:
    manifest = json.loads((PROJECT_ROOT / "scripts" / "modeller.json").read_text(encoding="utf-8"))
    return [k for k in manifest["dosyalar"] if k["adim"] in ("tinyasr", "tinyasr-dil")]


def _kayit(ad: str) -> dict[str, Any]:
    return next(k for k in manifest_kayitlari() if Path(k["hedef"]).name == ad)


def dil_haritasi() -> dict[str, str]:
    """{dil kodu: model dosyası adı}."""
    return {dil: Path(k["hedef"]).name for k in manifest_kayitlari() for dil in k.get("diller", ())}


def temel_dil(kod: str) -> str:
    return _worker().base_language(kod)


@lru_cache(maxsize=1)
def _worker():
    return _yukle("tinyasr_worker", WORKER)


@lru_cache(maxsize=1)
def _indirici():
    return _yukle("tinyasr_modelleri_indir", INDIRICI)


def _yukle(ad: str, yol: Path):
    spec = importlib.util.spec_from_file_location(ad, yol)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def _windows_x64() -> bool:
    return sys.platform == "win32" and platform.machine().lower() in ("amd64", "x86_64")


def model_klasoru() -> Path:
    return (PROJECT_ROOT / _kayit(DLL_ADI)["hedef"]).parent


def kullanilabilir() -> bool:
    """Motor bu bilgisayarda çalıştırılabilir mi (dosyalar ilk işte inebilir; ağa gitmez)."""
    ortam = os.environ.get(DLL_ENV, "").strip()
    if ortam:
        return Path(ortam).is_file()
    if not _windows_x64():
        return False
    return len(_kayit(DLL_ADI)["sha256"]) == 64 and _kayit(DLL_ADI)["boyut"] > 0


def _al(kayit: dict[str, Any], dil: str = "") -> Path:
    """Manifest kaydını ister: doğru dosya varsa ağa gitmez, yoksa adını ve boyutunu yazıp indirir."""
    hedef = PROJECT_ROOT / kayit["hedef"]
    boyut = (kayit.get("gz") or kayit)["boyut"] / 1e6
    if not hedef.is_file():
        logger.info("TinyASR dosyası indirilecek: %s (%.1f MB)", hedef.name, boyut)
    try:
        _indirici().indir(kayit, PROJECT_ROOT)
    except (SystemExit, OSError) as hata:
        komut = f"dubla tinyasr-indir --dil {dil}" if dil else "dubla tinyasr-indir"
        neden = " ".join(str(hata).split())
        raise TinyAsrYedek(
            f"TinyASR dosyası alınamadı: {hedef.name} ({boyut:.1f} MB): {neden} | Çare: internet varken `{komut}` "
            "çalıştırın ya da transkripsiyon.motor=faster_whisper_ctc seçin", "indirme"
        ) from None
    return hedef


def kutuphane() -> Path:
    ortam = os.environ.get(DLL_ENV, "").strip()
    if ortam:
        yol = Path(ortam).expanduser().resolve()
        if not yol.is_file():
            raise TinyAsrHatasi(f"{DLL_ENV} dosyası yok: {yol.name}")
        return yol
    if not _windows_x64():
        raise TinyAsrHatasi("TinyASR yalnız 64 bit Windows'ta hazır kütüphaneyle gelir; transkripsiyon.motor="
                            f"faster_whisper_ctc seçin ya da kendi derlemenizi {DLL_ENV} ile verin")
    hedef = _al(_kayit(DLL_ADI))
    _al(_kayit("LICENSE"))
    return hedef


def onden_indir(diller: list[str] | None = None, hepsi: bool = False) -> list[Path]:
    """`dubla tinyasr-indir`: temel dosyalar + istenen dillerin (ya da bütün) modelleri."""
    harita = dil_haritasi()
    istenen = sorted(harita) if hepsi else [temel_dil(d) for d in diller or []]
    bilinmeyen = sorted(set(istenen) - set(harita))
    if bilinmeyen:
        raise TinyAsrHatasi(f"TinyASR bu dilleri desteklemiyor: {', '.join(bilinmeyen)}; desteklenen: "
                            f"{', '.join(sorted(harita))}")
    yollar = [kutuphane(), _al(_kayit("silero_vad.onnx")), _al(_kayit("tinylid.bin"))]
    for ad in dict.fromkeys(harita[d] for d in istenen):
        dil = next(d for d in istenen if harita[d] == ad)
        yollar.append(_al(_kayit(ad), dil))
    return yollar


def contract_inputs() -> dict[str, Any]:
    """İş (checkpoint) kimliği: dosya gerektirmez, manifestteki sha256'lar; kendi derlemenizde o dosyanın sha256'sı."""
    kayitlar = manifest_kayitlari()
    ortam = os.environ.get(DLL_ENV, "").strip()
    ozet = json.dumps([[k["hedef"], k["sha256"]] for k in kayitlar if k["hedef"].rsplit("/", 1)[-1] != DLL_ADI])
    return {
        "tinyasr_contract_version": CONTRACT_VERSION,
        "tinyasr_models_sha256": hashlib.sha256(ozet.encode()).hexdigest(),
        "tinyasr_library_sha256": _indirici().sha256_dosya(Path(ortam)) if ortam and Path(ortam).is_file() else _kayit(DLL_ADI)["sha256"],
        "tinyasr_threads": THREADS,
        "tinyasr_beam": BEAM,
    }


def _audio_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as stream:
            return stream.getnframes() / stream.getframerate()
    except (wave.Error, EOFError):
        completed = subprocess.run(
            [ffprobe_yolu(), "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, check=True, stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return float(completed.stdout.strip())


def _calistir(root: Path, request: dict[str, Any], timeout: float) -> dict[str, Any]:
    request_path, result_path = root / REQUEST_NAME, root / RESULT_NAME
    result_path.unlink(missing_ok=True)
    request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    # Masaüstü arayüzü pythonw.exe ile açılabilir; alt süreç konsol yorumlayıcısını kullanır (pencere açılmaz).
    python = Path(sys.executable)
    if python.name.lower() == "pythonw.exe" and python.with_name("python.exe").is_file():
        python = python.with_name("python.exe")
    try:
        completed = subprocess.run(
            [str(python), "-B", str(WORKER), "--request", str(request_path), "--output", str(result_path)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise TinyAsrHatasi("TinyASR transkripsiyon timeout") from exc
    if not result_path.is_file():
        raise TinyAsrHatasi(f"TinyASR alt süreci sonuç yazmadı (kod {completed.returncode}): {completed.stderr[-2000:]}")
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise TinyAsrHatasi("TinyASR sonucu okunamadı") from exc
    if not result.get("ok") or completed.returncode != 0:
        raise TinyAsrHatasi(str(result.get("error") or f"TinyASR alt süreci başarısız (kod {completed.returncode})"))
    if result.get("audio_sha256") != _indirici().sha256_dosya(Path(request["audio_path"])):
        raise TinyAsrHatasi("TinyASR sonucundaki ses kimliği eşleşmiyor")
    return result


def _sonucu_denetle(result: dict[str, Any], duration: float) -> None:
    if abs(float(result.get("processed_audio_seconds") or 0.0) - duration) > 0.25:
        raise TinyAsrHatasi("TinyASR sesin tamamını işlemedi")
    words = result.get("words")
    if not isinstance(words, list) or not words:
        raise TinyAsrHatasi("TinyASR seste konuşma bulunamadı")
    previous_start = 0.0
    for index, word in enumerate(words):
        start, end = word.get("start"), word.get("end")
        if not str(word.get("word") or "").strip():
            raise TinyAsrHatasi(f"TinyASR boş kelime üretti: {index}")
        if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (start, end)):
            raise TinyAsrHatasi(f"TinyASR geçersiz kelime zamanı: {index}")
        if start < previous_start or end < start or end > duration + 0.25:
            raise TinyAsrHatasi(f"TinyASR kelime zamanı sınır dışında: {index}")
        previous_start = start


def dil_guvenilir(tespit: dict[str, Any]) -> bool:
    return not (tespit["speech_seconds"] < GUVENLI_KONUSMA_SANIYE and tespit["probability"] < GUVENLI_OLASILIK)


def transcribe(audio_path: str, run_dir: str, language: str = "", platform_language: str = "",
               otomatik: bool = False) -> dict[str, Any]:
    """Sesi yazıya döker. Dil sırası: 1) elle verilen `language` (transkripsiyon.kaynak_dil); 2) desteklenen platform
    dili; 3) sesten tanıma. Gereken dil modeli dil belli olduktan sonra indirilir.

    Sonuçtaki `language_confident` yalnız 3. yolda False olabilir (kısa konuşma ve düşük olasılık).

    `otomatik` (transkripsiyon.motor=auto): güvenilmez dil tahmininde ve desteklenmeyen platform dilinde metin
    üretmek yerine TinyAsrYedek yükselir."""
    audio = Path(audio_path).resolve()
    if not audio.is_file():
        raise TinyAsrHatasi(f"TinyASR ses girdisi bulunamadı: {audio.name}")
    root = Path(run_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    harita = dil_haritasi()
    explicit, platform_lang = temel_dil(language), temel_dil(platform_language)
    if explicit not in ("", "auto") and explicit not in harita:
        raise TinyAsrYedek(f"TinyASR kaynak dili desteklemiyor: {explicit}; transkripsiyon.motor=faster_whisper_ctc "
                           "seçin", "dil_desteklenmiyor")
    if (otomatik and explicit in ("", "auto") and platform_lang not in harita
            and re.fullmatch(r"[a-z]{2,3}", platform_lang) and platform_lang not in DILSIZ_ETIKETLER):
        raise TinyAsrYedek(f"TinyASR platform dilini desteklemiyor: {platform_lang}", "dil_desteklenmiyor")
    duration = _audio_duration(audio)
    library = kutuphane()
    _al(_kayit("silero_vad.onnx"))
    request = {
        "audio_path": str(audio), "audio_duration_seconds": duration, "library": str(library),
        "model_dir": str(model_klasoru()), "ffmpeg": ffmpeg_yolu(), "models": harita,
        "threads": THREADS, "beam": BEAM,
    }
    timeout = 600.0 + duration
    tespit: dict[str, Any] | None = None
    confident = True
    if explicit not in ("", "auto"):
        language, source = explicit, "explicit"
    elif platform_lang in harita:
        language, source = platform_lang, "platform_metadata"
    else:
        _al(_kayit("tinylid.bin"))
        tespit = _calistir(root, {**request, "task": "detect"}, timeout)
        language, source = tespit["language"], "tinylid"
        confident = dil_guvenilir(tespit)
        if otomatik and not confident:
            raise TinyAsrYedek(f"TinyASR dil tahmini güvenilmez ({language}; konuşma {tespit['speech_seconds']:.1f} "
                               f"sn, olasılık {tespit['probability']:.2f})", "dil_guvenilmez")
        logger.info("TinyASR dil: %s (sesten; olasılık %.2f, konuşma %.1f sn)", language, tespit["probability"],
                    tespit["speech_seconds"])
        if not confident:
            logger.warning("TinyASR: dil tahmini güvenilmez (%s; konuşma %.1f sn, olasılık %.2f). Metin yanlışsa "
                           "transkripsiyon.kaynak_dil ile dili verin", language, tespit["speech_seconds"],
                           tespit["probability"])
    _al(_kayit(harita[language]), language)
    result = _calistir(root, {**request, "task": "transcribe", "language": language}, timeout)
    _sonucu_denetle(result, duration)
    return {**result, "language_source": source, "language_confident": confident,
            "language_detection": tespit and {k: tespit[k] for k in ("language", "probability", "speech_seconds")}}
