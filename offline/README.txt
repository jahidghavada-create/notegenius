NOTEGENIUS OFFLINE EDITION - WINDOWS

This is a separate offline edition. It does not change the existing Vercel version.
It uses Flask + SQLite + PyMuPDF + ReportLab. SQLite requires no database server.
The local AI connection is Ollama at http://127.0.0.1:11434.
If Ollama is not available, notes, questions and papers use clearly labelled lightweight Python generation. PDF chat requires Ollama.

FIRST-TIME SETUP (while internet is available)
1. Install Python 3.11 or newer from python.org. Select "Add Python to PATH".
2. Extract the offline folder to a normal writable folder, e.g. C:\NoteGenius-Offline.
3. Double-click setup.bat. This downloads the Python packages once.
4. Install Ollama for Windows from the official Ollama website.
5. Open Command Prompt and run:
   ollama pull qwen2.5:1.5b
6. Test the model:
   ollama run qwen2.5:1.5b
   Type a short question, then exit.
7. Double-click start.bat. Visit http://127.0.0.1:5000.

NO-INTERNET USE
After setup, package installation and model download have completed, turn Wi-Fi off.
Run start.bat. The website, local database, PDF extraction and lightweight generation work locally.
Ollama AI features work only if Ollama is installed, its model is already downloaded, and the computer has enough RAM.

PORTING TO THE COLLEGE COMPUTER
Best reliability: run setup.bat and download the model on the college computer before the presentation, while internet is available. Then test with Wi-Fi disabled.
If college RAM is limited, skip Ollama and use lightweight mode. The application will still run.
For a fully offline transfer, copy the whole offline folder and separately transfer the Ollama model store only with Ollama stopped. Model-store paths can differ by Windows account and Ollama version; reinstalling/pulling the model on the target PC before going offline is safer.
Do not copy the .venv folder between computers; create it separately with setup.bat.

DATA
Database: data\notegenius.db
PDF files: uploads\
Generated PDFs are downloaded by the browser.
Back up the data folder and uploads folder before moving computers.

IMPORTANT LIMITATIONS
- This first offline edition supports selectable-text PDFs. Scanned PDFs need OCR, which is not included yet.
- PDF upload limit is 25 MB.
- Four-unit detection looks for headings such as Unit 1, Unit 2, Chapter 1, etc. Otherwise it divides the text into four estimated sections.
- Always verify AI-generated answers against the original study material.
- Local mode is intended for a single-computer college demonstration, not public hosting.
- Do not use Flask debug mode or expose this server to a public network.
