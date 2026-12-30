# TinyASR (`tinyasr`)

[Türkçe](#türkçe) · registry row: `src/dublaj_hatti/kayit.py` (`dubla kontrol` shows whether it can run here)

**What it does:** speech recognition with TinyASR (INT4 Zipformer) on the CPU, in its own process. Word start and end times come from the engine; no CTC alignment is added.

| | |
|---|---|
| License | code and weights: Apache-2.0 |
| Commercial use | yes |
| Source | https://github.com/dkaraush/tinyasr , https://huggingface.co/TelegramMessenger/TinyASR |
| Install | nothing to install: the files are downloaded on first use (pinned address + sha256 + size in `scripts/modeller.json`, steps `tinyasr` and `tinyasr-dil`) into `runtime_assets/model_cache/tinyasr/`. In advance: `scripts/kur.ps1 -Adim tinyasr` (library and detection files) and `dubla tinyasr-indir --dil tr,en` (or `--hepsi`, about 1.2 GB) |
| Hardware | CPU, 64-bit Windows |
| Languages | 73; one model file per language group (about 31-40 MB each) |
| Default | yes, for `auto` when CrisperWhisper Turbo is not installed and the TinyASR library can be installed |

**Settings**

- `transkripsiyon.motor = "auto"` (default) or `"tinyasr"`. With `auto`, faster-whisper + CTC is used instead, with a
  warning, for an unsupported language, an uncertain language guess on under 15 s of speech, or files that cannot be
  downloaded; with `tinyasr` these are a warning (uncertain guess) or an error
- language order: 1) `transkripsiyon.kaynak_dil`; 2) the platform's language tag, if supported; 3) detection from the
  first 29.5 s of actual speech (silence removed). If there is under 15 s of speech and the probability is under 0.80,
  a warning is logged. Set `transkripsiyon.kaynak_dil` when the language is wrong

**Your own build of the library:** point `DUBLAJ_TINYASR_DLL` at it. It is then used as is (no download, no sha256 check).
The build recipe is `third_party/tinyasr/Cargo.lock` plus source commit `c2e03f26`.

**Common errors**

- "TinyASR dosyası alınamadı" (file could not be fetched) → the message ends with the command to run while online.
- "kaynak dili desteklemiyor" (language not supported) → set `transkripsiyon.kaynak_dil` or pick `faster_whisper_ctc`.

**Known limits:** words can be skipped in overlapping or very fast speech; fillers and repetitions are not written; the
language is chosen once for the whole file; no speaker diarisation.

## Türkçe

**Ne yapar:** TinyASR (INT4 Zipformer) ile işlemcide, ayrı süreçte konuşma tanıma. Kelime başlangıç ve bitişi motordan gelir; CTC hizalama eklenmez.

| | |
|---|---|
| Lisans | kod ve ağırlık: Apache-2.0 |
| Ticari kullanım | evet |
| Kaynak | https://github.com/dkaraush/tinyasr , https://huggingface.co/TelegramMessenger/TinyASR |
| Kurulum | kurulacak bir şey yok: dosyalar ilk kullanımda (`scripts/modeller.json` adım `tinyasr` ve `tinyasr-dil`: sabit adres + sha256 + boyut) `runtime_assets/model_cache/tinyasr/` altına iner. Önceden: `scripts/kur.ps1 -Adim tinyasr` (kütüphane ve algılama dosyaları), `dubla tinyasr-indir --dil tr,en` (ya da `--hepsi`, yaklaşık 1,2 GB) |
| Donanım | işlemci, 64 bit Windows |
| Diller | 73; dil grubu başına bir model dosyası (yaklaşık 31-40 MB) |
| Varsayılan | evet: `auto`, CrisperWhisper Turbo kurulu değilse ve TinyASR kütüphanesi kurulabiliyorsa |

**Ayarlar**

- `transkripsiyon.motor = "auto"` (varsayılan) ya da `"tinyasr"`. `auto`'da desteklenmeyen dilde, 15 sn'den kısa
  konuşmada güvenilmez dil tahmininde ya da dosyalar inemezse uyarıyla faster-whisper + CTC kullanılır; `tinyasr` elle
  seçiliyse güvenilmez tahmin uyarıdır, ötekiler hatadır
- dil sırası: 1) `transkripsiyon.kaynak_dil`; 2) platformun dil etiketi (destekleniyorsa); 3) sessizlikler atılıp ilk
  29,5 sn gerçek konuşmadan tanıma. Konuşma 15 sn'den kısa ve olasılık 0,80'den düşükse uyarı yazılır. Dil yanlışsa
  `transkripsiyon.kaynak_dil` verin

**Kendi derlemeniz:** `DUBLAJ_TINYASR_DLL` ile yolunu verin; olduğu gibi kullanılır (indirme ve sha256 denetimi yok).

**Sık hatalar**

- "TinyASR dosyası alınamadı" → iletinin sonunda internet varken çalıştırılacak komut yazar.
- "kaynak dili desteklemiyor" → `transkripsiyon.kaynak_dil` verin ya da `faster_whisper_ctc` seçin.

**Bilinen sınırlar:** üst üste ya da çok hızlı konuşmada kelime atlanabilir; dolgu sesleri ve tekrarlar yazılmaz; dil
bütün dosya için bir kez seçilir; konuşmacı ayrımı yoktur.
