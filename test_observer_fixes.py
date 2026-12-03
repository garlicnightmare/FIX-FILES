import base64, hashlib, hmac, http.client, io, json, os, sys, threading, time, unittest
sys.path.insert(0, os.path.dirname(__file__))
from PIL import Image
import blender_window_capture as bwc
import observer

def win(**kw):
    d = dict(hwnd=1, rect=(0,0,1600,900), title="Blender", class_name="GHOST_WindowClass",
             image=r"d:\blender\blender.exe", visible=True, minimized=False)
    d.update(kw); return d

class Choose(unittest.TestCase):
    def test_exact_path(self):
        self.assertEqual(bwc.choose_window([win()])["hwnd"], 1)
    def test_other_install_folder_still_found(self):
        c = win(image=r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
        self.assertIs(bwc.choose_window([c]), c)
    def test_unreadable_path_uses_window_class(self):
        c = win(image="")
        self.assertIs(bwc.choose_window([c]), c)
    def test_unrelated_ghost_window_ignored(self):
        with self.assertRaises(bwc.BlenderCaptureUnavailable) as cm:
            bwc.choose_window([win(image="", title="Other app")])
        self.assertEqual(cm.exception.reason, "not_running")
    def test_not_running(self):
        with self.assertRaises(bwc.BlenderCaptureUnavailable) as cm:
            bwc.choose_window([win(image=r"c:\x\notepad.exe", class_name="Notepad")])
        self.assertEqual(cm.exception.reason, "not_running")
        with self.assertRaises(bwc.BlenderCaptureUnavailable):
            bwc.choose_window([])
    def test_minimized_reported(self):
        with self.assertRaises(bwc.BlenderCaptureUnavailable) as cm:
            bwc.choose_window([win(minimized=True, rect=(-32000,-32000,-31840,-31972))])
        self.assertEqual(cm.exception.reason, "minimized")
    def test_hidden_tiny(self):
        with self.assertRaises(bwc.BlenderCaptureUnavailable) as cm:
            bwc.choose_window([win(visible=False)])
        self.assertEqual(cm.exception.reason, "no_window")
    def test_prefers_largest_and_non_minimized(self):
        big = win(hwnd=2, rect=(0,0,1920,1080)); small = win(hwnd=3, rect=(0,0,400,300))
        mini = win(hwnd=4, minimized=True)
        self.assertEqual(bwc.choose_window([small, mini, big])["hwnd"], 2)

class Cache(unittest.TestCase):
    def test_cache_age(self):
        bwc._remember({"a": 1})
        self.assertEqual(bwc.get_cached_result(5), {"a": 1})
        bwc._LAST_GOOD["at"] -= 100
        self.assertIsNone(bwc.get_cached_result(5))

class Tables(unittest.TestCase):
    def test_tables_present_and_complete(self):
        self.assertEqual(set(observer._CONTROL_APPS), {"notepad","calculator","explorer","blender"})
        self.assertEqual(observer._CONTROL_APPS["blender"], [observer.BLENDER])
        for k in ("ENTER","F12","CTRL","ALT","SHIFT","PAGEDOWN"):
            self.assertIn(k, observer._CONTROL_KEYS)

def jpeg():
    b = io.BytesIO(); Image.new("RGB",(320,200),(30,60,90)).save(b,"JPEG"); return b.getvalue()

def fake_result():
    return {"image_b64": base64.b64encode(jpeg()).decode(), "media_type":"image/jpeg",
            "width":320,"height":200,"desktop_geometry":{},"window_title":"Blender","captured_at":int(time.time())}

class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        observer.ALLOWED_CLIENT = "127.0.0.1"
        cls.srv = observer.ThreadingHTTPServer(("127.0.0.1", 0), observer.Handler)
        cls.srv.daemon_threads = True
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
    @classmethod
    def tearDownClass(cls): cls.srv.shutdown()

    def get(self, path="/v1/blender/stream", read=1):
        ts = str(int(time.time())); nonce = os.urandom(16).hex()
        sig = hmac.new(observer.KEY, ts.encode()+b"\n"+nonce.encode()+b"\n", hashlib.sha256).hexdigest()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={"X-Jarvis-Timestamp":ts,"X-Jarvis-Nonce":nonce,"X-Jarvis-Signature":sig})
        return c, c.getresponse()

    def test_not_running_gives_clear_503(self):
        def boom(): raise observer.BlenderCaptureUnavailable("not_running","Blender does not appear to be running")
        observer.blender_window_capture = boom
        c, r = self.get(); body = json.loads(r.read())
        self.assertEqual(r.status, 503); self.assertEqual(body["reason"], "not_running"); c.close()

    def test_minimized_midstream_serves_stale_frame_then_recovers(self):
        calls = {"n": 0}
        def cap():
            calls["n"] += 1
            if calls["n"] == 1:
                r = fake_result(); bwc._remember(r); return r
            raise observer.BlenderCaptureUnavailable("minimized","Blender is minimized")
        observer.blender_window_capture = cap
        c, r = self.get(); self.assertEqual(r.status, 200)
        data = b""; 
        deadline = time.time()+6
        while data.count(b"X-Blender-Status") < 2 and time.time() < deadline:
            data += r.fp.read1(65536) if hasattr(r.fp, "read1") else r.read(2048)
        c.close()
        self.assertIn(b"X-Blender-Status: live", data)
        self.assertIn(b"X-Blender-Status: stale-minimized", data)

    def test_post_style_error_message_is_not_logged_as_traceback(self):
        log = observer.__file__ + ".errors.log"
        if os.path.exists(log): os.remove(log)
        observer._BLENDER_LOG_LAST.clear()
        for _ in range(5): observer._note_blender_unavailable("minimized","x")
        text = open(log).read()
        self.assertEqual(text.count("Blender unavailable (minimized)"), 1)
        self.assertNotIn("Traceback", text)

if __name__ == "__main__":
    unittest.main(verbosity=2)
