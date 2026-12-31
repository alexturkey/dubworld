"""İki aday akışı (ses.akis = single_pass_2): adaylar seslendirmeye ulaşır, süreye uyan seçilir (GPU'suz)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from dublaj_hatti.bolum_00_omurga.core import dubber  # noqa: E402
from dublaj_hatti.bolum_40_ceviri.claude_code_cli.scripts import bridge_worker  # noqa: E402
from dublaj_hatti.bolum_50_seslendirme.tts_orkestratoru import service  # noqa: E402
from dublaj_hatti.bolum_50_seslendirme.voxcpm2_tts import api as voxcpm2_api  # noqa: E402


def _cfg(**ek):
    return dubber.DubConfig(tts_engine="voxcpm2", translator_engine="codex_bridge", target_lang="tr",
                            supertonic_flow_mode="single_pass_2", sample_rate=16000, **ek)


def _segment(index, text, start, end):
    return dubber.Segment(index=index, start=start, end=end, text=text)


def test_claude_yeniden_deneme_yalniz_duzeltilen_segmenti_degistirir(monkeypatch):
    def sonuc(*cift):
        return {"status": "success", "translations": [{"id": i, "candidates": [m]} for i, m in cift]}

    yanitlar = [sonuc((1, "bir"), (2, "eski")), sonuc((2, "yeni"))]
    monkeypatch.setattr(bridge_worker, "run_claude_model", lambda job, timeout: (yanitlar.pop(0), {}))
    monkeypatch.setattr(bridge_worker, "natural_blocks_review_violations",
                        lambda job, r: [{"id": 2}] if r["translations"][1]["candidates"] == ["eski"] else [])
    monkeypatch.setattr(bridge_worker, "build_natural_blocks_review_retry_job", lambda job, r, v, n: dict(job))
    job = {"job_id": "x", "target_language": "tr", "segments": [{"id": 1, "text": "one"}, {"id": 2, "text": "two"}]}
    result, _ = bridge_worker.run_natural_blocks_with_chain_review(job, 10)
    assert [t["candidates"] for t in result["translations"]] == [["bir"], ["yeni"]]


def test_adaylar_tasinir_elle_degisen_metnin_eski_adayi_birakilir():
    eski = SimpleNamespace(last_candidates_by_id={"1": ["a", "b"], "2": ["c", "d"]}, canonical_target_by_id={})
    segmentler = [_segment(1, "a", 0, 1), _segment(2, "c", 1, 2)]
    durum = dubber._aday_durumu(eski, segmentler)
    segmentler[1].text = "elle yazılan"
    yeni = SimpleNamespace()
    dubber._aday_durumunu_yukle(yeni, durum, segmentler)
    havuz = dubber._candidate_pool_from_translator(segmentler, [s.text for s in segmentler], yeni)
    assert havuz == {"1": ["a", "b"], "2": ["elle yazılan"]}


def test_eski_kayitta_aday_yoksa_tek_metinle_surer():
    yeni = SimpleNamespace()
    segmentler = [_segment(1, "a", 0, 1)]
    dubber._aday_durumunu_yukle(yeni, {}, segmentler)
    assert dubber._candidate_pool_from_translator(segmentler, ["a"], yeni) == {"1": ["a"]}


def test_voxcpm2_yalniz_iki_aday_akisinda_secim_yapar():
    assert dubber.should_use_real_tts_candidate_selection(_cfg())
    cfg = _cfg()
    cfg.supertonic_flow_mode = "natural_blocks_1"
    assert not dubber.should_use_real_tts_candidate_selection(cfg)
    cfg = _cfg()
    cfg.translator_engine = "yerel"
    assert not dubber.should_use_real_tts_candidate_selection(cfg)


def test_voxcpm2_sureye_uyan_adayi_secer(monkeypatch, tmp_path):
    sureler = {"uzun aday": 4.0, "uygun aday": 2.0}

    def sahte_motor(voice, parts, cfg, work_dir):
        import soundfile as sf

        work_dir.mkdir(parents=True, exist_ok=True)
        wavlar = {}
        for p in parts:
            yol = work_dir / f"{p['index']}.wav"
            t = np.arange(int(sureler[p["text"]] * 16000)) / 16000
            sf.write(yol, (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32"), 16000)
            wavlar[str(p["index"])] = str(yol)
        return {"wavlar": wavlar}

    def sahte_hizalama(audio_by_key, **_):
        for ses in audio_by_key.values():
            ses.candidate_alignment = {"success": True}
        return {}

    monkeypatch.setattr(voxcpm2_api, "_run_engine", sahte_motor)
    monkeypatch.setattr(service, "align_candidate_audio_batch", sahte_hizalama)
    sonuc = service.build_dubbed_audio_with_real_candidate_selection(
        [_segment(1, "uzun aday", 0.0, 2.0)], _cfg(), str(tmp_path), {"1": ["uzun aday", "uygun aday"]})
    assert sonuc.selected_texts_by_id == {"1": "uygun aday"}
    assert abs(len(sonuc.tts_result.segment_audios[1]) / 16000 - 2.0) < 0.1


def test_cevrilmemis_aday_seslendirmeye_tasinmaz():
    segmentler = [_segment(1, "Merhaba dostum", 0, 1)]
    segmentler[0].original_source_text = "Hello there my friend"
    ceviri = SimpleNamespace(last_candidates_by_id={"1": ["Hello there my friend", "Merhaba dostum"]})
    assert dubber._aday_durumu(ceviri, segmentler)["adaylar"] == {"1": ["Merhaba dostum"]}


def test_devamda_metin_okunan_adayla_ayni_kalir(tmp_path):
    ses = np.zeros(160, dtype=np.float32)
    sonuc = service.TTSBuildResult(audio=ses, timing_infos=[], segment_audios={1: ses})
    manifest, _ = dubber._write_tts_checkpoint(str(tmp_path), sonuc, 16000, {"1": "okunan aday"})
    segmentler = [_segment(1, "ilk aday", 0, 1)]
    dubber._okunan_metinleri_yukle(manifest, segmentler)
    assert segmentler[0].text == "okunan aday"
