import json
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from lab01.config import ROOT
from lab01.paths import set_workspace
from lab01.prompt import SYSTEM_PROMPT
from lab01.tools import (
    FILE_TOOLS,
    grep_files,
    head_file,
    load_skill_file,
    ls_dir,
    move_file,
    read,
    read_file,
    tail_file,
    web_fetch_url,
    write_file,
)


def parse(raw: str) -> dict:
    return json.loads(raw)


class ToolTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "input").mkdir()
        (self.root / "data").mkdir()
        set_workspace(self.root)
        self.sample = self.root / "input" / "note.txt"
        self.sample.write_text("альфа\nбета a.c\nабс\n", encoding="utf-8", newline="\n")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_eight_file_tools_are_present(self) -> None:
        self.assertEqual(
            [tool.name for tool in FILE_TOOLS],
            ["read", "head", "tail", "grep", "ls", "write", "move", "web_fetch"],
        )

    def test_read_head_tail_and_literal_grep(self) -> None:
        read = parse(read_file("input/note.txt"))
        self.assertTrue(read["ok"])
        self.assertFalse(read["data"]["truncated"])
        self.assertEqual(read["data"]["line_count"], 3)
        self.assertEqual(read["data"]["identity"]["id_source"], "new")

        head = parse(head_file("input/note.txt", 2))
        self.assertEqual(head["data"]["lines"], ["альфа", "бета a.c"])
        short = parse(head_file("input/note.txt", 10))
        self.assertEqual(short["data"]["line_count"], 3)

        tail = parse(tail_file("input/note.txt", 1))
        self.assertEqual(tail["data"]["lines"], ["абс"])
        empty = self.root / "input" / "empty.txt"
        empty.write_text("", encoding="utf-8")
        self.assertEqual(parse(tail_file("input/empty.txt", 3))["data"]["lines"], [])
        self.assertEqual(parse(head_file("input/empty.txt", 3))["data"]["lines"], [])
        self.assertFalse(parse(head_file("input/note.txt", 0))["ok"])

        found = parse(grep_files("a.c", "input", recursive=True, max_matches=10))
        self.assertEqual(found["data"]["matches"][0]["line"], 2)
        self.assertNotIn("абс", [item["text"] for item in found["data"]["matches"]])
        limited = parse(grep_files("а", "input/note.txt", max_matches=1))
        self.assertTrue(limited["data"]["truncated"])
        self.assertEqual(len(limited["data"]["matches"]), 1)

    def test_ls_sees_new_file_and_write_append(self) -> None:
        before = [item["name"] for item in parse(ls_dir("input"))["data"]["entries"]]
        self.assertEqual(before, ["note.txt"])
        (self.root / "input" / "late.md").write_text("новый", encoding="utf-8")
        after = [item["name"] for item in parse(ls_dir("input"))["data"]["entries"]]
        self.assertEqual(after, ["late.md", "note.txt"])

        written = parse(write_file("catalog.json", '{"documents": []}\n', "overwrite"))
        self.assertTrue(written["ok"])
        parse(write_file("catalog.json", "ещё\n", "append"))
        self.assertIn("ещё", (self.root / "catalog.json").read_text(encoding="utf-8"))
        self.assertFalse(parse(write_file("skills/organize_files/SKILL.md", "x", "overwrite"))["ok"])

    def test_move_preserves_bytes_and_blocks_conflict_and_escape(self) -> None:
        original = self.sample.read_bytes()
        moved = parse(move_file("input/note.txt", "data/courses/note.txt"))
        self.assertTrue(moved["ok"])
        self.assertTrue(moved["data"]["source_removed"])
        self.assertTrue(moved["data"]["content_unchanged"])
        self.assertFalse((self.root / "input" / "note.txt").exists())
        self.assertEqual((self.root / "data" / "courses" / "note.txt").read_bytes(), original)

        self.sample.write_text("вторая", encoding="utf-8")
        conflict = parse(move_file("input/note.txt", "data/courses/note.txt"))
        self.assertEqual(conflict["error"]["type"], "conflict")
        self.assertTrue(self.sample.exists())

        escaped = parse(read.invoke({"path": "../outside.txt"}))
        self.assertEqual(escaped["error"]["type"], "outside_workspace")
        outside = parse(read.invoke({"path": str(Path(__file__).resolve())}))
        self.assertEqual(outside["error"]["type"], "outside_workspace")
        missing = parse(read_file("input/missing.txt"))
        self.assertEqual(missing["error"]["type"], "not_found")

    def test_symlink_outside_workspace_is_rejected(self) -> None:
        outside = Path(tempfile.mkdtemp())
        try:
            (outside / "secret.txt").write_text("secret", encoding="utf-8")
            link = self.root / "input" / "alias"
            created = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                capture_output=True,
                text=True,
            )
            if created.returncode != 0:
                self.skipTest(created.stderr.strip() or "junction недоступен")
            result = parse(read.invoke({"path": "input/alias/secret.txt"}))
            self.assertEqual(result["error"]["type"], "outside_workspace")
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_web_fetch_success_error_and_timeout(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/missing"):
                    body = b"missing"
                    status = 404
                else:
                    body = "<html><body>лабораторная страница</body></html>".encode()
                    status = 200
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, fmt, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            success = parse(web_fetch_url(f"http://127.0.0.1:{port}/page", timeout=3))
            self.assertTrue(success["ok"])
            self.assertEqual(success["data"]["status"], 200)
            self.assertIn("лабораторная", success["data"]["text"])
            self.assertFalse(success["data"]["truncated"])
            missing = parse(web_fetch_url(f"http://127.0.0.1:{port}/missing", timeout=3))
            self.assertEqual(missing["error"]["type"], "http_status")
            self.assertEqual(missing["data"]["status"], 404)
        finally:
            server.shutdown()

        self.assertEqual(parse(web_fetch_url("file:///C:/Windows"))["error"]["type"], "invalid_url")

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        hang_port = sock.getsockname()[1]

        def hang():
            try:
                conn, _ = sock.accept()
                threading.Event().wait(2)
                conn.close()
            except OSError:
                return

        threading.Thread(target=hang, daemon=True).start()
        try:
            timed = parse(web_fetch_url(f"http://127.0.0.1:{hang_port}/slow", timeout=0.3))
            self.assertEqual(timed["error"]["type"], "timeout")
        finally:
            sock.close()

    def test_skills_load_selectively_and_prompt_has_no_procedure(self) -> None:
        set_workspace(ROOT / "workspace")
        organize = parse(load_skill_file("organize_files"))
        index = parse(load_skill_file("index_excerpts"))
        self.assertIn("ШАГИ_ОРГАНИЗАЦИИ", organize["data"]["instructions"])
        self.assertNotIn("ШАГИ_ИНДЕКСАЦИИ", organize["data"]["instructions"])
        self.assertIn("ШАГИ_ИНДЕКСАЦИИ", index["data"]["instructions"])
        self.assertNotIn("ШАГИ_ОРГАНИЗАЦИИ", index["data"]["instructions"])
        self.assertNotIn("ШАГИ_ОРГАНИЗАЦИИ", SYSTEM_PROMPT)
        self.assertNotIn("ШАГИ_ИНДЕКСАЦИИ", SYSTEM_PROMPT)
        unknown = parse(load_skill_file("both"))
        self.assertFalse(unknown["ok"])

    def test_fixture_has_required_input_set(self) -> None:
        root = ROOT / "workspace" / "input"
        files = [path for path in root.rglob("*") if path.is_file()]
        self.assertGreaterEqual(len(files), 10)
        self.assertTrue(any(path.stat().st_size == 0 for path in files))
        self.assertGreaterEqual([path.name for path in files].count("readme.md"), 2)
        top = {path.relative_to(root).parts[0] for path in files}
        self.assertTrue({"courses", "projects", "meetings"} <= top)
        extra = list((ROOT / "workspace" / "to_add").glob("*"))
        self.assertEqual(len(extra), 2)
        catalog = json.loads((ROOT / "workspace" / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["documents"], [])


if __name__ == "__main__":
    unittest.main()
