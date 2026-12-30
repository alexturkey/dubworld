"""Model ve araç indirici: yalnız `scripts/modeller.json` içindeki sabit adres + sha256 ile.

    python scripts/modelleri_indir.py --adim supertonic,ceviri,stt,hizalama,konusmaci,ffmpeg [--kok <repo>]
    python scripts/modelleri_indir.py --liste

Kurallar: yalnız https; dosya önce `.part` olarak iner, sha256 ve boyut tutarsa yerine konur; doğru dosya
varsa atlanır; yarım `.part` Range ile kaldığı yerden sürer (yeniden çalıştırılabilir). Hiçbir ağırlık repoda değildir; hepsi asıl kaynağından iner.
`gz` alanı olan kayıtta adres sıkıştırılmış dosyadır: o da sha256 + boyutla doğrulanır, açılan dosya yeniden doğrulanır.
Aynı dosyayı iki süreç aynı anda isterse biri indirir, öteki bekler (dosya başına süreçler arası kilit).
Yalnız standart kütüphane kullanır.
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]
MANIFEST = Path(__file__).with_name("modeller.json")
VARSAYILAN_ADIMLAR = ("supertonic", "ceviri", "stt", "hizalama", "konusmaci", "ffmpeg")
IZINLI_ALAN_ADLARI = ("huggingface.co", "download.pytorch.org", "raw.githubusercontent.com", "github.com",
                      "www.modelscope.cn", "objects.githubusercontent.com", "dl.fbaipublicfiles.com")


class BoyutAsildi(Exception):
    """İnen bayt sayısı manifestteki boyutu geçti (yeniden denenmez)."""


def sha256_dosya(yol: Path) -> str:
    ozet = hashlib.sha256()
    with open(yol, "rb") as dosya:
        for parca in iter(lambda: dosya.read(1 << 20), b""):
            ozet.update(parca)
    return ozet.hexdigest()


def _coz(yol: Path) -> Path:
    """resolve(); Windows'ta klasör o anda başka iş parçacığınca oluşturuluyorsa sonuç `\\\\?\\` önekli gelebilir."""
    cozulen = str(yol.resolve())
    if cozulen.startswith("\\\\?\\") and cozulen[5:6] == ":":
        cozulen = cozulen[4:]
    return Path(cozulen)


def _guvenli_hedef(kok: Path, goreli: str) -> Path:
    hedef = _coz(kok / goreli)
    taban = _coz(kok / "runtime_assets")
    # Path.relative_to: önek karşılaştırması "runtime_assets_kotu/..." gibi kardeş klasörü kaçırmaz.
    try:
        hedef.relative_to(taban)
    except ValueError:
        raise SystemExit(f"manifest hedefi runtime_assets dışında: {goreli}") from None
    if hedef == taban:
        raise SystemExit(f"manifest hedefi bir dosya olmalı: {goreli}")
    return hedef


def https_dogrula(url: str) -> str:
    """Yalnız https şeması ve izinli alan adı; kullanıcı:parola@ ve başka şema (file:, ftp:, data:) reddedilir."""
    parca = urllib.parse.urlsplit(url)
    if parca.scheme != "https" or parca.username or parca.password or parca.hostname not in IZINLI_ALAN_ADLARI:
        raise SystemExit(f"izinli olmayan adres: {url}")
    return url


# Yönlendirme hedefleri: izinli alan adları + bu alan adlarının resmî CDN alt alanları (2026-10 ölçümü:
# huggingface.co -> us.aws.cdn.hf.co / cas-bridge.xethub.hf.co, github.com -> release-assets.githubusercontent.com;
# 2026-11 kullanıcı bildirimi, dubworld #10: www.modelscope.cn -> cdn-lfs-cn-1.modelscope.cn). Her dosya yine sha256 ve boyutla doğrulanır.
IZINLI_YONLENDIRME_SONEKLERI = (".huggingface.co", ".hf.co", ".githubusercontent.com", ".modelscope.cn")


def yonlendirme_dogrula(url: str) -> str:
    """Yönlendirme hedefi: yalnız https, kullanıcı:parola@ yok, izinli alan adı ya da izinli CDN soneki."""
    parca = urllib.parse.urlsplit(url)
    host = (parca.hostname or "").lower()
    if (
        parca.scheme != "https"
        or parca.username
        or parca.password
        or not (host in IZINLI_ALAN_ADLARI or host.endswith(IZINLI_YONLENDIRME_SONEKLERI))
    ):
        raise SystemExit(f"izinli olmayan yönlendirme: {parca.scheme}://{host}")
    return url


class _YalnizHttpsYonlendirme(urllib.request.HTTPRedirectHandler):
    """CDN yönlendirmesi (ör. HF -> depolama) izinli, ama yalnız https'e ve izinli alan adlarına."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise urllib.error.HTTPError(newurl, code, "https olmayan yönlendirme reddedildi", headers, fp)
        yonlendirme_dogrula(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_ACICI = urllib.request.build_opener(_YalnizHttpsYonlendirme)


def akit(url: str, gecici: Path, boyut: int, acici=None, *, yeniden_denenen: bool = False) -> None:
    """`url`'yi `gecici` (.part) dosyasına indirir; yarım .part varsa Range ile KALDIĞI YERDEN sürer.

    Sunucu Range'i yok sayarsa (200 döner) baştan yazılır; 416 gelirse .part silinip baştan (Range'siz) denenir; .part boyutu
    manifest boyutundan büyükse bozuk sayılıp silinir; .part tam boyuttaysa ağa hiç gidilmez (sha256 çağıranda doğrulanır).
    Ağ hatasında (OSError) .part KORUNUR: yeniden çalıştırınca kaldığı yerden sürer. Boyut aşımı BoyutAsildi'dır (.part silinir)."""
    acici = acici or _ACICI
    mevcut = gecici.stat().st_size if gecici.is_file() else 0
    if mevcut > boyut:
        gecici.unlink()
        mevcut = 0
    if mevcut == boyut:
        return
    basliklar = {"User-Agent": "dubworld-kurulum"}
    if mevcut:
        basliklar["Range"] = f"bytes={mevcut}-"
    # S310: şema çağıranda https_dogrula ile yalnız https'e sınırlı; yönlendirme de yalnız https (_ACICI).
    istek = urllib.request.Request(url, headers=basliklar)  # noqa: S310
    try:
        yanit = acici.open(istek, timeout=60)
    except urllib.error.HTTPError as hata:
        if hata.code == 416 and mevcut and not yeniden_denenen:
            gecici.unlink(missing_ok=True)  # aralık geçersiz: güvenli yol baştan
            return akit(url, gecici, boyut, acici, yeniden_denenen=True)
        raise OSError(f"HTTP {hata.code}: {url}") from hata
    with yanit:
        devam = bool(mevcut) and getattr(yanit, "status", 200) == 206
        if mevcut and not devam:
            mevcut = 0  # sunucu Range'i yok saydı: baştan
        inen, son = mevcut, time.time()
        with open(gecici, "ab" if devam else "wb") as cikti:
            for parca in iter(lambda: yanit.read(1 << 20), b""):
                inen += len(parca)
                if inen > boyut:
                    # Manifestteki boyut üst sınırdır: sunucu fazlasını gönderirse diski doldurmadan dur.
                    raise BoyutAsildi(f"manifest boyutu aşıldı ({inen} > {boyut} bayt): {url}")
                cikti.write(parca)
                if time.time() - son > 5:
                    print(f"    {inen / 1e6:.0f}/{boyut / 1e6:.0f} MB", flush=True)
                    son = time.time()
    if gecici.stat().st_size < boyut:
        raise OSError(f"bağlantı erken kesildi ({gecici.stat().st_size}/{boyut} bayt): {url}")  # .part korunur, yeniden denenir


@contextlib.contextmanager
def dosya_kilidi(yol: Path, bildir_saniye: float = 15.0):
    """Süreçler arası kilit: `yol` dosyasının ilk baytı. Süreç ölünce işletim sistemi bırakır (bayat kilit kalmaz)."""
    with open(yol, "a+b") as dosya:
        son = time.monotonic()
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    dosya.seek(0)
                    msvcrt.locking(dosya.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(dosya.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() - son > bildir_saniye:
                    print(f"    başka bir süreç indiriyor, bekleniyor: {yol.stem}", flush=True)
                    son = time.monotonic()
                time.sleep(0.2)
        try:
            yield
        finally:
            if os.name == "nt":
                dosya.seek(0)
                msvcrt.locking(dosya.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(dosya.fileno(), fcntl.LOCK_UN)


def _dogru(yol: Path, kayit: dict) -> bool:
    return yol.is_file() and yol.stat().st_size == kayit["boyut"] and sha256_dosya(yol) == kayit["sha256"]


def _al(url: str, gecici: Path, beklenen: dict, ad: str) -> None:
    """`url` -> `gecici` (.part); 3 deneme; sha256 ve boyut tutmazsa .part silinir."""
    for deneme in range(1, 4):
        try:
            akit(url, gecici, beklenen["boyut"])
            break
        except BoyutAsildi as hata:
            gecici.unlink(missing_ok=True)
            raise SystemExit(str(hata)) from None
        except (OSError, http.client.HTTPException) as hata:
            if deneme == 3:
                raise SystemExit(f"indirilemedi ({hata}); yarım dosya korundu, yeniden çalıştırınca kaldığı yerden sürer: {url}") from hata
            time.sleep(5 * deneme)
    gelen = sha256_dosya(gecici)
    if gelen != beklenen["sha256"] or gecici.stat().st_size != beklenen["boyut"]:
        gecici.unlink(missing_ok=True)
        raise SystemExit(f"sha256 tutmadı: {ad}\n  beklenen {beklenen['sha256']}\n  gelen    {gelen}")


def _gz_ac(kaynak: Path, hedef: Path, kayit: dict) -> None:
    """Doğrulanmış .gz'yi `hedef`e açar; manifest boyutunu aşan ya da sha256'sı tutmayan çıktı silinir."""
    toplam = 0
    with gzip.open(kaynak, "rb") as giris, open(hedef, "wb") as cikti:
        for parca in iter(lambda: giris.read(1 << 20), b""):
            toplam += len(parca)
            if toplam > kayit["boyut"]:
                break
            cikti.write(parca)
    if toplam != kayit["boyut"] or sha256_dosya(hedef) != kayit["sha256"]:
        hedef.unlink(missing_ok=True)
        kaynak.unlink(missing_ok=True)
        raise SystemExit(f"açılan dosya sha256/boyut tutmadı: {kayit['hedef']}")


def indir(kayit: dict, kok: Path) -> str:
    url = https_dogrula(kayit["url"])
    hedef = _guvenli_hedef(kok, kayit["hedef"])
    if not re.fullmatch(r"[0-9a-f]{64}", kayit["sha256"]):
        raise SystemExit(f"sha256 henüz yayımlanmadı, indirilmez: {kayit['hedef']} (manifest değeri: {kayit['sha256']!r})")
    if _dogru(hedef, kayit):
        return "var"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    # Kilit .part'tan yerine koymaya kadar bütün adımı kapsar; kilidi alan son dosyayı yeniden denetler.
    with dosya_kilidi(hedef.with_name(hedef.name + ".kilit")):
        if _dogru(hedef, kayit):
            return "var"
        gecici = hedef.with_name(hedef.name + ".part")
        gz = kayit.get("gz")
        inecek = (gz or kayit)["boyut"]
        print(f"    indiriliyor: {hedef.name} ({inecek / 1e6:.1f} MB)", flush=True)
        if gz:
            arsiv = hedef.with_name(hedef.name + ".gz.part")
            _al(url, arsiv, gz, kayit["hedef"])
            _gz_ac(arsiv, gecici, kayit)
            arsiv.unlink()
        else:
            _al(url, gecici, kayit, kayit["hedef"])
        os.replace(gecici, hedef)
    return "indi"


def hf_refs_yaz(kok: Path, kayitlar: list[dict]) -> None:
    """HF önbellek düzeni: models--org--ad/refs/main = commit (çevrimdışı çözüm için)."""
    for kayit in kayitlar:
        parcalar = Path(kayit["hedef"]).parts
        if "snapshots" not in parcalar:
            continue
        i = parcalar.index("snapshots")
        model_kok = kok.joinpath(*parcalar[:i])
        refs = model_kok / "refs" / "main"
        refs.parent.mkdir(parents=True, exist_ok=True)
        refs.write_text(parcalar[i + 1], encoding="utf-8")


def ffmpeg_ac(kok: Path, kayit: dict) -> None:
    arsiv = _guvenli_hedef(kok, kayit["hedef"])
    hedef_bin = kok / "runtime_assets" / "ffmpeg" / "bin"
    if (hedef_bin / "ffmpeg.exe").is_file() and (hedef_bin / ".sha256").is_file() \
            and (hedef_bin / ".sha256").read_text().strip() == kayit["sha256"]:
        return
    hedef_bin.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(arsiv) as zf:
        for ad in zf.namelist():
            if ad.endswith(("/bin/ffmpeg.exe", "/bin/ffprobe.exe")) and ".." not in ad:
                (hedef_bin / Path(ad).name).write_bytes(zf.read(ad))
            if ad.endswith(("/LICENSE", "/README.txt")) and ".." not in ad:
                (hedef_bin.parent / Path(ad).name).write_bytes(zf.read(ad))
    (hedef_bin / ".sha256").write_text(kayit["sha256"], encoding="utf-8")


def main(argv=None) -> int:
    ayr = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ayr.add_argument("--adim", default=",".join(VARSAYILAN_ADIMLAR))
    ayr.add_argument("--kok", type=Path, default=KOK)
    ayr.add_argument("--liste", action="store_true")
    args = ayr.parse_args(argv)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))["dosyalar"]
    if args.liste:
        for kayit in manifest:
            print(f"{kayit['adim']:10} {kayit['boyut'] / 1e6:9.1f} MB  {kayit['lisans']:24}  {kayit['hedef']}")
        return 0
    adimlar = [a.strip() for a in args.adim.split(",") if a.strip()]
    bilinmeyen = set(adimlar) - {k["adim"] for k in manifest}
    if bilinmeyen:
        raise SystemExit(f"bilinmeyen adım: {', '.join(sorted(bilinmeyen))}")
    kok = args.kok.resolve()
    for adim in adimlar:
        kayitlar = [k for k in manifest if k["adim"] == adim]
        toplam = sum(k["boyut"] for k in kayitlar) / 1e6
        print(f"== {adim}: {len(kayitlar)} dosya, {toplam:.0f} MB", flush=True)
        for kayit in kayitlar:
            print(f"  {indir(kayit, kok)}: {kayit['hedef']}", flush=True)
        hf_refs_yaz(kok, kayitlar)
        if adim == "ffmpeg":
            ffmpeg_ac(kok, kayitlar[0])
        print(f"{adim.upper()}_OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
