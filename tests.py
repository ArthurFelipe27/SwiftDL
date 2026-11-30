import os
import time
import tempfile
import unittest
from unittest.mock import patch

from storage import Storage
from swiftdl_core import SwiftDLCore, DownloadCancelledError
from main import QueueManager


class TestSwiftDLSuite(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_swiftdl.db")
        self.storage = Storage(db_path=self.db_path)
        self.core = SwiftDLCore()

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_01_url_validation_and_sanitization(self):
        """Testa validação de URLs válidas, inválidas e prevenção de Path Traversal."""
        ok, _ = self.core.validate_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertTrue(ok)

        bad_proto, _ = self.core.validate_url("javascript:alert(1)")
        self.assertFalse(bad_proto)

        bad_chars, _ = self.core.validate_url("https://exemplo.com/video;rm -rf /")
        self.assertFalse(bad_chars)

        sanitized = self.core.sanitize_name("../../etc/passwd*?<>|")
        self.assertNotIn("..", sanitized)
        self.assertNotIn("/", sanitized)

    def test_02_multiple_links_and_deduplication(self):
        """Testa entrada de múltiplos links, linhas vazias, inválidos e duplicatas."""
        qm = QueueManager(self.storage, self.core)
        qm.shutdown()  # Desativa o dispatcher para inspecionar o estado de entrada

        raw_input = "\n".join([
            "https://exemplo.com/v1",
            "",
            "https://exemplo.com/v2",
            "https://exemplo.com/v1",
            "link_invalido_sem_http"
        ])

        res = qm.enqueue_urls(
            raw_input=raw_input,
            base_path=self.temp_dir.name,
            format_mode="video_audio",
            expand_playlists=False
        )

        self.assertEqual(res["added"], 2)
        self.assertEqual(res["duplicates"], 1)
        self.assertEqual(len(res["invalid"]), 1)

    def test_03_playlist_expansion(self):
        """Testa identificação e desmembramento de playlist na fila."""
        qm = QueueManager(self.storage, self.core)
        qm.shutdown()

        fake_playlist = {
            "type": "playlist",
            "playlist_title": "Curso Python",
            "items": [
                {"url": "https://youtube.com/watch?v=11111111111", "title": "Aula 1", "playlist_index": 1},
                {"url": "https://youtube.com/watch?v=22222222222", "title": "Aula 2", "playlist_index": 2},
            ]
        }

        with patch.object(self.core, "extract_url_info", return_value=fake_playlist):
            qm._expand_playlists_worker(
                ["https://youtube.com/playlist?list=PL123"],
                self.temp_dir.name,
                "video_audio",
                "",
                True
            )

        items = self.storage.get_all_queue_items()
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["origin_type"], "playlist")
        self.assertEqual(items[0]["playlist_title"], "Curso Python")

    def test_04_individual_cancellation_and_concurrency(self):
        """
        Garante que cancelar um download ativo interrompe apenas o item selecionado
        sem afetar os demais downloads em andamento.
        """
        def fake_download_task(task, cancel_event, on_progress, overwrite=False):
            for i in range(15):
                if cancel_event.is_set():
                    raise DownloadCancelledError("Cancelado")
                on_progress({"status": "Baixando", "progress": i * 6.0, "speed": "2MB/s", "eta": "00:05"})
                time.sleep(0.04)
            out_file = os.path.join(self.temp_dir.name, f"{task['id']}.mp4")
            with open(out_file, "wb") as f:
                f.write(b"video_content")
            return {"success": True, "title": task["title"], "output_path": out_file, "file_size": 13}

        with patch.object(self.core, "download_task", side_effect=fake_download_task):
            qm = QueueManager(self.storage, self.core)
            qm.update_settings({"max_concurrent": 2})

            qm.enqueue_urls(
                "https://exemplo.com/keep\nhttps://exemplo.com/cancel_me",
                base_path=self.temp_dir.name,
                format_mode="video_audio",
                expand_playlists=False
            )

            items = self.storage.get_all_queue_items()
            cancel_target = next(it for it in items if "cancel_me" in it["url"])
            keep_target = next(it for it in items if "keep" in it["url"])

            time.sleep(0.15)
            qm.cancel_task(cancel_target["id"])

            # Aguarda o término das threads com timeout seguro
            deadline = time.time() + 3.0
            while time.time() < deadline:
                c_item = self.storage.get_queue_item(cancel_target["id"])
                k_item = self.storage.get_queue_item(keep_target["id"])
                if c_item["status"] == "Cancelado" and k_item["status"] == "Concluído":
                    break
                time.sleep(0.05)

            qm.shutdown()

            c_item = self.storage.get_queue_item(cancel_target["id"])
            k_item = self.storage.get_queue_item(keep_target["id"])

            self.assertEqual(c_item["status"], "Cancelado")
            self.assertEqual(k_item["status"], "Concluído")

    def test_05_failure_persistence_and_retry(self):
        """
        Verifica se falhas são salvas no SQLite, não bloqueiam os demais itens
        e permanecem gravadas após reinicializar o Storage.
        """
        def fake_failing_download(task, cancel_event, on_progress, overwrite=False):
            if "bad" in task["url"]:
                raise RuntimeError("Video unavailable")
            out_file = os.path.join(self.temp_dir.name, f"{task['id']}.mp4")
            with open(out_file, "wb") as f:
                f.write(b"ok")
            return {"success": True, "title": "Video OK", "output_path": out_file, "file_size": 2}

        with patch.object(self.core, "download_task", side_effect=fake_failing_download):
            qm = QueueManager(self.storage, self.core)
            qm.update_settings({"auto_retry_count": 0})
            qm.enqueue_urls(
                "https://exemplo.com/bad\nhttps://exemplo.com/good",
                base_path=self.temp_dir.name,
                format_mode="video_audio",
                expand_playlists=False
            )

            deadline = time.time() + 3.0
            while time.time() < deadline:
                failures = self.storage.get_failed_history()
                if len(failures) >= 1:
                    break
                time.sleep(0.05)

            qm.shutdown()

        reopened_storage = Storage(db_path=self.db_path)
        failures = reopened_storage.get_failed_history()
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]["url"], "https://exemplo.com/bad")

    def test_06_fullscreen_removed_from_ui(self):
        """Confirma que o botão e funções de tela cheia foram removidos do HTML."""
        html_path = os.path.join("web", "index.html")
        if not os.path.exists(html_path):
            html_path = "index.html"
        if os.path.exists(html_path):
            with open(html_path, "r", encoding="utf-8") as f:
                content = f.read()
            self.assertNotIn("toggleFullscreen", content)
            self.assertNotIn("toggle_fullscreen", content)


if __name__ == "__main__":
    unittest.main()