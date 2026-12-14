# Local Office

Private AI for the office, as a desktop app for macOS, Windows and Linux. Drop in paper scans, PDFs, photos and Office files, then ask questions and get answers that cite the exact page. A built-in wiki (your "second brain") compiles what your documents say about companies, people and deadlines, and the Desk lets you write documents, spreadsheets and presentations with the assistant. Everything runs on your computer, and no file leaves it.

![Ask your documents](docs/screenshots/ask.png)

## Features

- **Documents:** drag & drop PDFs, scans, photos (JPG, PNG, HEIC), TIFF, Word, Excel, PowerPoint and text. Digital PDFs use their text layer; scans and photos go through OCR. Tables are kept.
- **Folders:** connect local or shared folders; they stay in sync, strictly read-only.
- **Skills:** folders with a `SKILL.md` ([Agent Skills format](https://docs.claude.com/en/docs/agents-and-tools/agent-skills/overview)) that teach the assistant an office task: deadline reports, invoice tables, Word reports, supplier checks. Ask normally and the right skill is picked, or type `/` to choose one. Skills read documents and the wiki and can create Word, Excel or Markdown files; they never send email, delete anything or run scripts. Create your own in the app or import a `SKILL.md` / `.zip`.
- **Connected services:** connect remote [MCP](https://modelcontextprotocol.io) servers (mail, calendar, CRM, tickets…) in Settings, with an optional access token. The assistant uses them in plain questions and in skills, and cites their results. This is the one feature that sends data off the computer, so it's opt-in: only tools the server marks read-only start on, and you switch on any tool that sends, creates or deletes. Two public services that need no account are one click away: web search (Exa) and Microsoft Office help (Microsoft Learn).
- **Desk:** write documents, spreadsheets and presentations in the app, with the assistant next to the file. Start a new file, open a Word, Excel, PowerPoint, CSV or text file (the Desk works on a copy), or continue from a library document or a file a skill created. Ask for a change ("make the payment terms more formal", "make a table of the invoices in my documents") and it appears in the file, with one click to undo it. Spreadsheets compute formulas; files download as Word, Excel, PowerPoint, Markdown or CSV.
- **Ask:** answers cite the page they come from; click a citation to open the page. Conversations are saved and can be reopened.
- **Wiki:** pages for organizations, people and projects, built from the documents. Every fact links to its source page. Conflicting values (e.g. two VAT numbers) and likely duplicates go to a review list. Exports to Obsidian.
- **Images:** describe photos, read charts, extract tables.
- **Models for your computer:** the app picks the best models for the computer's memory. You can switch any of them in Settings, including any GGUF model from Hugging Face. Each model is tested before it's switched on.
- **Your own inference server:** the assistant can use an OpenAI-compatible server already running on the same computer (for example [Lucebox](https://github.com/Luce-Org/lucebox) on AMD or NVIDIA GPUs) instead of the bundled llama-server: in Settings, enter its address, e.g. `http://127.0.0.1:8080`. For a server with several models, such as [LocalAI](https://localai.io), add the one to use: `http://127.0.0.1:8080#qwen3.5-9b`; if it needs an API key, put it before the host: `http://KEY@127.0.0.1:8080`. When it's added, the server is tested for what it can do, and features adapt to what it can't: a model that can't read images gets the text the OCR model reads from them, one without structured output is asked for JSON in the prompt, one that can't stop thinking has its reasoning left out of answers, and one without tool calls answers questions but can't run skills. Only local addresses are accepted, so documents still never leave the computer. OCR and the search index keep their bundled models.
- **Italian and English** interface.

| A skill at work | Skills | Wiki |
|---|---|---|
| ![Invoice table skill](docs/screenshots/skill-run.png) | ![Skills](docs/screenshots/skills.png) | ![Wiki](docs/screenshots/wiki.png) |

![The Desk: a Word file edited with the assistant](docs/screenshots/desk.png)

*The Desk: the assistant added the summary and rewrote the payment terms. [Watch the 2-minute walkthrough](docs/demo/desk.mp4).*

## Example: check a supplier before the contract renews

The demo documents (`uv run scripts/make_demo.py`) are what a small studio has on one supplier: a service agreement, two scanned invoices, a purchase order and meeting minutes. With them loaded and Web search connected, ask:

> Check Northwind before we renew the contract

![Supplier check, recorded in the app](docs/demo/supplier-check.gif)

*A real run on an Apple M5 Mac with Qwen3.5 9B. The 83 s wait is sped up 12×. [MP4 version](docs/demo/supplier-check.mp4).*

The **supplier-check** skill reads the wiki page, the contract, the invoices and the order, lists the deadlines, and searches the web once with the company's name only (no amounts, no people). The answer cites every line:

- **Summary:** check first, don't renew yet: the purchase order has a different VAT number than the contract.
- **Contract:** 15/01/2026 to 31/12/2026, renews automatically unless cancelled in writing by **30/11/2026**, invoices due in 60 days.
- **Money:** NW-2026-118 €4,000 due 30/11, NW-2026-131 €2,500 due 20/12, PO-7781 €1,700 open.
- **Deadlines:** delivery 10/11, cancellation and payment 30/11, all within the month.
- **Issues to check:** VAT GB 284 7391 **56** (contract) vs GB 284 7391 **65** (order), and "Northwind Components Ltd" vs "Northwind Ltd".
- **Public news:** none for this company. The web hits were about a different "North Wind", so they're left out.

This is what Local Office is for: the facts come from files that never leave the computer, and the only thing sent outside is one search for a company name. Without a connected service, the skill does the same check on the documents alone.

## Install

[Releases](https://github.com/mfranzon/local-office/releases) has an installer for each platform. The first time the app opens, it downloads the AI models chosen for your computer (5–8.5 GB, once). After that it works offline.

All platforms need 16 GB of memory (24 GB for the best assistant model).

### macOS

Download **LocalOffice.dmg**, open it and drag **Local Office** into Applications.

Requirements: Apple Silicon Mac, macOS 14+. Models run on the GPU with Metal.

> Builds signed only on the build machine (ad-hoc) show a warning on other Macs: System Settings → Privacy & Security → *Open Anyway*. To distribute without warnings, sign and notarize with an Apple Developer ID (see [Build](#build)).

### Windows (10/11, x64)

**LocalOffice-Setup.exe** installs the app for the current user (no administrator rights needed). It isn't code-signed yet, so SmartScreen shows *Windows protected your PC*: *More info* → *Run anyway*.

llama-server is llama.cpp's official Windows build with CUDA 12.4: it uses an NVIDIA GPU (driver only, no CUDA toolkit needed) and falls back to the CPU without one. The window uses WebView2, which ships with Windows 11 and current Windows 10.

For Snapdragon X Elite (Windows ARM64), an optional NPU backend is described in [Snapdragon setup and architecture](docs/snapdragon.md).

### Linux (Ubuntu 24.04)

**local-office_&lt;version&gt;_amd64.deb** installs with `sudo apt install ./local-office_*_amd64.deb`. **It runs on the CPU only:** it does not use the GPU, even when an NVIDIA card is present, so answers are noticeably slower. For GPU acceleration (CUDA), [build from source](#linux).

## How it works

```
Local Office
├─ native window (WebKit on macOS and Linux, WebView2 on Windows) ── UI (React)
├─ Python backend (FastAPI, SQLite + sqlite-vec + FTS5) on a private localhost port
└─ llama-server (bundled: Metal on macOS, CUDA or CPU on Windows and Linux)
     └─ one process per role, started on first use, stopped when idle
```

| Role | 24 GB+ | 16 GB | Memory in use (measured on an M5) |
|---|---|---|---|
| Answers, chat, images, skills | Qwen3.5 9B | Qwen3.5 4B | 7.5 GB / 4.9 GB |
| OCR of scanned pages | LightOnOCR-2 1B | LightOnOCR-2 1B | ~2.5 GB |
| OCR, fast option in Settings | [MiniCPM-OCR 1.0](https://huggingface.co/openbmb/MiniCPM-OCR-1.0) 1.3B (OpenBMB) | MiniCPM-OCR 1.0 1.3B | ~0.2 GB less than LightOnOCR-2 ([benchmark](docs/benchmarks/ocr.md)) |
| Search index | Qwen3-Embedding 0.6B | Qwen3-Embedding 0.6B | ~1.2 GB |

- **Data:** the database, files, models and logs live in `~/Library/Application Support/Local Office/` (macOS), `%LOCALAPPDATA%\Local Office\` (Windows) or `~/.local/share/local-office/` (Linux).
- **GPU memory:** on an NVIDIA GPU that can't hold all three models, OCR and the search index run on the CPU so the assistant keeps the GPU (about 80 tokens/s for the 4B model on an RTX 3060 with 6 GB).
- **OCR:** scanned pages and photos are read one whole page at a time into Markdown. LightOnOCR-2 is the default: it is the most exact, and keeps tables as tables. [MiniCPM-OCR 1.0](https://huggingface.co/openbmb/MiniCPM-OCR-1.0) (OpenBMB) is the fast option in Settings: about 1.6× faster and good on clean pages and scans, but less exact on phone photos and long codes such as IBANs, and it writes tables as plain lines. See the [OCR benchmark](docs/benchmarks/ocr.md), which `scripts/bench_ocr.py` reproduces.
- **Search:** pages are split into chunks and embedded. Vector search (sqlite-vec) and keyword search (FTS5) are combined.
- **Wiki:** the assistant extracts facts into a fixed JSON schema. Code then checks every fact against the source text (names, identifiers and dates must appear in it), resolves entities by name and VAT/tax code, and merges them.
- **Skills:** the assistant first picks a skill from names and descriptions only (18/18 correct on an English and Italian test set, 0.5–0.8 s), then follows the skill's instructions with tool calls (search, list and read documents, wiki pages, deadlines, create file). Answers cite their sources.
- **Desk:** a document is stored as Markdown, a spreadsheet as rows of cells and a presentation as a list of slides (a title, a Markdown body, speaker notes, and optionally a background colour and one image). The assistant edits numbered blocks of a document, cells of a sheet or slides of a presentation, and sees the result before its next step. Document edits are streamed into the page as they are written, and the content before the first change is kept for undo. Word, Excel and PowerPoint files are converted on the way in and out: formatting Markdown can't express (fonts, colours, images) is not kept, a workbook opens with its first sheet, and a presentation keeps the text, tables, notes, plain background colour and largest picture of each slide and downloads on a plain 16:9 template. The assistant can colour slides and place pictures that are in the library; it cannot create images.
- **Models:** files are downloaded from Hugging Face with resume. A model switch runs download → start → test → swap, and the current model stays if any step fails.

## Build

llama.cpp is pinned in `packaging/build_llama.sh` to the version the models were tested with.

### macOS

```bash
packaging/build_app.sh          # -> dist/LocalOffice.dmg (llama.cpp is built from source on the first run)
# Signed and notarized:
SIGN_IDENTITY="Developer ID Application: …" NOTARY_PROFILE=<notarytool profile> packaging/build_app.sh
```

Needs Xcode command line tools, cmake, ninja, Node 22 and [uv](https://docs.astral.sh/uv/).

### Windows

Needs uv, Node 22 and [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
packaging\build_windows.ps1    # -> dist\LocalOffice-Setup.exe; LLAMA_WIN_BACKEND=vulkan or cpu for a smaller build
```

### Linux

Tested on Ubuntu 24.04 with an NVIDIA RTX 3060 (6 GB).

```bash
# 1. Build tools, the window's GTK/WebKit, and CUDA (skip nvidia-cuda-toolkit and g++-12 without an NVIDIA GPU)
sudo apt install git cmake ninja-build build-essential python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 \
  nvidia-cuda-toolkit g++-12
curl -LsSf https://astral.sh/uv/install.sh | sh        # uv; Node 22 with npm from https://nodejs.org or nvm

# 2. Build
git clone https://github.com/mfranzon/local-office.git && cd local-office
packaging/build_llama.sh                               # llama-server with CUDA if nvcc is found, CPU otherwise
(cd frontend && npm ci && npm run build)
cd backend
uv venv --python /usr/bin/python3.12 --system-site-packages   # sees the system's GTK bindings (python3-gi)
uv sync

# 3. Run
uv run python -m app.desktop                           # the app window
uv run uvicorn app.main:app --port 8000                # or: no window, open http://localhost:8000
```

`packaging/build_deb.sh` packs the build into a `.deb` for your own machines.

## Development

```bash
cd frontend && npm ci && npm run build                           # UI, served by the backend from frontend/dist
cd backend && uv run uvicorn app.main:app --reload --port 8000    # API + UI on http://localhost:8000
cd frontend && npm run dev                                        # UI with hot reload on :5173 (proxies /api to :8000)
cd backend && uv run python -m app.desktop                        # the app window, from source
cd backend && uv run pytest                                       # tests
uv run scripts/make_demo.py                                       # English demo documents in samples/demo
```

Running from source needs a `llama-server` binary: `packaging/build_llama.sh` builds one into `build/bin`, or set `LLAMA_SERVER`. `DATA_DIR` and `MODELS_DIR` override the data and model folders, which is useful to reuse models you've already downloaded.

```
backend/app/     FastAPI app: ingest (OCR, chunking), rag, wiki, sources (folders), skills + agent + tools,
                 desk + sheet + slides (files edited in the app), models + runtime (llama-server supervisor), desktop entry point
skills/          built-in skills (SKILL.md), bundled with the app
backend/tests/   pytest suite (no models needed)
frontend/src/    React + Vite + Tailwind UI (views/, components/, i18n.tsx)
packaging/       llama.cpp build, PyInstaller spec, app signing and DMG, Linux .deb, Windows installer
scripts/         sample and demo document generators
```

## Status

Early stage, tested on an Apple M5 with 24 GB and on Ubuntu 24.04 with an NVIDIA RTX 3060. Small local models make mistakes: answers cite their sources so they can be checked, and wiki facts can be rejected or edited.

## License

[MIT](LICENSE). The AI models are downloaded from Hugging Face at first run and keep their own licenses (Qwen3.5, Qwen3-Embedding, MiniCPM-OCR and LightOnOCR-2: Apache 2.0; EmbeddingGemma: Gemma Terms of Use).
