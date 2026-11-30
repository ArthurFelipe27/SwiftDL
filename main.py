import os
import sys
import csv
import uuid
import json
import time
import threading
import subprocess
from datetime import datetime
from typing import Dict, Any, List, Optional

import webview
from swiftdl_core import SwiftDLCore, DownloadCancelledError
from storage import Storage


DEFAULT_SETTINGS = {
    "default_path": os.path.join(os.path.expanduser("~"), "Downloads"),
    "max_concurrent": 2,
    "auto_retry_count": 1,
    "overwrite_existing": False,
    "create_subfolder": True,
    "default_format": "video_audio",
    "theme": "dark"
}


class QueueManager:
    """
    Camada de gerenciamento de tarefas: controla estados, fila dinâmica,
    concorrência configurável, cancelamento individual e retentativas.
    """

    def __init__(self, storage: Storage, core: SwiftDLCore, ui_notifier=None):
        self.storage = storage
        self.core = core
        self.ui_notifier = ui_notifier

        self.settings = self.storage.get_settings(DEFAULT_SETTINGS)
        self._lock = threading.Lock()
        self._cancel_events: Dict[str, threading.Event] = {}
        self._active_tasks: Dict[str, threading.Thread] = {}
        self._last_ui_emit: Dict[str, float] = {}
        self._shutdown = False

        # Recupera tarefas interrompidas em execuções anteriores
        self.storage.recover_interrupted_tasks()

        # Thread despachante da fila
        self._scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
        self._scheduler_thread.start()

    def update_settings(self, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.settings.update(new_settings)
            self.storage.save_settings(self.settings)
        return self.settings

    def _notify_ui(self, event_type: str, payload: Any, throttle_key: Optional[str] = None):
        if not self.ui_notifier:
            return
        if throttle_key:
            now = time.monotonic()
            last = self._last_ui_emit.get(throttle_key, 0.0)
            if (now - last) < 0.15:  # Throttling de 150ms para manter a UI leve
                return
            self._last_ui_emit[throttle_key] = now
        self.ui_notifier(event_type, payload)

    def enqueue_urls(
        self,
        raw_input: str,
        base_path: str,
        format_mode: str,
        folder_name: str = "",
        create_subfolder: bool = True,
        expand_playlists: bool = True
    ) -> Dict[str, Any]:
        """
        Processa a entrada de 1 vídeo, múltiplos links (um por linha) ou playlists.
        Retorna feedback imediato e expande playlists em background para não travar a UI.
        """
        lines = [line.strip() for line in (raw_input or "").splitlines() if line.strip()]
        if not lines:
            return {"added": 0, "invalid": ["Nenhum link informado."], "duplicates": 0}

        valid_urls = []
        invalid_urls = []
        duplicates = 0

        seen_in_batch = set()
        for line in lines:
            is_valid, cleaned_or_err = self.core.validate_url(line)
            if not is_valid:
                invalid_urls.append(f"{line} ({cleaned_or_err})")
                continue
            if cleaned_or_err in seen_in_batch:
                duplicates += 1
                continue
            seen_in_batch.add(cleaned_or_err)

            if self.storage.has_active_duplicate(cleaned_or_err, format_mode):
                duplicates += 1
                continue

            valid_urls.append(cleaned_or_err)

        added_count = 0
        playlists_to_expand = []

        for url in valid_urls:
            if expand_playlists and self.core.is_likely_playlist_url(url):
                playlists_to_expand.append(url)
            else:
                self._create_task_record(
                    url=url,
                    title=url,
                    origin_type="single",
                    playlist_title="",
                    base_path=base_path,
                    format_mode=format_mode,
                    folder_name=folder_name,
                    create_subfolder=create_subfolder
                )
                added_count += 1

        # Se houver playlists, expande em background sem bloquear a resposta da UI
        if playlists_to_expand:
            threading.Thread(
                target=self._expand_playlists_worker,
                args=(playlists_to_expand, base_path, format_mode, folder_name, create_subfolder),
                daemon=True
            ).start()

        self._notify_ui("queue_updated", self.get_full_state())
        return {
            "added": added_count,
            "playlists_processing": len(playlists_to_expand),
            "invalid": invalid_urls,
            "duplicates": duplicates
        }

    def _create_task_record(
        self,
        url: str,
        title: str,
        origin_type: str,
        playlist_title: str,
        base_path: str,
        format_mode: str,
        folder_name: str,
        create_subfolder: bool
    ) -> str:
        task_id = uuid.uuid4().hex[:12]
        item = {
            "id": task_id,
            "url": url,
            "title": title,
            "origin_type": origin_type,
            "playlist_title": playlist_title,
            "format_mode": format_mode,
            "base_path": base_path,
            "folder_name": folder_name,
            "create_subfolder": create_subfolder,
            "status": "Aguardando",
            "created_at": datetime.now().isoformat()
        }
        self.storage.add_queue_item(item)
        return task_id

    def _expand_playlists_worker(
        self,
        playlist_urls: List[str],
        base_path: str,
        format_mode: str,
        folder_name: str,
        create_subfolder: bool
    ):
        for pl_url in playlist_urls:
            try:
                self._notify_ui("toast", {
                    "type": "info",
                    "message": "Analisando playlist e identificando vídeos..."
                })
                info = self.core.extract_url_info(pl_url, expand_playlist=True)
                if info.get("type") == "playlist":
                    entries = info.get("items", [])
                    pl_title = info.get("playlist_title", "Playlist")
                    if not entries:
                        raise ValueError("A playlist está vazia, privada ou inacessível.")

                    added = 0
                    for entry in entries:
                        if not self.storage.has_active_duplicate(entry["url"], format_mode):
                            self._create_task_record(
                                url=entry["url"],
                                title=entry["title"],
                                origin_type="playlist",
                                playlist_title=pl_title,
                                base_path=base_path,
                                format_mode=format_mode,
                                folder_name=folder_name,
                                create_subfolder=create_subfolder
                            )
                            added += 1
                    self._notify_ui("toast", {
                        "type": "success",
                        "message": f"Playlist '{pl_title}': {added} vídeo(s) adicionado(s) à fila."
                    })
                else:
                    if not self.storage.has_active_duplicate(pl_url, format_mode):
                        self._create_task_record(
                            url=info.get("url", pl_url),
                            title=info.get("title", pl_url),
                            origin_type="single",
                            playlist_title="",
                            base_path=base_path,
                            format_mode=format_mode,
                            folder_name=folder_name,
                            create_subfolder=create_subfolder
                        )
            except Exception as e:
                err_data = self.core.classify_error(e, stage="Extração de Playlist")
                self.storage.log_failure({
                    "task_id": "",
                    "url": pl_url,
                    "title": "Playlist inacessível",
                    "origin_type": "playlist",
                    "playlist_title": "",
                    "format_mode": format_mode,
                    "base_path": base_path,
                    "folder_name": folder_name,
                    "create_subfolder": create_subfolder,
                    "failed_stage": "Extração de Playlist",
                    "user_message": err_data["user_message"],
                    "technical_details": err_data["technical_details"]
                })
                self._notify_ui("toast", {
                    "type": "error",
                    "message": f"Falha ao ler playlist: {err_data['user_message']}"
                })
            finally:
                self._notify_ui("queue_updated", self.get_full_state())

    def _scheduler_loop(self):
        """Loop contínuo que despacha itens 'Aguardando' respeitando o limite de concorrência."""
        while not self._shutdown:
            try:
                self._dispatch_pending()
            except Exception as e:
                print(f"Erro no scheduler: {e}")
            time.sleep(0.4)

    def _dispatch_pending(self):
        with self._lock:
            # Limpa referências de threads já finalizadas
            finished_ids = [tid for tid, th in self._active_tasks.items() if not th.is_alive()]
            for tid in finished_ids:
                self._active_tasks.pop(tid, None)
                self._cancel_events.pop(tid, None)

            max_conc = max(1, int(self.settings.get("max_concurrent", 2)))
            available_slots = max_conc - len(self._active_tasks)
            if available_slots <= 0:
                return

            all_items = self.storage.get_all_queue_items()
            # Ordena do mais antigo para o mais novo para execução FIFO
            waiting = [
                it for it in reversed(all_items)
                if it["status"] == "Aguardando" and it["id"] not in self._active_tasks
            ]

            for task in waiting[:available_slots]:
                task_id = task["id"]
                cancel_ev = threading.Event()
                self._cancel_events[task_id] = cancel_ev
                self.storage.update_queue_item(
                    task_id,
                    status="Preparando",
                    started_at=datetime.now().isoformat(),
                    error_message=""
                )
                worker = threading.Thread(
                    target=self._execute_task_worker,
                    args=(task_id, cancel_ev),
                    daemon=True
                )
                self._active_tasks[task_id] = worker
                worker.start()

        if waiting[:available_slots]:
            self._notify_ui("queue_updated", self.get_full_state())

    def _execute_task_worker(self, task_id: str, cancel_event: threading.Event):
        task = self.storage.get_queue_item(task_id)
        if not task:
            return

        max_retries = max(0, int(self.settings.get("auto_retry_count", 1)))
        overwrite = bool(self.settings.get("overwrite_existing", False))
        attempt = 0

        def progress_callback(prog_data: Dict[str, Any]):
            update_fields = {
                "status": prog_data.get("status", "Baixando"),
                "progress": prog_data.get("progress", 0.0),
                "speed": prog_data.get("speed", "-"),
                "eta": prog_data.get("eta", "-")
            }
            if "downloaded_bytes" in prog_data:
                update_fields["downloaded_bytes"] = prog_data["downloaded_bytes"]
            if "total_bytes" in prog_data:
                update_fields["total_bytes"] = prog_data["total_bytes"]
            if prog_data.get("title"):
                update_fields["title"] = prog_data["title"]

            self.storage.update_queue_item(task_id, **update_fields)
            item_snapshot = self.storage.get_queue_item(task_id)
            if item_snapshot:
                self._notify_ui("task_progress", item_snapshot, throttle_key=task_id)

        while attempt <= max_retries:
            if cancel_event.is_set():
                self.storage.update_queue_item(
                    task_id,
                    status="Cancelado",
                    speed="-",
                    eta="-",
                    finished_at=datetime.now().isoformat()
                )
                self._notify_ui("queue_updated", self.get_full_state())
                return

            try:
                result = self.core.download_task(
                    task=task,
                    cancel_event=cancel_event,
                    on_progress=progress_callback,
                    overwrite=overwrite
                )
                self.storage.update_queue_item(
                    task_id,
                    status="Concluído",
                    progress=100.0,
                    title=result.get("title") or task["title"],
                    output_path=result.get("output_path", ""),
                    speed="-",
                    eta="00:00",
                    finished_at=datetime.now().isoformat(),
                    error_message=""
                )
                self._notify_ui("queue_updated", self.get_full_state())
                return

            except DownloadCancelledError:
                self.storage.update_queue_item(
                    task_id,
                    status="Cancelado",
                    speed="-",
                    eta="-",
                    finished_at=datetime.now().isoformat()
                )
                self._notify_ui("queue_updated", self.get_full_state())
                return

            except Exception as e:
                cause = e.__cause__ or e
                classified = self.core.classify_error(cause)
                attempt += 1

                # Se for falha temporária de rede e ainda houver tentativas configuradas
                if classified["is_transient"] and attempt <= max_retries and not cancel_event.is_set():
                    self.storage.update_queue_item(
                        task_id,
                        retries=attempt,
                        status="Preparando",
                        error_message=f"Tentativa automática {attempt}/{max_retries}..."
                    )
                    self._notify_ui("queue_updated", self.get_full_state())
                    time.sleep(2.0 * attempt)
                    continue

                # Falha definitiva: atualiza item e salva obrigatoriamente no histórico persistente
                latest_task = self.storage.get_queue_item(task_id) or task
                self.storage.update_queue_item(
                    task_id,
                    status="Falhou",
                    speed="-",
                    eta="-",
                    error_message=classified["user_message"],
                    error_stage=classified["stage"],
                    finished_at=datetime.now().isoformat()
                )
                self.storage.log_failure({
                    "task_id": task_id,
                    "url": latest_task["url"],
                    "title": latest_task.get("title") or latest_task["url"],
                    "origin_type": latest_task.get("origin_type", "single"),
                    "playlist_title": latest_task.get("playlist_title", ""),
                    "format_mode": latest_task["format_mode"],
                    "base_path": latest_task["base_path"],
                    "folder_name": latest_task.get("folder_name", ""),
                    "create_subfolder": bool(latest_task.get("create_subfolder", True)),
                    "failed_stage": classified["stage"],
                    "user_message": classified["user_message"],
                    "technical_details": classified["technical_details"]
                })
                self._notify_ui("queue_updated", self.get_full_state())
                return

    def cancel_task(self, task_id: str) -> bool:
        """Cancela individualmente uma tarefa aguardando ou em andamento."""
        item = self.storage.get_queue_item(task_id)
        if not item:
            return False

        with self._lock:
            if item["status"] == "Aguardando" and task_id not in self._active_tasks:
                self.storage.update_queue_item(
                    task_id,
                    status="Cancelado",
                    speed="-",
                    eta="-",
                    finished_at=datetime.now().isoformat()
                )
            elif task_id in self._cancel_events:
                self._cancel_events[task_id].set()
                self.storage.update_queue_item(task_id, status="Cancelando", speed="-", eta="-")

        self._notify_ui("queue_updated", self.get_full_state())
        return True

    def remove_task(self, task_id: str) -> bool:
        """Remove um item da lista caso não esteja ativo."""
        item = self.storage.get_queue_item(task_id)
        if not item:
            return False
        if item["status"] in ("Preparando", "Baixando", "Processando", "Cancelando"):
            return False
        removed = self.storage.remove_queue_item(task_id)
        self._notify_ui("queue_updated", self.get_full_state())
        return removed

    def retry_task(self, task_id: Optional[str] = None, failure_id: Optional[int] = None) -> bool:
        """Permite tentar novamente a partir da fila ou do histórico de falhas."""
        if task_id:
            item = self.storage.get_queue_item(task_id)
            if not item:
                return False
            self.storage.update_queue_item(
                task_id,
                status="Aguardando",
                progress=0.0,
                speed="-",
                eta="-",
                error_message="",
                finished_at=None
            )
            self._notify_ui("queue_updated", self.get_full_state())
            return True

        if failure_id is not None:
            record = self.storage.get_failure_by_id(int(failure_id))
            if not record:
                return False
            # Verifica se a tarefa original ainda existe na fila
            existing = self.storage.get_queue_item(record.get("task_id", ""))
            if existing and existing["status"] in ("Falhou", "Cancelado"):
                self.storage.update_queue_item(
                    existing["id"],
                    status="Aguardando",
                    progress=0.0,
                    speed="-",
                    eta="-",
                    error_message=""
                )
            else:
                self._create_task_record(
                    url=record["url"],
                    title=record.get("title") or record["url"],
                    origin_type=record.get("origin_type") or "single",
                    playlist_title=record.get("playlist_title") or "",
                    base_path=record.get("base_path") or self.settings["default_path"],
                    format_mode=record.get("format_mode") or "video_audio",
                    folder_name=record.get("folder_name") or "",
                    create_subfolder=bool(record.get("create_subfolder", True))
                )
            self._notify_ui("queue_updated", self.get_full_state())
            return True

        return False

    def get_summary(self, items: List[Dict[str, Any]]) -> Dict[str, int]:
        summary = {
            "total": len(items),
            "waiting": 0,
            "active": 0,
            "completed": 0,
            "failed": 0,
            "canceled": 0
        }
        for it in items:
            st = it["status"]
            if st == "Aguardando":
                summary["waiting"] += 1
            elif st in ("Preparando", "Baixando", "Processando", "Cancelando"):
                summary["active"] += 1
            elif st == "Concluído":
                summary["completed"] += 1
            elif st == "Falhou":
                summary["failed"] += 1
            elif st == "Cancelado":
                summary["canceled"] += 1
        return summary

    def get_full_state(self) -> Dict[str, Any]:
        items = self.storage.get_all_queue_items()
        failures = self.storage.get_failed_history()
        return {
            "queue": items,
            "summary": self.get_summary(items),
            "failures": failures,
            "settings": self.settings,
            "ffmpeg": self.core.check_ffmpeg_availability()
        }

    def shutdown(self):
        self._shutdown = True


class Api:
    """Ponte exposta ao JavaScript do pywebview."""

    def __init__(self):
        self._window = None
        self.storage = Storage()
        self.core = SwiftDLCore()
        self.manager = QueueManager(self.storage, self.core, ui_notifier=self._emit_to_js)

    def set_window(self, window):
        self._window = window

    def _emit_to_js(self, event_type: str, payload: Any):
        if not self._window:
            return
        try:
            safe_json = json.dumps({"event": event_type, "data": payload})
            self._window.evaluate_js(f"window.onBackendEvent && window.onBackendEvent({safe_json});")
        except Exception as e:
            print(f"Aviso ao atualizar UI: {e}")

    def get_initial_state(self) -> Dict[str, Any]:
        return self.manager.get_full_state()

    def select_folder(self) -> Optional[str]:
        if not self._window:
            return None
        try:
            result = self._window.create_file_dialog(webview.FOLDER_DIALOG)
            if result and len(result) > 0:
                selected = result[0]
                self.manager.update_settings({"default_path": selected})
                return selected
        except Exception as e:
            print(f"Erro ao selecionar pasta: {e}")
        return None

    def add_links(
        self,
        raw_urls: str,
        base_path: str,
        format_mode: str,
        folder_name: str = "",
        create_subfolder: bool = True,
        expand_playlists: bool = True
    ) -> Dict[str, Any]:
        if not base_path:
            base_path = self.manager.settings.get("default_path", "")
        self.manager.update_settings({
            "default_path": base_path,
            "default_format": format_mode,
            "create_subfolder": create_subfolder
        })
        return self.manager.enqueue_urls(
            raw_input=raw_urls,
            base_path=base_path,
            format_mode=format_mode,
            folder_name=folder_name,
            create_subfolder=create_subfolder,
            expand_playlists=expand_playlists
        )

    def cancel_item(self, task_id: str) -> bool:
        return self.manager.cancel_item(task_id) if hasattr(self.manager, 'cancel_item') else self.manager.cancel_task(task_id)

    def remove_item(self, task_id: str) -> bool:
        return self.manager.remove_task(task_id)

    def clear_finished(self) -> Dict[str, Any]:
        self.storage.clear_finished_queue_items()
        return self.manager.get_full_state()

    def retry_download(self, task_id: Optional[str] = None, failure_id: Optional[int] = None) -> bool:
        return self.manager.retry_task(task_id=task_id, failure_id=failure_id)

    def delete_failure(self, failure_id: int) -> Dict[str, Any]:
        self.storage.delete_failure_record(int(failure_id))
        return self.manager.get_full_state()

    def clear_all_failures(self) -> Dict[str, Any]:
        self.storage.clear_all_failures()
        return self.manager.get_full_state()

    def export_failures(self) -> Dict[str, Any]:
        failures = self.storage.get_failed_history()
        if not failures:
            return {"success": False, "message": "Não há registros de falha para exportar."}
        if not self._window:
            return {"success": False, "message": "Janela indisponível."}

        try:
            save_path = self._window.create_file_dialog(
                webview.SAVE_DIALOG,
                save_filename=f"swiftdl_falhas_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
                file_types=("Arquivo CSV (*.csv)", "Arquivo de Texto (*.txt)")
            )
            if not save_path:
                return {"success": False, "message": "Exportação cancelada."}

            target_file = save_path[0] if isinstance(save_path, (list, tuple)) else save_path
            with open(target_file, mode="w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f, delimiter=";")
                writer.writerow(["ID", "Data/Hora", "Título", "URL", "Origem", "Etapa", "Erro", "Detalhes Técnicos"])
                for item in failures:
                    writer.writerow([
                        item["id"],
                        item["failed_at"],
                        item["title"],
                        item["url"],
                        item["origin_type"],
                        item["failed_stage"],
                        item["user_message"],
                        item["technical_details"]
                    ])
            return {"success": True, "path": target_file}
        except Exception as e:
            return {"success": False, "message": str(e)}

    def open_folder(self, path: str) -> bool:
        if not path:
            return False
        target = os.path.dirname(path) if os.path.isfile(path) else path
        if not os.path.exists(target):
            return False
        try:
            if os.name == "nt":
                os.startfile(target)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", target])
            else:
                subprocess.Popen(["xdg-open", target])
            return True
        except Exception:
            return False

    def save_settings(self, new_settings: Dict[str, Any]) -> Dict[str, Any]:
        updated = self.manager.update_settings(new_settings)
        return updated


def get_resource_path(relative_path: str) -> str:
    try:
        base_path = sys._MEIPASS
    except AttributeError:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)


if __name__ == "__main__":
    api = Api()

    html_path = get_resource_path(os.path.join("web", "index.html"))
    if not os.path.exists(html_path):
        html_path = get_resource_path("index.html")

    icon_path = get_resource_path(os.path.join("web", "favicon.ico"))
    if not os.path.exists(icon_path):
        icon_path = get_resource_path("favicon.ico")

    window = webview.create_window(
        "SwiftDL",
        url=html_path,
        js_api=api,
        width=980,
        height=740,
        resizable=True,
        min_size=(760, 580),
        background_color="#121212"
    )

    api.set_window(window)
    webview.start(debug=False, icon=icon_path if os.path.exists(icon_path) else None)