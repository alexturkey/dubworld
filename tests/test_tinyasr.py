"""TinyASR motoru ve ihtiyaca göre indirme. Ağsız, GPU'suz, ek paketsiz: sahte sunucu ve sahte çalıştırıcı."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import subprocess
import sys
import threading
import urllib.error
import wave
from pathlib import Path

import pytest

from dublaj_hatti import cli, kayit, yapilandirma
from dublaj_hatti.bolum_00_omurga.runtime import tinyasr_runtime as rt

KOK = Path(__file__).resolve().parents[1]
MANIFEST = [k for k in json.loads((KOK / "scripts" / "modeller.json").read_text(encoding="utf-8"))["dosyalar"]
            if k["adim"].startswith("tinyasr")]
TABAN = "https://huggingface.co/ornek/tinyasr/resolve/" + "a" * 40 + "/"


def _sha(veri: bytes) -> str:
    return hashlib.sha256(veri).hexdigest()


def _kayit(adim, ad, veri, sikistir=False, **ek):
    k = {"adim": adim, "url": TABAN + ad, "hedef": "runtime_assets/model_cache/tinyasr/" + ad, "sha256": _sha(veri),
         "boyut": len(veri), **ek}
    if sikistir:
        paket = gzip.compress(veri, mtime=0)
        k.update(url=TABAN + ad + ".gz", gz={"sha256": _sha(paket), "boyut": len(paket)})
    return k


class Yanit(io.BytesIO):
    def __init__(self, veri, durum):
        super().__init__(veri)
        self.status = durum


class Sunucu:
    """urllib açıcısının yerine geçer; istekleri kaydeder, Range'e 206 döner."""

    def __init__(self, dosyalar):
        self.dosyalar, self.istekler, self.kapali, self.kesik = dosyalar, [], False, None

    def open(self, istek, timeout=None):
        ad = istek.full_url.rsplit("/", 1)[1]
        aralik = istek.get_header("Range")
        self.istekler.append((ad, aralik))
        if self.kapali:
            raise urllib.error.URLError("ag yok")
        veri = self.dosyalar[ad]
        bas = int(aralik[6:-1]) if aralik else 0
        parca = veri[bas:]
        if self.kesik is not None:
            parca = parca[:self.kesik]
        return Yanit(parca, 206 if aralik else 200)


ICERIK = {"tinyasr.dll": b"DLL" * 100, "LICENSE": b"Apache", "silero_vad.onnx": b"V" * 500, "tinylid.bin": b"L" * 700,
          "tr-az.tzf": b"TR" * 3000, "en-ru-uk.tzf": b"EN" * 3000}


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    """Sahte depo kökü + sahte manifest + sahte sunucu. Gerçek indirici (scripts/modelleri_indir.py) kullanılır."""
    kayitlar = [_kayit("tinyasr", "tinyasr.dll", ICERIK["tinyasr.dll"]), _kayit("tinyasr", "LICENSE", ICERIK["LICENSE"]),
                _kayit("tinyasr", "silero_vad.onnx", ICERIK["silero_vad.onnx"], True),
                _kayit("tinyasr", "tinylid.bin", ICERIK["tinylid.bin"], True),
                _kayit("tinyasr-dil", "tr-az.tzf", ICERIK["tr-az.tzf"], True, diller=["az", "tr"]),
                _kayit("tinyasr-dil", "en-ru-uk.tzf", ICERIK["en-ru-uk.tzf"], True, diller=["en", "ru", "uk"])]
    sunucu = Sunucu({k["url"].rsplit("/", 1)[1]: (gzip.compress(ICERIK[Path(k["hedef"]).name], mtime=0) if "gz" in k
                                                 else ICERIK[Path(k["hedef"]).name]) for k in kayitlar})
    monkeypatch.delenv(rt.DLL_ENV, raising=False)
    monkeypatch.setattr(rt, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(rt, "manifest_kayitlari", lambda: kayitlar)
    monkeypatch.setattr(rt, "_windows_x64", lambda: True)
    monkeypatch.setattr(rt, "ffmpeg_yolu", lambda: "ffmpeg")
    monkeypatch.setattr(rt._indirici(), "_ACICI", sunucu)
    monkeypatch.setattr(rt._indirici().time, "sleep", lambda s: None)
    return sunucu, kayitlar, tmp_path


def _ses(klasor: Path, saniye=1) -> Path:
    yol = klasor / "ses girdisi ğüşı.wav"
    with wave.open(str(yol), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 16000 * saniye)
    return yol


def _sahte_calistirici(monkeypatch, dil="tr", kelimeler=None, olasilik=0.97, konusma=29.5):
    istekler = []

    def calistir(root, istek, timeout):
        istekler.append(istek)
        if istek["task"] == "detect":
            return {"language": dil, "probability": olasilik, "speech_seconds": konusma}
        assert (Path(istek["model_dir"]) / istek["models"][istek["language"]]).is_file()
        return {"language": istek["language"], "processed_audio_seconds": istek["audio_duration_seconds"],
                "words": kelimeler or [{"word": "merhaba", "start": 0.1, "end": 0.4, "detected_language": dil}]}

    monkeypatch.setattr(rt, "_calistir", calistir)
    return istekler


# --- ihtiyaca göre indirme ------------------------------------------------------------------------------------
def test_ilk_is_yalniz_gerekeni_indirir_ikinci_is_hic_indirmez(ortam, monkeypatch, capsys):
    sunucu, _, kok = ortam
    _sahte_calistirici(monkeypatch)
    sonuc = rt.transcribe(str(_ses(kok)), str(kok / "is1"))
    assert sonuc["language"] == "tr" and sonuc["language_source"] == "tinylid"
    assert sorted(a for a, _ in sunucu.istekler) == ["LICENSE", "silero_vad.onnx.gz", "tinyasr.dll", "tinylid.bin.gz",
                                                     "tr-az.tzf.gz"]
    klasor = kok / "runtime_assets" / "model_cache" / "tinyasr"
    assert (klasor / "tr-az.tzf").read_bytes() == ICERIK["tr-az.tzf"]
    assert not list(klasor.glob("*.part"))
    assert "indiriliyor: tr-az.tzf" in capsys.readouterr().out  # ad ve boyut ekranda
    sunucu.istekler.clear()
    sunucu.kapali = True  # ikinci iş internetsiz
    rt.transcribe(str(_ses(kok)), str(kok / "is2"))
    assert sunucu.istekler == []


def test_elle_verilen_dil_tespiti_atlar_ve_dil_algilama_indirmez(ortam, monkeypatch):
    sunucu, _, kok = ortam
    istekler = _sahte_calistirici(monkeypatch)
    sonuc = rt.transcribe(str(_ses(kok)), str(kok / "is"), language="ru-RU")
    assert [i["task"] for i in istekler] == ["transcribe"] and sonuc["language_source"] == "explicit"
    indirilen = {a for a, _ in sunucu.istekler}
    assert "en-ru-uk.tzf.gz" in indirilen and "tinylid.bin.gz" not in indirilen and "tr-az.tzf.gz" not in indirilen


def test_desteklenmeyen_dil_hicbir_sey_indirmeden_acik_hata(ortam):
    sunucu, _, kok = ortam
    with pytest.raises(rt.TinyAsrHatasi, match="desteklemiyor: xx"):
        rt.transcribe(str(_ses(kok)), str(kok / "is"), language="xx")
    assert sunucu.istekler == []


def test_internetsiz_tek_satir_care_ile_acik_hata(ortam, monkeypatch):
    sunucu, _, kok = ortam
    _sahte_calistirici(monkeypatch)
    sunucu.kapali = True
    with pytest.raises(rt.TinyAsrHatasi) as hata:
        rt.transcribe(str(_ses(kok)), str(kok / "is"), language="tr")
    metin = str(hata.value)
    assert "tinyasr.dll" in metin and "dubla tinyasr-indir" in metin and "\n" not in metin


def test_bozuk_dosya_yerine_konmaz(ortam):
    sunucu, _, kok = ortam
    sunucu.dosyalar["tr-az.tzf.gz"] = bytes(len(sunucu.dosyalar["tr-az.tzf.gz"]))
    with pytest.raises(rt.TinyAsrHatasi, match="sha256"):
        rt.onden_indir(["tr"])
    klasor = kok / "runtime_assets" / "model_cache" / "tinyasr"
    assert not (klasor / "tr-az.tzf").exists() and not list(klasor.glob("tr-az*.part"))


def test_acilan_dosya_manifestle_tutmazsa_silinir(ortam):
    _, kayitlar, kok = ortam
    next(k for k in kayitlar if k["hedef"].endswith("tr-az.tzf"))["sha256"] = "0" * 64
    with pytest.raises(rt.TinyAsrHatasi, match="açılan dosya"):
        rt.onden_indir(["tr"])
    assert not (kok / "runtime_assets" / "model_cache" / "tinyasr" / "tr-az.tzf").exists()


def test_yarim_indirme_part_korunur_ve_range_ile_surer(ortam):
    sunucu, _, kok = ortam
    rt.onden_indir([])
    sunucu.istekler.clear()
    sunucu.kesik = 10  # her yanıt 10 baytta kesilir: 3 denemede bitmez
    with pytest.raises(rt.TinyAsrHatasi, match="kaldığı yerden"):
        rt.onden_indir(["tr"])
    parca = kok / "runtime_assets" / "model_cache" / "tinyasr" / "tr-az.tzf.gz.part"
    assert parca.stat().st_size == 30
    sunucu.kesik = None
    sunucu.istekler.clear()
    rt.onden_indir(["tr"])
    assert sunucu.istekler == [("tr-az.tzf.gz", "bytes=30-")]
    assert (parca.parent / "tr-az.tzf").read_bytes() == ICERIK["tr-az.tzf"] and not parca.exists()


def test_bozulan_dosya_sonraki_iste_yeniden_iner(ortam):
    sunucu, _, kok = ortam
    rt.onden_indir(["tr"])
    model = kok / "runtime_assets" / "model_cache" / "tinyasr" / "tr-az.tzf"
    model.write_bytes(b"x" * model.stat().st_size)
    sunucu.istekler.clear()
    rt.onden_indir(["tr"])
    assert [a for a, _ in sunucu.istekler] == ["tr-az.tzf.gz"] and model.read_bytes() == ICERIK["tr-az.tzf"]


def test_eszamanli_is_parcaciklari_tek_indirme_yapar(ortam):
    sunucu, _, _ = ortam
    hatalar = []

    def al():
        try:
            rt.onden_indir(["tr"])
        except Exception as hata:  # noqa: BLE001
            hatalar.append(hata)

    parcaciklar = [threading.Thread(target=al) for _ in range(4)]
    for p in parcaciklar:
        p.start()
    for p in parcaciklar:
        p.join(60)
    assert not hatalar
    adlar = [a for a, _ in sunucu.istekler]
    assert len(adlar) == len(set(adlar)), adlar


_SURECLI = """
import io, json, sys, time, importlib.util
from pathlib import Path
spec = importlib.util.spec_from_file_location("mi", sys.argv[1]); mi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mi)
kayit, kok, gunluk, veri = json.loads(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], b"A" * 4096
class Yavas(io.BytesIO):
    status = 200
    def read(self, n=-1):
        time.sleep(0.5)
        return super().read(1024)
class Acici:
    def open(self, istek, timeout=None):
        with open(gunluk, "a") as g:
            g.write("istek\\n")
        return Yavas(veri)
mi._ACICI = Acici()
print(mi.indir(kayit, kok))
"""


def test_eszamanli_surecler_tek_indirme_yapar(tmp_path):
    kayit_ = _kayit("tinyasr-dil", "buyuk.tzf", b"A" * 4096)
    gunluk = tmp_path / "istekler.txt"
    komut = [sys.executable, "-B", "-c", _SURECLI, str(KOK / "scripts" / "modelleri_indir.py"), json.dumps(kayit_),
             str(tmp_path), str(gunluk)]
    surecler = [subprocess.Popen(komut, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(3)]
    ciktilar = [s.communicate(timeout=120) for s in surecler]
    assert all(s.returncode == 0 for s in surecler), ciktilar
    assert gunluk.read_text().count("istek") == 1
    assert sorted(c[0].strip().splitlines()[-1] for c in ciktilar) == ["indi", "var", "var"]
    assert (tmp_path / kayit_["hedef"]).read_bytes() == b"A" * 4096


def test_yayimlanmamis_sha256_acik_hata_ve_aga_gitmez(ortam):
    sunucu, kayitlar, _ = ortam
    dll = kayitlar[0]
    dll["sha256"], dll["boyut"] = "CI_CIKTISINDAN_DOLDURULACAK", 0
    assert rt.kullanilabilir() is False
    with pytest.raises(rt.TinyAsrHatasi, match="henüz yayımlanmadı"):
        rt.onden_indir([])
    assert sunucu.istekler == []


def test_kendi_derlemeniz_indirmesiz_kullanilir(ortam, monkeypatch):
    sunucu, _, kok = ortam
    dll = kok / "benim.dll"
    dll.write_bytes(b"benim")
    monkeypatch.setenv(rt.DLL_ENV, str(dll))
    assert rt.kullanilabilir() and rt.kutuphane() == dll and sunucu.istekler == []
    assert rt.contract_inputs()["tinyasr_library_sha256"] == _sha(b"benim")


def test_cli_on_indirme(ortam, capsys):
    sunucu, _, _ = ortam
    assert cli.main(["tinyasr-indir", "--dil", "tr,en"]) == 0
    assert {"tr-az.tzf.gz", "en-ru-uk.tzf.gz"} <= {a for a, _ in sunucu.istekler}
    assert "TINYASR_OK" in capsys.readouterr().out
    assert cli.main(["tinyasr-indir", "--dil", "xx"]) == 2
    sunucu.istekler.clear()
    assert cli.main(["tinyasr-indir", "--hepsi"]) == 0 and sunucu.istekler == []


@pytest.mark.parametrize("kelimeler,mesaj", [
    ([], "konuşma bulunamadı"),
    ([{"word": "a", "start": 0.5, "end": 0.6}, {"word": "b", "start": 0.1, "end": 0.2}], "sınır dışında"),
    ([{"word": "a", "start": 0.5, "end": 9.0}], "sınır dışında"),
    ([{"word": " ", "start": 0.1, "end": 0.2}], "boş kelime"),
])
def test_bozuk_sonuc_reddedilir(kelimeler, mesaj):
    with pytest.raises(rt.TinyAsrHatasi, match=mesaj):
        rt._sonucu_denetle({"words": kelimeler, "processed_audio_seconds": 1.0}, 1.0)


# --- manifest, kayıt ve ayarlar -------------------------------------------------------------------------------
def test_manifest_sabit_adres_sha_boyut():
    for k in MANIFEST:
        assert k["hedef"].startswith("runtime_assets/model_cache/tinyasr/"), k["hedef"]
        assert k["lisans"] == "Apache-2.0"
        if k["hedef"].endswith(rt.DLL_ADI):
            assert k["url"].split("github.com/")[0] == "https://"
            assert k["url"].split("github.com/")[1].startswith("alexturkey/dubworld/releases/download/v0.1.0-tinyasr.")
            continue
        assert "/resolve/0b8ad96c026b90e3d47e20fa2b3d7b0c87a68239/" in k["url"]
        for alan in (k, k.get("gz", k)):
            assert len(alan["sha256"]) == 64 and alan["boyut"] > 0, k["hedef"]
    assert sum(k["adim"] == "tinyasr" for k in MANIFEST) == 4


def test_dil_listesi_manifestle_ayni_ve_bir_dil_tek_dosyada():
    diller = [d for k in MANIFEST for d in k.get("diller", ())]
    assert len(diller) == len(set(diller)) == 73
    assert set(diller) == set(kayit.TINYASR_DILLERI)


def test_motor_kayitli_ve_elle_secim():
    assert "tinyasr" in yapilandirma.SEMA["transkripsiyon.motor"]
    assert yapilandirma.ayarlari_yukle()["transkripsiyon.motor"] == "auto"
    assert yapilandirma.stt_secimi_coz(
        {**yapilandirma.ayarlari_yukle(), "transkripsiyon.motor": "tinyasr"}, "cpu", "int8"
    ) == ("tinyasr", "tinyasr-zipformer", "int4", "")


@pytest.mark.parametrize("dil,hata", [("tr", False), ("nb", False), ("auto", False), ("xx", True)])
def test_kaynak_dil_uyumlulugu(dil, hata):
    ayar = {**yapilandirma.ayarlari_yukle(), "transkripsiyon.motor": "tinyasr", "transkripsiyon.kaynak_dil": dil}
    assert any("tinyasr" in str(b) and b.seviye == "hata" for b in yapilandirma.uyumluluk_denetle(ayar)) is hata


# --- çalıştırıcının saf kuralları -----------------------------------------------------------------------------
@pytest.mark.parametrize("elle,platform,beklenen,kaynak", [
    ("", "en-US", "en", "platform_metadata"),  # desteklenen platform dili: sesten tanıma yok
    ("", "xx", "tr", "tinylid"),
    ("", "", "tr", "tinylid"),
    ("ru", "en", "ru", "explicit"),  # elle verilen dil her şeyden önce
])
def test_dil_sirasi_elle_platform_ses(ortam, monkeypatch, elle, platform, beklenen, kaynak):
    sunucu, _, kok = ortam
    istekler = _sahte_calistirici(monkeypatch)
    sonuc = rt.transcribe(str(_ses(kok)), str(kok / "is"), language=elle, platform_language=platform)
    assert (sonuc["language"], sonuc["language_source"]) == (beklenen, kaynak)
    assert ("detect" in [i["task"] for i in istekler]) is (kaynak == "tinylid")
    assert any(a == "tinylid.bin.gz" for a, _ in sunucu.istekler) is (kaynak == "tinylid")


@pytest.mark.parametrize("konusma,olasilik,guvenilir", [
    (10.0, 0.5, False), (10.0, 0.9, True), (20.0, 0.5, True), (15.0, 0.1, True), (1.0, 0.8, True)])
def test_kisa_konusma_ve_dusuk_olasilik_uyarir(ortam, monkeypatch, caplog, konusma, olasilik, guvenilir):
    _, _, kok = ortam
    _sahte_calistirici(monkeypatch, konusma=konusma, olasilik=olasilik)
    monkeypatch.setattr(rt.logger, "propagate", True)
    sonuc = rt.transcribe(str(_ses(kok)), str(kok / "is"))
    assert sonuc["language_confident"] is guvenilir
    assert ("güvenilmez" in caplog.text) is not guvenilir


class _SahteKutuphane:
    """tinylid C API'sinin yerine: 'konuşma' = sıfır olmayan örnekler."""

    def __init__(self):
        self.dinlenen = None

    def tinylid_load(self, *a):
        return 1

    def tinylid_set_vad(self, *a):
        return 0

    def tinylid_set_threads(self, *a):
        pass

    def tinylid_free(self, *a):
        pass

    def tinylid_speech(self, handle, pcm, n, out):
        konusma = b"".join(pcm[i:i + 4] for i in range(0, len(pcm), 4) if pcm[i:i + 4] != bytes(4))
        out[:len(konusma)] = konusma
        return len(konusma) // 4

    def tinylid_detect(self, handle, pcm, n, aday, kod, uzunluk, olasilik):
        self.dinlenen = (pcm, n)
        kod.value = b"ku-Sorani"
        olasilik._obj.value = 0.9
        return 1


def test_dil_tanima_sessizligi_atar_ve_ilk_konusmayi_dinler(tmp_path, monkeypatch):
    worker = rt._worker()
    monkeypatch.setattr(worker, "SAMPLE_RATE", 100)  # 1 sn = 100 örnek
    monkeypatch.setattr(worker, "BYTES_PER_SECOND", 400)
    ses, sessiz = b"\x01" * 4, bytes(4)
    parcalar = {0.0: sessiz * 6000, 60.0: ses * 2000 + sessiz * 4000, 120.0: ses * 6000}

    class Surec:
        def __init__(self, veri):
            self.stdout = io.BytesIO(veri)

        def wait(self):
            return 0

    okunan = []
    monkeypatch.setattr(worker, "open_audio",
                        lambda istek, bas=0.0, sure=None: okunan.append(bas) or Surec(parcalar[bas]))
    for ad in ("tinylid.bin", "silero_vad.onnx"):
        (tmp_path / ad).write_bytes(b"x")
    kutuphane = _SahteKutuphane()
    sonuc = worker.detect({"model_dir": str(tmp_path), "threads": 4, "models": {"ku": "ku.tzf"},
                           "audio_duration_seconds": 180.0}, kutuphane)
    assert sonuc == {"language": "ku", "probability": 0.9, "speech_seconds": 29.5}
    assert kutuphane.dinlenen == (ses * 2950, 2950) and okunan == [0.0, 60.0, 120.0]


def test_kelime_parcalari_bosluklu_dilde_birlesir_bosluksuzda_ayri_kalir():
    ogeler = [{"text": "mer", "start": 0.1, "end": 0.2}, {"text": "haba", "start": 0.2, "end": 0.4, "join": True}]
    assert rt._worker().normalize_words(ogeler, "tr") == [
        {"word": "merhaba", "start": 0.1, "end": 0.4, "detected_language": "tr"}]
    assert len(rt._worker().normalize_words(ogeler, "zh")) == 2


def test_dubber_dali_kelimeleri_cumle_segmentine_cevirir(ortam, monkeypatch, tmp_path):
    pytest.importorskip("torch")
    from dublaj_hatti.bolum_00_omurga.core import dubber

    kelimeler = [{"word": "Merhaba", "start": 0.1, "end": 0.4, "detected_language": "tr"},
                 {"word": "dünya.", "start": 0.4, "end": 0.8, "detected_language": "tr"}]
    cagri = {}

    def sahte(wav, run_dir, language="", platform_language="", otomatik=False):
        cagri.update(language=language, platform_language=platform_language)
        return {"language": "tr", "language_source": "explicit", "words": kelimeler}

    monkeypatch.setattr(dubber.tinyasr_runtime, "transcribe", sahte)
    cfg = dubber.DubConfig(transcription_engine="tinyasr", model_name=rt.MODEL_ID, compute_type="int4",
                           whisper_language="tr")
    segmentler, dil, hizali = dubber.transcribe_and_align("x.wav", cfg, str(tmp_path), platform_lang="en")
    assert cagri == {"language": "tr", "platform_language": "en"}  # elle dil platform etiketinden önce gelir
    assert dil == "tr" and [s.text for s in segmentler] == ["Merhaba dünya."]
    assert hizali["segments"][0]["words"] and hizali["raw_result_path"] == rt.RESULT_NAME
    ham, _, hizali = dubber.transcribe_and_align("x.wav", cfg, str(tmp_path), prepare_final_segments=False)
    assert dubber._alignment_words_for_final_segments(hizali) == kelimeler
    tam, _, hizali = dubber.transcribe_and_align("x.wav", cfg, str(tmp_path), full_text_mode=True)
    assert tam[0].text == "Merhaba dünya." and hizali["segments"] == []
    assert dubber._transcription_engine_contract_inputs("tinyasr")["tinyasr_contract_version"] == "tinyasr_v1"


# --- varsayılan (motor=auto) -----------------------------------------------------------------------------------
def test_auto_sirasi():
    karar = yapilandirma.stt_auto_karar
    assert karar(True, True, True) == ("crisperwhisper_turbo_ct2", "turbo")
    assert karar(True, False, True) == karar(False, False, True) == ("tinyasr", "tinyasr")
    assert karar(True, False, False) == ("faster_whisper_ctc", "turbo_yok")
    assert karar(False, False, False) == ("faster_whisper_ctc", "gpu_yok")


@pytest.mark.parametrize("kurulu,dil,beklenen", [
    (True, "auto", "tinyasr"), (True, "tr", "tinyasr"), (True, "ja", "tinyasr"),
    (True, "sw", "faster_whisper_ctc"), (False, "tr", "faster_whisper_ctc")])
def test_auto_cozumu(monkeypatch, kurulu, dil, beklenen):
    monkeypatch.setattr(rt, "kullanilabilir", lambda: kurulu)
    ayar = {**yapilandirma.ayarlari_yukle(), "transkripsiyon.kaynak_dil": dil}
    assert yapilandirma.stt_secimi_coz(ayar, "cpu", "int8")[0] == beklenen
    elle = {**ayar, "transkripsiyon.motor": "faster-whisper"}
    assert yapilandirma.stt_secimi_coz(elle, "cpu", "int8")[0] == "faster-whisper"  # elle seçim değişmez


@pytest.mark.parametrize("platform,konusma,olasilik,neden", [
    ("sw", 29.5, 0.9, "dil_desteklenmiyor"), ("", 8.0, 0.4, "dil_guvenilmez")])
def test_auto_yedek_nedenleri_model_indirmeden_yukselir(ortam, monkeypatch, platform, konusma, olasilik, neden):
    sunucu, _, kok = ortam
    _sahte_calistirici(monkeypatch, konusma=konusma, olasilik=olasilik)
    with pytest.raises(rt.TinyAsrYedek) as hata:
        rt.transcribe(str(_ses(kok)), str(kok / "is"), platform_language=platform, otomatik=True)
    assert hata.value.neden == neden and not any(a.endswith(".tzf.gz") for a, _ in sunucu.istekler)
    assert rt.transcribe(str(_ses(kok)), str(kok / "is2"), platform_language=platform)["words"]  # elle: sürer


def test_dilsiz_platform_etiketi_sesten_taninir(ortam, monkeypatch):
    _, _, kok = ortam
    _sahte_calistirici(monkeypatch)
    sonuc = rt.transcribe(str(_ses(kok)), str(kok / "is"), platform_language="und", otomatik=True)
    assert sonuc["language_source"] == "tinylid"


@pytest.mark.parametrize("otomatik,neden,ctc,gecer", [
    (True, "indirme", True, True), (True, "indirme", False, False), (True, "dil_guvenilmez", False, True),
    (True, "dil_desteklenmiyor", True, True), (False, "indirme", True, False)])
def test_dubber_yedek_yola_yalniz_auto_iken_gecer(monkeypatch, tmp_path, otomatik, neden, ctc, gecer):
    pytest.importorskip("torch")
    from dublaj_hatti.bolum_00_omurga.core import dubber

    def sahte(*a, **k):
        assert k["otomatik"] is otomatik
        raise rt.TinyAsrYedek("olmadı", neden)

    cagri = {}

    def yedek(wav, cfg, run_dir, **k):
        cagri.update(wav=wav, motor=cfg.transcription_engine, model=cfg.model_name, pay=k["asr_time_offset"])
        return [], "tr", {}

    monkeypatch.setattr(dubber.tinyasr_runtime, "transcribe", sahte)
    monkeypatch.setattr(dubber, "_faster_whisper_ctc_kurulu", lambda: ctc)
    monkeypatch.setattr(dubber, "_prepare_audio_for_asr_transcription", lambda wav, cfg, d: ("payli.wav", 1.0))
    monkeypatch.setattr(dubber, "transcribe_and_align", yedek)
    cfg = dubber.DubConfig(transcription_engine="tinyasr", transcription_auto=otomatik,
                           transcription_auto_model="small")

    def cagir():
        return dubber._transcribe_tinyasr("x.wav", cfg, str(tmp_path), None, False, True, "", 0.0)

    if not gecer:
        with pytest.raises(rt.TinyAsrYedek):
            cagir()
        assert not cagri
        return
    cagir()
    assert cagri == {"wav": "payli.wav", "motor": "faster_whisper_ctc", "model": "small", "pay": 1.0}
    assert cfg.transcription_fallback_applied and cfg.transcription_fallback_reason == f"tinyasr_{neden}"
    assert (tmp_path / "transcription_tinyasr_fallback.json").is_file()


def test_devam_eden_is_kayitli_motorla_surer():
    pytest.importorskip("torch")
    from dublaj_hatti.bolum_00_omurga.core import dubber

    eski = {"asr_sesi_hazirlama": {"inputs": {"transcription_engine": "faster_whisper_ctc"}},
            "transkripsiyon": {"inputs": {"engine": "faster_whisper_ctc", "model_name": "large-v3-turbo",
                                          "compute_type": "float32", "decoder_profile": ""}}}
    cfg = dubber.DubConfig(transcription_engine="tinyasr", model_name=rt.MODEL_ID, compute_type="int4",
                           transcription_auto=True)
    dubber._kayitli_motoru_surdur(cfg, eski)
    assert (cfg.transcription_engine, cfg.model_name, cfg.compute_type) == (
        "faster_whisper_ctc", "large-v3-turbo", "float32")
    yarim = dubber.DubConfig(transcription_engine="tinyasr", transcription_auto=True)
    dubber._kayitli_motoru_surdur(yarim, {"asr_sesi_hazirlama": eski["asr_sesi_hazirlama"]})
    assert yarim.transcription_engine == "faster_whisper_ctc"
    for cfg in (dubber.DubConfig(transcription_engine="tinyasr"),  # elle seçilen değişmez
                dubber.DubConfig(transcription_engine="tinyasr", transcription_auto=True)):
        dubber._kayitli_motoru_surdur(cfg, eski if not cfg.transcription_auto else {})
        assert cfg.transcription_engine == "tinyasr"


@pytest.mark.parametrize("dll_sha,beklenen", [("", "faster_whisper_ctc"), ("CI_CIKTISINDAN_DOLDURULACAK",
                         "faster_whisper_ctc"), ("0" * 64, "tinyasr")])
def test_dll_sha256_bosken_auto_eski_motorda_kalir(monkeypatch, dll_sha, beklenen):
    kayitlar = [dict(k) for k in MANIFEST]
    dll = next(k for k in kayitlar if k["hedef"].endswith(rt.DLL_ADI))
    dll["sha256"], dll["boyut"] = dll_sha, (1000 if len(dll_sha) == 64 else 0)
    monkeypatch.delenv(rt.DLL_ENV, raising=False)
    monkeypatch.setattr(rt, "manifest_kayitlari", lambda: kayitlar)
    monkeypatch.setattr(rt, "_windows_x64", lambda: True)
    assert yapilandirma.stt_secimi_coz(yapilandirma.ayarlari_yukle(), "cpu", "int8")[0] == beklenen
