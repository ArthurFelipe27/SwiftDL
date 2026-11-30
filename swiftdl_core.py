import os
import re
import sys
import glob
import shutil
import subprocess
import threading
from urllib.parse import urlparse
from typing import Callable, Dict, Any, List, Optional, Tuple


class DownloadCancelledError(Exception):
    """Exceção dedicada para cancelamento individual pelo usuário."""
    pass


class SwiftDLCore:
    """
    Motor de extração, download e pós-processamento com FFmpeg/FFprobe.
    Thread-safe: não armazena estado mutável global entre downloads concorrentes.
    """

    def __init__(self):
        self._ffmpeg_cache: Optional[Dict[str, Any]] = None

    @staticmethod
    def get_base_dir() -> str:
        """Retorna o diretório base tanto em execução normal quanto empacotado (PyInstaller)."""
        try:
            return sys._MEIPASS
        except AttributeError:
            return os.path.abspath(".")

    def check_ffmpeg_availability(self, force_recheck: bool = False) -> Dict[str, Any]:
        """
        Verifica a presença e integridade do FFmpeg e FFprobe sem repetir
        chamadas caras de subprocesso desnecessariamente.
        """
        if self._ffmpeg_cache is not None and not force_recheck:
            return self._ffmpeg_cache

        base_dir = self.get_base_dir()
        cwd_dir = os.path.abspath(".")

        exe_suffix = ".exe" if os.name == "nt" else ""
        ffmpeg_name = f"ffmpeg{exe_suffix}"
        ffprobe_name = f"ffprobe{exe_suffix}"

        ffmpeg_path = None
        ffprobe_path = None

        for candidate_dir in [cwd_dir, base_dir]:
            f_path = os.path.join(candidate_dir, ffmpeg_name)
            p_path = os.path.join(candidate_dir, ffprobe_name)
            if os.path.isfile(f_path) and not ffmpeg_path:
                ffmpeg_path = f_path
            if os.path.isfile(p_path) and not ffprobe_path:
                ffprobe_path = p_path

        if not ffmpeg_path:
            ffmpeg_path = shutil.which("ffmpeg")
        if not ffprobe_path:
            ffprobe_path = shutil.which("ffprobe")

        status = {
            "available": bool(ffmpeg_path and ffprobe_path),
            "ffmpeg_path": ffmpeg_path,
            "ffprobe_path": ffprobe_path,
            "ffmpeg_dir": os.path.dirname(ffmpeg_path) if ffmpeg_path else None,
            "version": "Não identificado",
            "error": ""
        }

        if status["available"]:
            try:
                creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                proc = subprocess.run(
                    [ffmpeg_path, "-version"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=5,
                    creationflags=creation_flags
                )
                if proc.returncode == 0 and proc.stdout:
                    first_line = proc.stdout.splitlines()[0]
                    status["version"] = first_line.strip()
                else:
                    status["available"] = False
                    status["error"] = "O executável do FFmpeg retornou código de erro."
            except Exception as e:
                status["available"] = False
                status["error"] = f"Erro ao validar FFmpeg: {e}"
        else:
            missing = []
            if not ffmpeg_path:
                missing.append("ffmpeg")
            if not ffprobe_path:
                missing.append("ffprobe")
            status["error"] = f"Ferramentas ausentes: {', '.join(missing)}"

        self._ffmpeg_cache = status
        return status

    @staticmethod
    def validate_url(url: str) -> Tuple[bool, str]:
        """Valida protocolo e formato de URL de forma segura."""
        if not url or not isinstance(url, str):
            return False, "URL vazia."
        clean = url.strip()
        if any(c in clean for c in [' ', '\n', '\r', '\t', ';', '|', '`', '$']):
            return False, "A URL contém caracteres inválidos ou não permitidos."
        try:
            parsed = urlparse(clean)
            if parsed.scheme not in ("http", "https"):
                return False, "Apenas protocolos HTTP e HTTPS são permitidos."
            if not parsed.netloc or "." not in parsed.netloc:
                return False, "Domínio inválido na URL."
            return True, clean
        except Exception:
            return False, "Formato de URL malformado."

    @staticmethod
    def is_likely_playlist_url(url: str) -> bool:
        """Detecta se a URL aponta para uma playlist Pura (e não um vídeo com parâmetro list)."""
        parsed = urlparse(url)
        query = parsed.query.lower()
        path = parsed.path.lower()
        # Se for /playlist?list=... é certeza de playlist
        if "/playlist" in path or "/sets/" in path:
            return True
        # Se tiver list= mas NÃO tiver v= (ou seja, não é um vídeo específico), trata como playlist
        if "list=" in query and "v=" not in query:
            return True
        return False

    @staticmethod
    def sanitize_name(name: str) -> str:
        """Sanitiza nomes de pastas/arquivos contra Path Traversal e caracteres inválidos no SO."""
        if not name:
            return ""
        cleaned = re.sub(r'[\\/*?:"<>|\r\n\t]', "", str(name)).strip()
        cleaned = cleaned.replace("..", "")
        cleaned = cleaned.strip(". ")
        return cleaned[:120]

    @staticmethod
    def classify_error(exc: Exception, stage: str = "Download") -> Dict[str, Any]:
        """
        Traduz erros técnicos do yt-dlp/FFmpeg em mensagens claras para o usuário
        e preserva o motivo real para fácil diagnóstico.
        """
        # Remove códigos ANSI de cor que o yt-dlp coloca nas mensagens de erro
        raw = re.sub(r'\x1b\[[0-9;]*m', '', str(exc)).strip()
        low = raw.lower()

        is_transient = False
        user_msg = f"Falha no download ({raw[:140]})"

        if "sign in to confirm you’re not a bot" in low or "not a bot" in low:
            user_msg = "O YouTube bloqueou temporariamente a requisição (proteção anti-bot)."
        elif "private video" in low or "sign in" in low or "members-only" in low or "login" in low or "age" in low:
            user_msg = "Conteúdo privado, exclusivo para membros ou com restrição de idade."
        elif "video unavailable" in low or "not available" in low or "has been removed" in low or "404" in low:
            user_msg = "Vídeo indisponível, removido ou bloqueado na sua região."
        elif "copyright" in low:
            user_msg = "Vídeo bloqueado por direitos autorais."
        elif "403" in low or "forbidden" in low:
            user_msg = "Acesso negado pelo servidor (HTTP 403). Atualize o yt-dlp (pip install -U yt-dlp)."
            is_transient = True
        elif "unsupported url" in low:
            user_msg = "Este link não é suportado pelo extrator."
        elif "ffmpeg" in low or "ffprobe" in low or "postprocessing" in low or stage == "Processamento":
            user_msg = f"Falha durante a conversão no FFmpeg: {raw[:100]}"
        elif any(k in low for k in ["timed out", "timeout", "connection", "network", "reset", "503", "502", "429", "temporary"]):
            user_msg = "Falha de conexão ou tempo limite esgotado."
            is_transient = True

        return {
            "user_message": user_msg,
            "technical_details": raw,
            "is_transient": is_transient,
            "stage": stage
        }

    def extract_url_info(self, url: str, expand_playlist: bool = True) -> Dict[str, Any]:
        """
        Inspeciona a URL de forma rápida (extract_flat para playlists) para identificar
        se é um vídeo único ou uma playlist, retornando os itens individuais.
        """
        import yt_dlp

        opts = {
            "extract_flat": "in_playlist" if expand_playlist else False,
            "skip_download": True,
            "quiet": True,
            "no_warnings": True,
            "nocheckcertificate": True,
            "ignoreerrors": True,  # Evita que 1 vídeo privado na playlist aborte toda a leitura da playlist
            "noplaylist": not expand_playlist,
        }

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if not info:
            raise ValueError("Não foi possível obter metadados para a URL informada.")

        if info.get("_type") in ("playlist", "multi_video") or "entries" in info:
            playlist_title = info.get("title") or "Playlist"
            raw_entries = list(info.get("entries") or [])
            items = []
            for idx, entry in enumerate(raw_entries, start=1):
                if not entry:
                    continue
                entry_title = entry.get("title") or ""
                if entry_title in ("[Private video]", "[Deleted video]"):
                    continue
                entry_url = entry.get("url") or entry.get("webpage_url")
                if entry_url and not entry_url.startswith("http"):
                    if entry.get("ie_key", "").lower() == "youtube" or len(entry_url) == 11:
                        entry_url = f"https://www.youtube.com/watch?v={entry_url}"
                if not entry_url:
                    continue
                items.append({
                    "url": entry_url,
                    "title": entry_title or f"Item #{idx} - {playlist_title}",
                    "playlist_index": idx
                })

            return {
                "type": "playlist",
                "playlist_title": playlist_title,
                "items": items
            }

        return {
            "type": "single",
            "title": info.get("title") or url,
            "url": info.get("webpage_url") or url
        }

    def download_task(
        self,
        task: Dict[str, Any],
        cancel_event: threading.Event,
        on_progress: Callable[[Dict[str, Any]], None],
        overwrite: bool = False
    ) -> Dict[str, Any]:
        """
        Executa o download de um único item da fila de maneira isolada.
        Respeita cancel_event em tempo real e limpa arquivos parciais se cancelado.
        """
        import yt_dlp

        if cancel_event.is_set():
            raise DownloadCancelledError("Cancelado antes de iniciar.")

        url = task["url"]
        base_path = task["base_path"]
        folder_name = self.sanitize_name(task.get("folder_name", ""))
        create_subfolder = bool(task.get("create_subfolder", True))
        format_mode = task.get("format_mode", "video_audio")
        playlist_title = self.sanitize_name(task.get("playlist_title", ""))

        ffmpeg_info = self.check_ffmpeg_availability()
        needs_ffmpeg = format_mode in ("audio_only", "video_audio")
        if needs_ffmpeg and not ffmpeg_info["available"]:
            raise RuntimeError(
                f"FFmpeg/FFprobe não encontrados ({ffmpeg_info['error']}). "
                "Verifique se os binários estão na pasta do aplicativo."
            )

        target_dir = base_path
        if create_subfolder:
            if folder_name:
                target_dir = os.path.join(base_path, folder_name)
            elif playlist_title:
                target_dir = os.path.join(base_path, playlist_title)

        os.makedirs(target_dir, exist_ok=True)

        prefix = f"{folder_name}_" if (folder_name and not create_subfolder) else ""
        outtmpl = os.path.join(target_dir, f"{prefix}%(title).150B [%(id)s].%(ext)s")

        current_stage = "Preparando"
        tracked_files: List[str] = []
        final_filepath: Optional[str] = None

        def _progress_hook(d: Dict[str, Any]):
            nonlocal current_stage, final_filepath
            if cancel_event.is_set():
                raise DownloadCancelledError("Download cancelado pelo usuário.")

            filename = d.get("filename")
            if filename and filename not in tracked_files:
                tracked_files.append(filename)
            if d.get("info_dict", {}).get("_filename"):
                fn = d["info_dict"]["_filename"]
                if fn not in tracked_files:
                    tracked_files.append(fn)

            status = d.get("status")
            if status == "downloading":
                current_stage = "Baixando"
                dl_bytes = d.get("downloaded_bytes", 0) or 0
                tot_bytes = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                percent = (dl_bytes / tot_bytes * 100.0) if tot_bytes > 0 else 0.0
                speed = re.sub(r'\x1b\[[0-9;]*m', '', str(d.get("_speed_str", "-") or "-")).strip()
                eta = re.sub(r'\x1b\[[0-9;]*m', '', str(d.get("_eta_str", "-") or "-")).strip()
                info_title = d.get("info_dict", {}).get("title")

                on_progress({
                    "status": "Baixando",
                    "progress": round(min(percent, 99.9), 1),
                    "downloaded_bytes": dl_bytes,
                    "total_bytes": tot_bytes,
                    "speed": speed,
                    "eta": eta,
                    "title": info_title
                })
            elif status == "finished":
                final_filepath = filename or final_filepath
                on_progress({
                    "status": "Processando" if needs_ffmpeg else "Baixando",
                    "progress": 100.0,
                    "speed": "-",
                    "eta": "00:00"
                })

        def _postprocessor_hook(d: Dict[str, Any]):
            nonlocal current_stage, final_filepath
            if cancel_event.is_set():
                raise DownloadCancelledError("Cancelado durante o pós-processamento.")

            status = d.get("status")
            if status == "started":
                current_stage = "Processamento"
                on_progress({
                    "status": "Processando",
                    "progress": 100.0,
                    "speed": "FFmpeg",
                    "eta": "Processando..."
                })
            elif status == "finished":
                filepath = d.get("info_dict", {}).get("filepath")
                if filepath:
                    final_filepath = filepath
                    if filepath not in tracked_files:
                        tracked_files.append(filepath)

        # IMPORTANTE: Não passamos user_agent customizado para permitir que o yt-dlp
        # negocie automaticamente os clientes internos (Android/iOS/Web) contra bloqueios 403.
        ydl_opts: Dict[str, Any] = {
            "outtmpl": outtmpl,
            "noplaylist": True,
            "progress_hooks": [_progress_hook],
            "postprocessor_hooks": [_postprocessor_hook],
            "postprocessors": [],
            "quiet": True,
            "no_warnings": True,
            "nocheckcertificate": True,
            "ignoreerrors": False,
            "overwrites": overwrite,
            "continuedl": True,
            "nopart": False,
            "retries": 3,
            "fragment_retries": 3,
            " windowsfilenames": True,  # Evita erros de caracteres especiais no Windows
        }

        if ffmpeg_info.get("ffmpeg_dir"):
            ydl_opts["ffmpeg_location"] = ffmpeg_info["ffmpeg_dir"]

        if format_mode == "audio_only":
            ydl_opts["format"] = "bestaudio/best"
            ydl_opts["postprocessors"].append({
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            })
        elif format_mode == "video_only":
            ydl_opts["format"] = "bestvideo[ext=mp4]/bestvideo/best"
        else:
            # Baixa o melhor vídeo + áudio disponíveis e garante saída em MP4
            ydl_opts["format"] = "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4] / bv*+ba/b"
            ydl_opts["merge_output_format"] = "mp4"

        try:
            on_progress({"status": "Preparando", "progress": 0.0, "speed": "-", "eta": "-"})
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if not info:
                    raise RuntimeError("Nenhum dado retornado pelo extrator.")

                title = info.get("title") or task.get("title") or url
                video_id = info.get("id") or ""
                prepared_name = ydl.prepare_filename(info)

                if format_mode == "audio_only":
                    base_no_ext = os.path.splitext(prepared_name)[0]
                    expected_file = f"{base_no_ext}.mp3"
                elif format_mode == "video_audio":
                    base_no_ext = os.path.splitext(prepared_name)[0]
                    expected_file = f"{base_no_ext}.mp4" if not os.path.exists(prepared_name) else prepared_name
                else:
                    expected_file = prepared_name

                output_file = final_filepath if (final_filepath and os.path.exists(final_filepath)) else expected_file

                # Fallback seguro procurando pelo ID do vídeo no diretório de destino
                if not output_file or not os.path.exists(output_file):
                    if video_id:
                        id_matches = [
                            f for f in glob.glob(os.path.join(glob.escape(target_dir), f"*{glob.escape(video_id)}*"))
                            if not f.endswith((".part", ".ytdl", ".temp"))
                        ]
                        if id_matches:
                            output_file = max(id_matches, key=os.path.getmtime)

                if not output_file or not os.path.exists(output_file):
                    raise RuntimeError("O arquivo final não foi encontrado após o término do processo.")

                file_size = os.path.getsize(output_file)
                if file_size <= 0:
                    raise RuntimeError("O arquivo gerado está vazio (0 bytes).")

                return {
                    "success": True,
                    "title": title,
                    "output_path": output_file,
                    "file_size": file_size
                }

        except DownloadCancelledError:
            self._cleanup_partial_files(tracked_files)
            raise
        except Exception as e:
            if cancel_event.is_set() or "cancelado" in str(e).lower():
                self._cleanup_partial_files(tracked_files)
                raise DownloadCancelledError("Cancelado pelo usuário.")
            err_info = self.classify_error(e, stage=current_stage)
            raise RuntimeError(err_info["user_message"]) from e

    @staticmethod
    def _cleanup_partial_files(tracked_files: List[str]) -> None:
        """Remove com segurança apenas arquivos temporários/incompletos (.part, .ytdl, .temp)."""
        for fpath in tracked_files:
            if not fpath:
                continue
            base = os.path.splitext(fpath)[0]
            candidates = [
                f"{fpath}.part",
                f"{fpath}.ytdl",
                f"{base}.part",
                f"{base}.ytdl",
                f"{base}.temp.mp4",
                f"{base}.f*.mp4.part",
                f"{base}.f*.m4a.part",
                f"{base}.f*.webm.part",
            ]
            for pattern in candidates:
                for match in glob.glob(pattern):
                    try:
                        if os.path.isfile(match):
                            os.remove(match)
                    except OSError:
                        pass