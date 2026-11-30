# 🚀 SwiftDL – Downloader de Mídia Moderno

![GitHub repo size](https://img.shields.io/github/repo-size/ArthurFelipe27/swiftdl?style=for-the-badge)
![GitHub language count](https://img.shields.io/github/languages/count/ArthurFelipe27/swiftdl?style=for-the-badge)
![GitHub last commit](https://img.shields.io/github/last-commit/ArthurFelipe27/swiftdl?style=for-the-badge)
![License](https://img.shields.io/github/license/ArthurFelipe27/swiftdl?style=for-the-badge)

> **SwiftDL** é uma aplicação desktop moderna para **download de vídeos, áudios e playlists** de diversas plataformas como **YouTube, TikTok, Instagram** e muitas outras. Construída com **Python no backend**, **SQLite para persistência local** e **tecnologias web no frontend**, oferece fila dinâmica, controle individual de tarefas, alto desempenho e uma interface minimalista.

---

## ✨ Funcionalidades Principais

* 🎭 **Interface Minimalista e Responsiva**  
  Interface desktop nativa com alternância entre **Modo Escuro e Modo Claro** (com preferência salva), organização por abas (*Fila, Falhas e Configurações*) e resumo em tempo real.

* 📋 **Fila Dinâmica de Downloads**  
  * **Vídeo único, playlists completas ou múltiplos links** (um por linha).
  * Adicione novos links a qualquer momento **sem interromper** downloads em andamento.
  * **Cancelamento individual** de qualquer item (aguardando ou em execução), com limpeza automática de arquivos temporários (`.part` / `.ytdl`).
  * **Concorrência controlada** (limite configurável de downloads simultâneos) e retentativa automática em falhas temporárias de rede.

* 📺 **Múltiplos Formatos de Download**
  * 🎬 Vídeo Completo (MP4) — Melhor qualidade de vídeo e áudio combinados via FFmpeg.
  * 🎵 Apenas Áudio (MP3 192kbps) — Extração e conversão automática.
  * 🎞️ Apenas Vídeo (MP4) — Stream de vídeo sem áudio.

* 💾 **Persistência e Recuperação de Falhas (SQLite)**  
  * Recuperação automática de tarefas pendentes após reinicialização do aplicativo.
  * **Painel de Falhas Registradas:** nenhum link com erro desaparece silenciosamente; é possível consultar o motivo, copiar a URL, tentar novamente ou **exportar o relatório em CSV**.

* 📁 **Organização Automática e Segurança**  
  Criação automática de subpastas por nome personalizado ou título de playlist, com validação rigorosa de URLs e sanitização contra *Path Traversal*.

* 🚀 **Alta Performance**  
  Inicialização rápida com *Lazy Loading* do `yt-dlp`, *throttling* de eventos para manter a interface fluida e verificação com cache dos binários `FFmpeg` e `FFprobe`.

---

## 🆕 Melhorias da Nova Versão

* Redesign completo da interface para um layout mais limpo e remoção do botão de tela cheia.
* Implementação do gerenciador de fila dinâmica (`QueueManager`) com suporte a playlists e múltiplos links independentes.
* Persistência local em **SQLite** (`storage.py`) para fila, configurações e histórico de falhas.
* Isolamento thread-safe no `swiftdl_core.py` (sem estado global compartilhado), uso de `postprocessor_hooks` e remoção de `User-Agent` fixo para evitar bloqueios HTTP 403 no YouTube.
* Adição de suíte de testes automatizados (`tests.py`) cobrindo validação, concorrência, cancelamento e persistência.

---

## 💻 Pré-requisitos

Antes de iniciar, certifique-se de ter:

* 🐍 **Python 3.10 ou superior**
* 🎞️ **FFmpeg e FFprobe** instalados (ou na raiz do projeto)
* 💻 Sistema operacional **Windows, Linux ou macOS**

---

## 🚀 Tecnologias Utilizadas

### 🧩 Backend

* 🐍 **Python 3.12+**
* ⬇️ **yt-dlp** — Motor de extração e download
* 🎞️ **FFmpeg / FFprobe** — Análise de metadados, mesclagem (*muxing*) e conversão de mídia
* 🗄️ **SQLite3** — Persistência local da fila, configurações e histórico de falhas
* 🪟 **PyWebView** — Interface desktop e ponte segura Python ↔ JavaScript

### 🎨 Frontend

* 🧱 **HTML5**
* 💅 **CSS3** (Variáveis nativas para Dark/Light Mode)
* ⚡ **JavaScript (Vanilla)**

---

## 📁 Estrutura do Projeto

```text
SwiftDL/
├── main.py               # Gerenciador de fila (QueueManager), concorrência e API PyWebView
├── swiftdl_core.py       # Motor de download isolado, validação e integração FFmpeg/FFprobe
├── storage.py            # Camada de persistência local em SQLite
├── tests.py              # Suíte de testes automatizados (unittest)
├── requirements.txt      # Dependências Python do projeto
├── ffmpeg.exe            # Binário FFmpeg (Windows)
├── ffprobe.exe           # Binário FFprobe (Windows)
└── web/
    ├── index.html        # Interface consolidada (HTML, CSS e JS)
    ├── favicon.ico       # Ícone da aplicação
    └── SwiftDL.png       # Logotipo

```

---

## ⚙️ Como Usar

1️⃣ **Adicione os Links**

Cole 1 link de vídeo, o link de uma playlist ou vários links (um por linha) no campo principal.

2️⃣ **Escolha o Destino e Formato**

Selecione a pasta de destino, o formato desejado (**MP4**, **MP3** ou **Apenas Vídeo**) e, se quiser, um nome de subpasta/prefixo.

3️⃣ **Adicionar à Fila**

Clique em **“+ Adicionar à Fila”**. O processamento inicia automaticamente e você pode continuar adicionando novos links enquanto outros são baixados.

4️⃣ **Acompanhe ou Gerencie**

* Monitore porcentagem, velocidade e tempo restante (ETA) individualmente.
* Cancele itens específicos sem afetar o restante da fila.
* Consulte a aba **Falhas** para tentar novamente ou exportar links que apresentaram erro.

---

## 🚀 Como Executar (Versão Desktop)

1. Faça o download da [Release mais recente](https://www.google.com/search?q=https://github.com/ArthurFelipe27/SwiftDL/releases/latest).
2. Extraia o conteúdo para uma pasta.
3. Execute o arquivo `SwiftDL.exe`.
* *O pacote já inclui o FFmpeg, FFprobe e as dependências necessárias para rodar no Windows.*



---

## ⚙️ Instalação e Execução (Desenvolvimento)

### 1️⃣ Pré-requisitos

* Python 3.10+
* FFmpeg e FFprobe

### 2️⃣ Configuração do FFmpeg

1. Baixe o FFmpeg (Essentials ou Full).
2. Extraia os arquivos.
3. Copie `ffmpeg.exe` e `ffprobe.exe` da pasta `bin`.
4. Cole ambos na raiz do projeto (mesma pasta do `main.py`).

### 3️⃣ Instale as dependências

```bash
pip install -r requirements.txt

```

> 💡 **Dica:** Para evitar bloqueios do YouTube, mantenha o `yt-dlp` sempre atualizado com `pip install -U yt-dlp`.

### 4️⃣ Execute a aplicação

```bash
python main.py

```

---

## 🧪 Testes Automatizados

Para executar a suíte de testes unitários, de concorrência, cancelamento individual e persistência:

```bash
python -m unittest tests.py -v

```

---

## 📦 Criando um Executável (.exe)

Para gerar um executável standalone no Windows utilizando **PyInstaller**:

```bash
pip install pyinstaller
pyinstaller --noconfirm --onedir --windowed --icon "web/favicon.ico" --add-data "web/index.html;web/" --add-data "web/favicon.ico;web/" --add-data "web/SwiftDL.png;web/" --add-binary "ffmpeg.exe;." --add-binary "ffprobe.exe;." main.py

```

Os arquivos finais prontos para distribuição serão gerados dentro da pasta `dist/`.

---

## 📸 Demonstração

### Interface Principal

---

## 🤝 Contribuição

Contribuições são bem-vindas!

1. Faça um **Fork** do projeto
2. Crie uma branch para sua feature
```bash
git checkout -b feature/MinhaFeature

```


3. Faça o commit
```bash
git commit -m "feat: adiciona MinhaFeature"

```


4. Faça o push
```bash
git push origin feature/MinhaFeature

```


5. Abra um **Pull Request**

---

## 🧑‍💻 Autor

**Arthur Felipe**

🌐 GitHub: https://github.com/ArthurFelipe27

---

## 📝 Licença

Este projeto está licenciado sob a **Licença MIT**.

---

> *"A simplicidade é o último grau de sofisticação."* — **Leonardo da Vinci**



