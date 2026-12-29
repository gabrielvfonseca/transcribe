# Transcribe

App local para transformar o áudio de um vídeo (podcast) em legendas — e exportar um ficheiro que o After Effects abre com as legendas **já editáveis**.

Tudo corre no seu Mac. Nenhum vídeo é enviado para a internet.

## O que a app faz

- Recebe um vídeo em qualquer formato (MP4, MOV, MKV, AVI, etc.)
- Extrai o áudio com o FFmpeg
- Transcreve em **português de Portugal** com o modelo **faster-whisper** (a correr localmente)
- Gera:
  - **`.jsx` para After Effects** (cria uma composição com uma camada de texto por legenda, editável)
  - **`.srt`** (legenda padrão)
  - **`.vtt`** (web)
  - **`.txt`** (texto completo)

## Requisitos (Mac)

- macOS
- **Python 3.10+** (no seu Mac já existe `python3`)
- **FFmpeg** (já encontrado no seu sistema em `/opt/homebrew/Cellar/ffmpeg/9.0.1/bin/ffmpeg`; se precisar instalar: `brew install ffmpeg`)

> Na primeira vez que usar um modelo, o faster-whisper baixa o modelo pela internet. Depois disso, fica tudo local.

## Como instalar (uma vez)

Abra o Terminal na pasta do projeto e rode:

```bash
cd /Users/gabrielfonseca/Desktop/transcribe
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## Como usar

### Forma fácil (recomendada)
- Dê duplo clique em **Transcribe.app** (no Ambiente de Trabalho) ou em **scripts/transcribe.command** (na pasta do projeto).
- Na primeira utilização, a app prepara o ambiente automaticamente.

### Forma manual (Terminal)
```bash
cd /Users/gabrielfonseca/Desktop/transcribe
source .venv/bin/activate
python app.py
```

Depois abra: **http://127.0.0.1:8787**

1. Arraste o vídeo.
2. Clique em **"Criar legendas"**.
3. Quando terminar, descarregue o ficheiro **After Effects (.jsx)**.

## Como abrir no After Effects

1. Abra o After Effects
2. Menu **File > Scripts > Run Script File...**
3. Selecione o ficheiro `.jsx` descarregado
4. O After Effects vai criar uma composição com as legendas como camadas de texto (editáveis)

## Configuração (fixa)

- Idioma: **Português de Portugal (padrão, sempre)**
- Modelo: **small** (equilíbrio velocidade/qualidade para este iMac Pro 2017)
- Filtro de silêncio/ruído (VAD): **ligado**

## Dicas para melhorar o resultado

- Use um áudio o mais limpo possível (menos eco/ruído de fundo).
- Para podcasts longos, deixe o Mac livre enquanto transcreve (é normal demorar).
- Se algum trecho falhar em áudio difícil, volte a tentar (a app já faz uma nova tentativa automática quando não deteta fala).

## Estrutura do projeto

```text
transcribe/
  app.py            # servidor local + API
  transcribe.py     # transcrição (faster-whisper) + exportações (SRT/VTT/TXT/JSX)
  static/
    index.html      # interface
    styles.css
    app.js
  requirements.txt
  README.md
```

## Observações

- O app usa `faster-whisper` com `vad_filter` para reduzir alucinações em silêncio/música.
- O processamento é local (CPU). Em vídeos longos, pode levar alguns minutos.
- Os arquivos gerados ficam salvos em `jobs/<id>/`.
