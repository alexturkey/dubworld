---
name: stt-motorlari
description: "Choose and run a speech-to-text (transcription) engine and the right source-language detection mode: TinyASR, faster-whisper, WhisperX, CrisperWhisper Turbo, Parakeet, YouTube captions. Use when the user says 'which transcription engine', 'better word timing', 'English only on CPU', 'language detection', 'mixed language', 'code-switching', 'kaynak dil', 'transkript motoru', 'dil tespiti', 'transcribe this', or transcription quality/timing is wrong."
---

# Speech-to-text engines and language detection / STT motorları ve dil tespiti

Türkçe özet en altta. / Turkish summary at the end.

## When to use

Picking or changing `transkripsiyon.motor`, fixing wrong language detection, or transcribing without dubbing.
Every engine has its own page: `docs/motorlar/<engine>.md` (name = setting value).

## Engines at a glance

| Setting value | Device | Languages | License (weights) | Install |
|---|---|---|---|---|
| `tinyasr` | CPU (64-bit Windows) | 73 | Apache-2.0 | files download on first use; ahead: `kur.ps1 -Adim tinyasr`, `dubla tinyasr-indir --dil tr,en` |
| `faster-whisper` | GPU or CPU | multilingual | MIT | base install |
| `whisperx` | GPU or CPU | multilingual (+ pyannote speakers, optional) | BSD-2 code; MIT / CC-BY-4.0 models | base install |
| `crisperwhisper_turbo_ct2` | NVIDIA GPU + WSL2 | Whisper languages | **non-commercial** | `kur.ps1 -Adim crisper -TicariOlmayanKabul` |
| `parakeet_cpu_align` | CPU | English | NVIDIA Open Model License (conditional) | `kur.ps1 -Adim parakeet` (package + model, sha256-pinned) |
| `youtube_translate` | GPU or CPU (CTC only) | caption track | YouTube terms | `kur.ps1 -Adim youtube` |
| `auto` (default) | — | — | — | CrisperWhisper Turbo if installed, else TinyASR when its library can be installed; faster-whisper + CTC when TinyASR cannot be used, does not cover the language, or is unsure on short speech |

TinyASR gives word times itself. Every other engine except CrisperWhisper gets its word times from wav2vec2 **CTC forced alignment** (one timing contract
for every engine; [ADR 0005](../../../docs/adr/0005-ctc-forced-alignment-only-time-source.md)).

## Steps

1. Check what is installed: `dubla kontrol` (line `stt:`).
2. Choose with this order of questions:
   - Non-commercial use allowed **and** NVIDIA GPU? → `crisperwhisper_turbo_ct2` (most accurate word times; `auto`
     picks it when installed). Tell the user about the non-commercial license first.
   - Commercial use or no WSL2 → `tinyasr` (what `auto` picks; CPU) or `faster-whisper` / `whisperx` (the latter if
     pyannote speaker labels in the transcript are needed: `ileri.pyannote_konusmaci_ayrimi=true`, needs `HF_TOKEN` and accepted model terms).
   - English source, CPU only → `parakeet_cpu_align` (fastest measured).
3. Set the language mode ([docs/tarifler/dil_tespiti.md](../../../docs/tarifler/dil_tespiti.md)):
   - known single language → `transkripsiyon.kaynak_dil=en` (skips detection, safest);
   - unknown single language → `auto` (default);
   - TinyASR picked the wrong language → `transkripsiyon.kaynak_dil=<iso>`;
   - speakers switch language → CrisperWhisper + `transkripsiyon.crisper_dil_tespiti=continuous_stream`;
4. Run:
   ```powershell
   dubla video.mp4 --ayar transkripsiyon.motor=whisperx --ayar transkripsiyon.kaynak_dil=en
   dubla transkript video.mp4 --bicim srt                       # transcript only
   dubla yaziya-dok video.mp4 --motor faster-whisper --dil auto -o out\transcript.json
   ```
5. Model and precision (faster-whisper / whisperx only): `transkripsiyon.model` (`large-v3-turbo` default,
   `distil-*` English only) and `transkripsiyon.hesap_tipi=auto` (int8 or float32 on older GPUs; fp16 is refused there).

## Common errors

| Symptom | Fix |
|---|---|
| `CUDA out of memory` in WhisperX | close other GPU programs; the job retries once in int8; [low_vram.md](../../../docs/engineering/low_vram.md) |
| "TinyASR dosyası alınamadı" (file could not be fetched) | run the `dubla tinyasr-indir` command in the message while online, or pick `faster_whisper_ctc` |
| English-only engine with another language | settings error by design; pick a multilingual engine |
| CrisperWhisper on a CPU machine | error by design (no CPU path) |
| Manual engine shows `yok` | follow its `docs/motorlar/<engine>.md` install section |

## Related

[docs/tarifler/dil_tespiti.md](../../../docs/tarifler/dil_tespiti.md) · [docs/diller.md](../../../docs/diller.md) ·
[docs/donanim.md](../../../docs/donanim.md) · [docs/engineering/transcription.md](../../../docs/engineering/transcription.md) ·
[docs/engineering/crisperwhisper_turbo_ct2.md](../../../docs/engineering/crisperwhisper_turbo_ct2.md) ·
[docs/engineering/word_alignment.md](../../../docs/engineering/word_alignment.md) · engine pages:
[faster-whisper](../../../docs/motorlar/faster-whisper.md), [whisperx](../../../docs/motorlar/whisperx.md),
[crisperwhisper_turbo_ct2](../../../docs/motorlar/crisperwhisper_turbo_ct2.md),
[parakeet_cpu_align](../../../docs/motorlar/parakeet_cpu_align.md),
[youtube_translate](../../../docs/motorlar/youtube_translate.md), [tinyasr](../../../docs/motorlar/tinyasr.md)

## Türkçe özet

Motor `transkripsiyon.motor` ile seçilir; `auto` CrisperWhisper Turbo kuruluysa onu, değilse kütüphanesi kurulabiliyorsa TinyASR'ı alır; TinyASR
kullanılamıyorsa, dili desteklemiyorsa ya da kısa seste dil belirsizse faster-whisper + CTC. Dil modeli iş gerektirdiğinde
iner; önceden: `dubla tinyasr-indir --dil tr,en`.
Ticari olmayan kullanım + NVIDIA GPU → CrisperWhisper Turbo (en iyi kelime zamanı, lisans önce söylenir); ticari ya
da WSL2 yok → TinyASR (ya da faster-whisper / whisperx); İngilizce + yalnız işlemci → parakeet.
Dil: bilinen tek dil → `kaynak_dil=<kod>`, bilinmiyor → `auto`, karışık konuşma ya da bölüm bölüm farklı dil → CrisperWhisper +
`continuous_stream`. Her motorun sayfası `docs/motorlar/<ad>.md`.
