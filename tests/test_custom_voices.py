import unittest
import os
import json
import shutil
import sys

# Add workspace to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.dub_helpers import list_preset_voices, _load_preset_voice

class TestCustomVoices(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.custom_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "custom_voices.json"
        )
        # Backup existing custom_voices.json
        self.backup_path = self.custom_path + ".bak"
        if os.path.exists(self.custom_path):
            shutil.move(self.custom_path, self.backup_path)
            
    def tearDown(self):
        # Restore backup
        if os.path.exists(self.backup_path):
            if os.path.exists(self.custom_path):
                os.remove(self.custom_path)
            shutil.move(self.backup_path, self.custom_path)
        elif os.path.exists(self.custom_path):
            try:
                os.remove(self.custom_path)
            except Exception:
                pass

    async def test_custom_voice_lifecycle(self):
        # 1. Verify custom voices list has 0 custom voices initially (since setup hides/cleans it)
        initial_voices = list_preset_voices()
        custom_voices = [v for v in initial_voices if v.get("is_custom")]
        self.assertEqual(len(custom_voices), 0)

        # 2. Extract a voice reference (generate a quick silent wav and run encode_ref)
        test_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "temp_runs", "preview_train_test_session"
        )
        if os.path.exists(test_dir):
            try:
                shutil.rmtree(test_dir)
            except Exception:
                pass
        os.makedirs(test_dir, exist_ok=True)
        
        # Generate standard silent wav
        from pydub import AudioSegment
        silent = AudioSegment.silent(duration=2000, frame_rate=16000)
        ref_path = os.path.join(test_dir, "reference_voice.wav")
        silent.export(ref_path, format="wav")

        # Run encoding using ONNX engine
        from vieneu._v3_turbo_engine.onnx_runtime_lite import OnnxV3LiteEngine
        engine = OnnxV3LiteEngine(threads=1)
        codes = engine._encode_ref(ref_path)
        self.assertIsNotNone(codes)
        
        # Save codes to temp codes.json
        codes_list = codes.tolist()
        codes_path = os.path.join(test_dir, "codes.json")
        with open(codes_path, "w") as f:
            json.dump(codes_list, f)

        # 3. Save voice to registry
        custom_presets = {}
        custom_presets["Test Giọng Custom"] = {
            "codes": codes_list,
            "reserved_id": None,
            "gender": "nam",
            "description": "Giọng test"
        }
        with open(self.custom_path, "w", encoding="utf-8") as f:
            json.dump(custom_presets, f, ensure_ascii=False, indent=2)

        # 4. Verify listed and loaded
        updated_voices = list_preset_voices()
        custom_voices = [v for v in updated_voices if v.get("is_custom")]
        self.assertEqual(len(custom_voices), 1)
        self.assertEqual(custom_voices[0]["name"], "Test Giọng Custom")
        self.assertEqual(custom_voices[0]["gender"], "nam")

        name, loaded_codes, tok = _load_preset_voice("Test Giọng Custom")
        self.assertEqual(name, "Test Giọng Custom")
        self.assertEqual(loaded_codes.tolist(), codes_list)

        # Cleanup temp run
        if os.path.exists(test_dir):
            try:
                shutil.rmtree(test_dir)
            except Exception:
                pass

    def test_find_optimal_speech_window(self):
        from app.preview import find_optimal_speech_window
        import tempfile

        vtt_content = """WEBVTT

00:00:10.000 --> 00:00:12.000
[Music]

00:01:10.000 --> 00:01:14.000
I am explaining origami here.

00:01:14.500 --> 00:01:18.000
It is a very ancient art.

00:01:18.500 --> 00:01:23.000
And we can make beautiful things with it.

00:01:30.000 --> 00:01:32.000
[Applause]
"""
        with tempfile.NamedTemporaryFile(suffix=".vtt", delete=False, mode="w", encoding="utf-8") as f:
            f.write(vtt_content)
            temp_path = f.name

        try:
            start, end = find_optimal_speech_window(temp_path)
            # The continuous speech is from 01:10 (70s) to 01:23 (83s)
            self.assertGreaterEqual(start, 68.0)
            self.assertLessEqual(end, 85.0)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

if __name__ == "__main__":
    unittest.main()
