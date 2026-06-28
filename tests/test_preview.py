import unittest
import os
import shutil
import sys

# Add workspace to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.preview import init_preview_session, synthesize_preview

class TestVoicePreview(unittest.IsolatedAsyncioTestCase):
    async def test_preview_flow(self):
        test_dir = "temp_runs/test_preview_session"
        if os.path.exists(test_dir):
            try:
                shutil.rmtree(test_dir)
            except Exception:
                pass
            
        url = "https://www.youtube.com/watch?v=1U4dPKq6mJ4"
        res = await init_preview_session(url, test_dir)
        
        self.assertGreater(len(res["segments"]), 0)
        self.assertIn("translation", res["segments"][0])
        
        preset_wav = await synthesize_preview(test_dir, "Ngọc Linh", clone_voice=False)
        self.assertTrue(os.path.exists(preset_wav))
        
        clone_wav = await synthesize_preview(test_dir, "cloned", clone_voice=True)
        self.assertTrue(os.path.exists(clone_wav))

        # Cleanup
        if os.path.exists(test_dir):
            try:
                shutil.rmtree(test_dir)
            except Exception:
                pass

if __name__ == "__main__":
    unittest.main()
