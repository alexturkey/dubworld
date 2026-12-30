"""TinyASR çalıştırıcısı: yalnız standart kütüphane, ffmpeg ve tinyasr kütüphanesi (C API).

İstek JSON'unu okur, sonucu JSON dosyasına yazar; her iş ayrı süreçte açılıp kapanır. İndirme yapmaz: gereken
dosyaların yolları istekte gelir (indirme ve sha256 denetimi adaptörde, bolum_00_omurga/runtime/tinyasr_runtime.py).

İki görev: `detect` (sesten dil tanıma; yalnız elle ve platformdan dil yokken) ve `transcribe`.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

LIBRARY_VERSION = 10
SAMPLE_RATE = 16000
BYTES_PER_SECOND = SAMPLE_RATE * 4  # f32le, tek kanal
PUSH_BYTES = BYTES_PER_SECOND * 30
# Dil tanıma: sessizlikler atılır, ilk 29,5 sn gerçek konuşma dinlenir (tinylid en çok 30 sn kullanır).
LID_SPEECH_SECONDS = 29.5
LID_CHUNK_SECONDS = 60
LID_SEARCH_SECONDS = 600
# Ortak segmentleyicinin araya boşluk koymadan birleştirdiği diller (nihai_dublaj_segmentleri.py).
SPACELESS_LANGUAGES = {"ja", "zh", "yue", "th", "lo", "my"}
LANGUAGE_ALIASES = {"iw": "he", "in": "id", "nb": "no", "nn": "no", "cmn": "zh"}
LID_VARIANTS = {"ku": ("ku-Kurmanji", "ku-Sorani")}


class EngineError(RuntimeError):
    pass


def base_language(value: str) -> str:
    code = str(value or "").strip().replace("_", "-").split("-")[0].lower()
    return LANGUAGE_ALIASES.get(code, code)


def normalize_words(items: list[dict], language: str) -> list[dict]:
    """Motorun zamanlarını değiştirmez. Boşlukla yazılan dillerde aynı kelimenin `join` parçalarını birleştirir."""
    words: list[dict] = []
    for item in items:
        text = str(item["text"]).strip()
        if not text:
            continue
        start, end = float(item["start"]), float(item["end"])
        if item.get("join") and words and language not in SPACELESS_LANGUAGES:
            words[-1]["word"] += text
            words[-1]["end"] = max(words[-1]["end"], end)
            continue
        words.append({"word": text, "start": start, "end": end, "detected_language": language})
    return words


def open_audio(request: dict, start: float = 0.0, duration: float | None = None) -> subprocess.Popen:
    command = [request.get("ffmpeg") or "ffmpeg", "-nostdin", "-v", "error", "-threads", "2"]
    if start:
        command += ["-ss", f"{start:.3f}"]
    if duration:
        command += ["-t", f"{duration:.3f}"]
    command += ["-i", request["audio_path"], "-map", "0:a:0", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def load_library(path: str):
    library = ctypes.CDLL(path)
    pointer, text, u32, size = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_size_t
    for name, result, arguments in (
        ("tinyasr_version", u32, []),
        ("tinyasr_load_file", pointer, [text, text, text, size]),
        ("tinyasr_set_threads", None, [pointer, u32]),
        ("tinyasr_free", None, [pointer]),
        ("tinyasr_file_new", pointer, [pointer, text, u32, text, size]),
        ("tinyasr_file_push", None, [pointer, text, size]),
        ("tinyasr_file_finish", None, [pointer]),
        ("tinyasr_file_next", text, [pointer]),
        ("tinyasr_file_free", None, [pointer]),
        ("tinylid_load", pointer, [text, size]),
        ("tinylid_free", None, [pointer]),
        ("tinylid_set_threads", None, [pointer, u32]),
        ("tinylid_set_vad", ctypes.c_int32, [pointer, text, size]),
        ("tinylid_speech", ctypes.c_int64, [pointer, text, size, pointer]),
        ("tinylid_detect", ctypes.c_int32,
         [pointer, text, size, text, text, size, ctypes.POINTER(ctypes.c_float)]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    if library.tinyasr_version() != LIBRARY_VERSION:
        raise EngineError(f"TinyASR kütüphane sürümü beklenenden farklı: {library.tinyasr_version()}")
    return library


def read_speech(library, handle, request: dict) -> bytes:
    """İlk LID_SPEECH_SECONDS saniyelik konuşma (sessizlik, müzik, gürültü atılmış). İlk 10 dakikada hiç konuşma
    yoksa bulunana kadar sürer."""
    wanted = int(LID_SPEECH_SECONDS * SAMPLE_RATE) * 4
    duration = float(request["audio_duration_seconds"])
    speech, start = b"", 0.0
    while len(speech) < wanted and start < duration and (start < LID_SEARCH_SECONDS or not speech):
        process = open_audio(request, start, LID_CHUNK_SECONDS)
        pcm = process.stdout.read()
        if process.wait() != 0:
            raise EngineError("TinyASR ses dosyasını okuyamadı")
        if pcm:
            out = ctypes.create_string_buffer(len(pcm))
            count = library.tinylid_speech(handle, pcm, len(pcm) // 4, out)
            if count < 0:
                raise EngineError("TinyASR konuşma algılama çalışmadı")
            speech += out.raw[:count * 4]
        start += LID_CHUNK_SECONDS
    return speech[:wanted]


def detect(request: dict, library=None) -> dict:
    library = library or load_library(request["library"])
    model_dir = Path(request["model_dir"])
    lid = (model_dir / "tinylid.bin").read_bytes()
    vad = (model_dir / "silero_vad.onnx").read_bytes()
    handle = library.tinylid_load(lid, len(lid))
    if not handle:
        raise EngineError("TinyASR dil algılama modeli yüklenemedi")
    try:
        if library.tinylid_set_vad(handle, vad, len(vad)) != 0:
            raise EngineError("TinyASR konuşma algılama modeli yüklenemedi")
        library.tinylid_set_threads(handle, int(request["threads"]))
        candidates = ",".join(
            variant for code in request["models"] for variant in LID_VARIANTS.get(code, (code,))
        ).encode()
        speech = read_speech(library, handle, request)
        code, probability = ctypes.create_string_buffer(32), ctypes.c_float()
        if not speech or library.tinylid_detect(handle, speech, len(speech) // 4, candidates, code, 32,
                                                ctypes.byref(probability)) != 1:
            raise EngineError("TinyASR seste konuşma bulunamadı")
    finally:
        library.tinylid_free(handle)
    return {"language": base_language(code.value.decode()), "probability": round(probability.value, 4),
            "speech_seconds": round(len(speech) / BYTES_PER_SECOND, 2)}


def transcribe(request: dict) -> dict:
    threads, beam = int(request["threads"]), int(request["beam"])
    model_dir = Path(request["model_dir"])
    language = request["language"]
    started = time.perf_counter()
    library = load_library(request["library"])
    error = ctypes.create_string_buffer(512)
    model = library.tinyasr_load_file(str(model_dir / request["models"][language]).encode(),
                                      str(model_dir / "silero_vad.onnx").encode(), error, 512)
    if not model:
        raise EngineError(f"TinyASR modeli yüklenemedi: {error.value.decode(errors='replace')}")
    items: list[dict] = []
    pushed = 0
    try:
        library.tinyasr_set_threads(model, threads)
        loaded_at = time.perf_counter()
        session = library.tinyasr_file_new(model, language.encode(), beam, error, 512)
        if not session:
            raise EngineError(f"TinyASR oturumu açılamadı: {error.value.decode(errors='replace')}")
        try:
            def drain() -> None:
                while (value := library.tinyasr_file_next(session)) is not None:
                    items.extend(json.loads(value))

            process = open_audio(request)
            while chunk := process.stdout.read(PUSH_BYTES):
                pushed += len(chunk)
                library.tinyasr_file_push(session, chunk, len(chunk) // 4)
                drain()
            if process.wait() != 0:
                raise EngineError("TinyASR ses dosyasını okuyamadı")
            library.tinyasr_file_finish(session)
            drain()
        finally:
            library.tinyasr_file_free(session)
    finally:
        library.tinyasr_free(model)
    return {
        "language": language,
        "model": request["models"][language],
        "processed_audio_seconds": pushed / BYTES_PER_SECOND,
        "words": normalize_words(items, language),
        "timings": {"model_load_seconds": round(loaded_at - started, 3),
                    "transcription_seconds": round(time.perf_counter() - loaded_at, 3)},
    }


def audio_sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True)
    parser.add_argument("--output", required=True)
    arguments = parser.parse_args()
    output = Path(arguments.output)
    try:
        request = json.loads(Path(arguments.request).read_text(encoding="utf-8"))
        result = detect(request) if request["task"] == "detect" else transcribe(request)
        payload = {"ok": True, "engine": "tinyasr", "audio_sha256": audio_sha256(request["audio_path"]), **result}
    except (EngineError, OSError) as exc:
        payload = {"ok": False, "error": str(exc)}
    temporary = output.with_name(output.name + ".yarim")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, output)
    return 0 if payload["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
