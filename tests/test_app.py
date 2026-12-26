import base64
import io
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

from pypdf import PdfReader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import web
import worker
from storage import READY, FAILED, QUEUED


class Memory:
    base = "https://storage.yandexcloud.net/test/"

    def __init__(self):
        self.items, self.files = {}, {}

    def put(self, key, data, mime):
        self.files[key] = data if isinstance(data, bytes) else data.read()

    def save(self, job, *, expected=None):
        if expected and expected != self.version(job["id"])[1]:
            return False
        self.items[job["id"]] = dict(job)
        return True

    def version(self, uid):
        return self.get(uid), repr(self.get(uid))

    def get(self, uid):
        return dict(self.items[uid])

    def request(self, method, key):
        if method == "DELETE":
            self.files.pop(key, None)
        else:
            return SimpleNamespace(content=self.files[key])

    def jobs(self):
        return list(self.items.values())[::-1]


class Tests(unittest.TestCase):
    def setUp(self):
        self.db = Memory()
        self.sent = []
        p = patch.object(web, "enqueue", self.sent.append)
        p.start()
        self.addCleanup(p.stop)

    def submit(self, url="invalid-url", title="ВвОТ: Лекция № 1"):
        return web.route({"path": "/create", "httpMethod": "POST",
                          "body": urlencode(dict(title=title, url=url))}, self.db)

    def test_empty(self):
        for url, title in [(" ", "А"), ("https://disk.yandex.ru/i/file", "")]:
            self.assertEqual(self.submit(url, title)["statusCode"], 400)
        self.assertFalse(self.db.items)

    def test_parallel_and_escaping(self):
        for i in [1, 2]:
            r = self.submit("https://disk.yandex.ru/i/" + str(i), "<script>" + str(i))
            self.assertEqual((r["statusCode"], r["headers"]["Location"]), (303, "/jobs"))
        self.assertEqual(len(set(self.sent)), 2)
        html = web.route({"path": "/jobs"}, self.db)["body"]
        self.assertNotIn("<script>", html)
        self.assertLess(html.index(self.sent[1]), html.index(self.sent[0]))
        self.assertEqual(html.count(QUEUED), 2)
        self.assertNotIn("Скачать PDF", html)

    def test_invalid(self):
        for url in ["invalid-url", "https://disk.yandex.ru.example.org/i/x", "file:///etc/hosts"]:
            self.submit(url)
            uid = self.sent[-1]
            worker.process(self.db, uid, "")
            self.assertEqual(self.db.get(uid)["error"], worker.BAD_LINK)
            self.assertEqual(self.db.get(uid)["status"], FAILED)
            self.assertEqual(web.route({"path": "/pdf", "queryStringParameters": {"id": uid}}, self.db)["statusCode"], 404)

    def test_unavailable(self):
        self.submit("https://disk.yandex.ru/i/closed")
        with patch.object(worker, "call", return_value=SimpleNamespace(status_code=404)):
            worker.process(self.db, self.sent[0], "")
        self.assertEqual(self.db.get(self.sent[0])["error"], worker.CLOSED)

    def test_mime(self):
        with patch.object(worker, "call") as call:
            call.return_value.json.return_value = {"type": "file", "mime_type": "audio/mp3"}
            with self.assertRaisesRegex(worker.Problem, "video/mp4"):
                worker.disk_url("https://disk.yandex.ru/i/test.mp4")

    def test_folder(self):
        with patch.object(worker, "call") as call:
            call.return_value.json.return_value = {"type": "dir"}
            with self.assertRaisesRegex(worker.Problem, "папка"):
                worker.disk_url("https://disk.360.yandex.ru/d/folder")

    def test_interrupted_job_never_restarts_recognition(self):
        self.submit()
        uid = self.sent[0]
        self.db.items[uid].update(status=worker.WORKING, started=100)
        with patch.object(worker, "disk_url") as fetch, patch.object(worker.time, "time", return_value=200):
            worker.process(self.db, uid, "")
            self.assertEqual(self.db.get(uid)["status"], worker.WORKING)
            self.db.items[uid]["started"] = -500
            worker.process(self.db, uid, "")
            self.assertEqual(self.db.get(uid)["status"], FAILED)
            fetch.assert_not_called()

    def test_paid_request_not_repeated(self):
        with patch.object(worker.requests, "request", side_effect=worker.requests.Timeout) as api:
            with self.assertRaises(worker.requests.Timeout):
                worker.call("POST", "https://example.invalid/")
            api.assert_called_once()

    def test_claim_conflict(self):
        self.submit()
        with patch.object(self.db, "save", return_value=False), patch.object(worker, "disk_url") as fetch:
            worker.process(self.db, self.sent[0], "")
            fetch.assert_not_called()

    def test_speechkit_operation(self):
        with patch.object(worker, "call") as call, patch.object(worker.time, "sleep"):
            call.return_value.json.side_effect = [
                {"id": "test"}, {"done": False},
                {"done": True, "response": {"chunks": [
                    {"alternatives": [{"text": "Первая часть"}]},
                    {"alternatives": [{"text": "Вторая часть"}]}]}}]
            result = worker.recognize({}, "https://storage.yandexcloud.net/test/test.ogg", float("inf"))
            self.assertEqual(result, "Первая часть Вторая часть")
            self.assertEqual(call.call_count, 3)

    def test_summary_parts(self):
        uri = "gpt://test/yandexgpt-lite/latest"
        with patch.object(worker, "call") as call, patch.dict(worker.os.environ, MODEL_URI=uri):
            call.return_value.json.return_value = {"result": {"alternatives": [{"message": {"text": "Тезис"}}]}}
            result = worker.summarize({}, "облако " * 2000, float("inf"))
            self.assertEqual(result, "Тезис")
            self.assertEqual(call.call_count, 3)
            for request in call.call_args_list:
                self.assertEqual(request.kwargs["json"]["modelUri"], uri)

    def test_delivery_failure(self):
        with patch.object(web, "enqueue", side_effect=TimeoutError()):
            self.submit()
        self.assertEqual(self.db.jobs()[0]["status"], FAILED)
        self.assertIn("очередь", self.db.jobs()[0]["error"])

    def test_mp4_to_pdf(self):
        def video(_, target, deadline):
            subprocess.run([worker.imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
                "-i", "color=c=white:s=160x90:d=1", "-f", "lavfi", "-i", "anullsrc=d=1",
                "-c:v", "mpeg4", "-c:a", "aac", str(target)], check=True)

        self.submit("https://disk.yandex.ru/i/test")
        uid = self.sent[0]
        with patch.object(worker, "disk_url", return_value="test"), patch.object(worker, "download", video), \
                patch.object(worker, "recognize", return_value="Речь") as stt, \
                patch.object(worker, "summarize", return_value="Очередь разделяет компоненты."):
            worker.process(self.db, uid, "")
            worker.process(self.db, uid, "")
            stt.assert_called_once()
        self.assertEqual(self.db.get(uid)["status"], READY)
        self.assertEqual(list(self.db.files), ["pdf/" + uid + ".pdf"])
        r = web.route({"path": "/pdf", "queryStringParameters": {"id": uid}}, self.db)
        content = PdfReader(io.BytesIO(base64.b64decode(r["body"]))).pages[0].extract_text()
        self.assertIn("ВвОТ: Лекция № 1", content)
        self.assertIn("Очередь разделяет компоненты.", content)


if __name__ == "__main__":
    unittest.main()
