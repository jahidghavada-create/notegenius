import os
import re
import sqlite3
from io import BytesIO
from datetime import datetime
from functools import wraps

import fitz
import requests
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "notegenius.db")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")
MAX_UPLOAD = 25 * 1024 * 1024

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "local-demo-change-this-key")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db():
    with db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
          id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
          email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
          created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS subjects (
          id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
          name TEXT NOT NULL, description TEXT DEFAULT '',
          created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS materials (
          id INTEGER PRIMARY KEY AUTOINCREMENT, subject_id INTEGER NOT NULL,
          title TEXT NOT NULL, filename TEXT NOT NULL, extracted_text TEXT NOT NULL,
          created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS generated_items (
          id INTEGER PRIMARY KEY AUTOINCREMENT, subject_id INTEGER NOT NULL,
          material_id INTEGER, item_type TEXT NOT NULL, content TEXT NOT NULL,
          created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          FOREIGN KEY(subject_id) REFERENCES subjects(id) ON DELETE CASCADE,
          FOREIGN KEY(material_id) REFERENCES materials(id) ON DELETE SET NULL
        );
        """)

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped

def owned_subject(subject_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM subjects WHERE id=? AND user_id=?",
                           (subject_id, session["user_id"])).fetchone()
    if row is None:
        abort(404)
    return row

def clean_text(value):
    value = value.replace("\x00", " ")
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()

STOP = set("a an the and or but if then than of to in on for from by with is are was were be been being it this that these those as at into about over under after before between through during can could should would will may might not no we you they he she them their our your i me my his her its also very more most such each any all some many much".split())

def sentences(text):
    return [re.sub(r"\s+", " ", x).strip(" •-\t") for x in
            re.split(r"(?<=[.!?])\s+|\n+", clean_text(text)) if len(x.strip()) >= 30]

def keywords(text, limit=20):
    words = re.findall(r"\b[A-Za-z][A-Za-z0-9-]{3,}\b", text.lower())
    counts = {}
    for word in words:
        if word not in STOP:
            counts[word] = counts.get(word, 0) + 1
    return [w for w, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:limit]]

def fallback_notes(text):
    parts = sentences(text)
    if not parts:
        return "No readable text was extracted. Try a text-based PDF."
    keys = set(keywords(text, 25))
    ranked = sorted(parts, key=lambda s: sum(w in keys for w in re.findall(r"\w+", s.lower())), reverse=True)
    selected, seen = [], set()
    for part in ranked:
        key = part.lower()
        if key not in seen:
            selected.append(part)
            seen.add(key)
        if len(selected) >= min(18, max(7, len(parts) // 3)):
            break
    return "STUDY NOTES (LIGHTWEIGHT MODE)\n\n" + "\n\n".join("• " + s for s in selected)

def call_ollama(prompt, system=None):
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": (("System instructions: " + system + "\n\n") if system else "") + prompt,
        "stream": False,
        "options": {"temperature": 0.15, "num_ctx": 4096, "num_predict": 1200}
    }
    try:
        response = requests.post(OLLAMA_URL, json=payload, timeout=(3, 240))
        response.raise_for_status()
        answer = response.json().get("response", "").strip()
        return answer or None
    except (requests.RequestException, ValueError):
        return None

def split_source_chunks(source, max_chars=4800, overlap=350):
    """Split the complete extracted PDF text into overlapping, readable sections."""
    source = clean_text(source)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", source) if p.strip()]
    chunks, current = [], ""
    for paragraph in paragraphs:
        while len(paragraph) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(paragraph[:max_chars])
            paragraph = paragraph[max_chars - overlap:]
        candidate = (current + "\n\n" + paragraph).strip() if current else paragraph
        if len(candidate) > max_chars and current:
            chunks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or [source[:max_chars]]


def consolidate_with_ollama(parts, task):
    """Merge intermediate outputs in small batches to stay within the model context."""
    while len(parts) > 1:
        merged = []
        for start in range(0, len(parts), 3):
            batch = parts[start:start + 3]
            prompt = f"""Combine these source-grounded study material drafts for this task: {task}

Rules:
- Keep important definitions, steps, formulas, examples and distinctions.
- Remove repeated points without deleting unique information.
- Correct grammar, but do not add facts that are not in the drafts.
- If drafts conflict or information is unclear, explicitly flag it.
- Use clear headings and student-friendly language.

DRAFTS:
{chr(10).join(batch)}
"""
            answer = call_ollama(prompt, "You are a careful academic editor. Never invent textbook facts.")
            if not answer:
                return None
            merged.append(answer)
        parts = merged
    return parts[0] if parts else None


def ai_or_fallback(task, source, fallback, extra=""):
    # Process every part of the PDF instead of silently ignoring everything after
    # the first 14,000 characters. Overlap helps preserve definitions split at boundaries.
    chunks = split_source_chunks(source)
    drafts = []
    system = ("You are NoteGenius, a careful college study assistant. "
              "Use only the supplied PDF excerpt. Never guess or invent facts. "
              "If the excerpt lacks the answer, say that the PDF excerpt does not provide it.")
    for number, chunk in enumerate(chunks, 1):
        prompt = f"""TASK: {task}
{extra}

This is PDF section {number} of {len(chunks)}. Work only with this section.
Produce useful, specific study content. Preserve technical terms and formulas exactly.
For 5-mark answers, provide a short introduction, explained points, and an example ONLY
when the PDF gives enough information for one. Do not pad answers with unrelated facts.
Do not claim this section represents a whole unit unless the PDF labels it as one.

PDF EXCERPT:
{chunk}
"""
        answer = call_ollama(prompt, system)
        if answer:
            drafts.append(answer)
    if not drafts:
        return fallback, "lightweight"
    final = consolidate_with_ollama(drafts, task)
    if not final:
        # Still AI-generated; retain the section outputs rather than switching to
        # keyword-based answers and presenting those as AI work.
        final = "\n\n".join(drafts)
    return final, "ollama"

def split_units(text):
    buckets = {i: [] for i in range(1, 5)}
    current, found = 1, False
    for line in text.splitlines():
        match = re.search(r"\b(?:unit|chapter)\s*[-:]?\s*([1-4])\b", line, re.I)
        if match:
            current, found = int(match.group(1)), True
        buckets[current].append(line)
    if found and sum(bool(v) for v in buckets.values()) >= 2:
        return {k: "\n".join(v) for k, v in buckets.items()}
    parts = sentences(text)
    step = max(1, (len(parts) + 3) // 4)
    return {i + 1: "\n".join(parts[i * step:(i + 1) * step]) for i in range(4)}

def fallback_questions(text):
    result = ["PRACTICE QUESTIONS AND ANSWERS (LIGHTWEIGHT MODE)"]
    for i, sentence in enumerate(sentences(text)[:12], 1):
        key = next((k for k in keywords(sentence, 8)), "the main concept")
        result.extend([f"\n{i}. 2 MARKS: Define {key}.", f"Answer: {sentence}",
                       f"\n{i}. 3 MARKS: Write a short note on {key}.", f"Answer: {sentence}",
                       f"\n{i}. 5 MARKS: Explain {key} with important points and an example.",
                       f"Answer: {sentence}\nFor a complete answer, add the related explanation and examples from your textbook."])
    return "\n".join(result)

def fallback_paper(text, subject):
    units = split_units(text)
    lines = ["NOTEGENIUS PRACTICE EXAMINATION", f"Subject: {subject}",
             "Generated from the uploaded study material."]
    for number in range(1, 5):
        source = units[number]
        parts = sentences(source)
        keys = keywords(source, 12)
        lines.append(f"\nUNIT {number}")
        if not parts:
            lines.append("Not enough source text was detected for this unit.")
            continue
        for marks, count in ((2, 2), (3, 2), (5, 2)):
            lines.append(f"\nAttempt the following ({marks} marks each):")
            for n in range(count):
                concept = keys[n % len(keys)] if keys else "main concept"
                fact = parts[n % len(parts)]
                if marks == 2:
                    question = f"Define {concept}."
                elif marks == 3:
                    question = f"Write a short note on {concept}."
                else:
                    question = f"Explain {concept} in detail with suitable points and an example."
                lines.append(f"{n+1}. {question}\nAnswer: {fact}")
    return "\n".join(lines)

def save_generated(subject_id, material_id, kind, content):
    with db() as conn:
        conn.execute("INSERT INTO generated_items(subject_id,material_id,item_type,content) VALUES(?,?,?,?)",
                     (subject_id, material_id, kind, content))

def pdf_buffer(title, content):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=42, leftMargin=42, topMargin=42, bottomMargin=42)
    styles = getSampleStyleSheet()
    story = [Paragraph(title.replace("&", "&amp;"), styles["Title"]), Spacer(1, 12)]
    for line in content.splitlines():
        safe = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") or " "
        story.extend([Paragraph(safe, styles["BodyText"]), Spacer(1, 5)])
    doc.build(story)
    buffer.seek(0)
    return buffer

@app.route("/")
def index():
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if not name or not email or len(password) < 6:
            flash("Enter your name, email and a password of at least 6 characters.", "error")
        else:
            try:
                with db() as conn:
                    conn.execute("INSERT INTO users(name,email,password_hash) VALUES(?,?,?)",
                                 (name, email, generate_password_hash(password)))
                flash("Account created. Please sign in.", "success")
                return redirect(url_for("login"))
            except sqlite3.IntegrityError:
                flash("This email is already registered.", "error")
    return render_template("offline_auth.html", mode="register")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        with db() as conn:
            user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], request.form.get("password", "")):
            session.clear()
            session["user_id"], session["user_name"] = user["id"], user["name"]
            return redirect(url_for("dashboard"))
        flash("Incorrect email or password.", "error")
    return render_template("offline_auth.html", mode="login")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    with db() as conn:
        subjects = conn.execute("""SELECT s.*, COUNT(m.id) AS material_count
            FROM subjects s LEFT JOIN materials m ON m.subject_id=s.id
            WHERE s.user_id=? GROUP BY s.id ORDER BY s.created_at DESC""",
            (session["user_id"],)).fetchall()
        generated = conn.execute("""SELECT COUNT(*) FROM generated_items g
            JOIN subjects s ON s.id=g.subject_id WHERE s.user_id=?""",
            (session["user_id"],)).fetchone()[0]
    return render_template("offline_dashboard.html", subjects=subjects, generated=generated, model=OLLAMA_MODEL)

@app.route("/subjects/add", methods=["POST"])
@login_required
def add_subject():
    name = request.form.get("name", "").strip()
    if name:
        with db() as conn:
            conn.execute("INSERT INTO subjects(user_id,name,description) VALUES(?,?,?)",
                         (session["user_id"], name, request.form.get("description", "").strip()))
        flash("Subject added.", "success")
    return redirect(url_for("dashboard"))

@app.route("/subject/<int:subject_id>")
@login_required
def subject_detail(subject_id):
    subject = owned_subject(subject_id)
    with db() as conn:
        materials = conn.execute("SELECT * FROM materials WHERE subject_id=? ORDER BY created_at DESC",
                                 (subject_id,)).fetchall()
        items = conn.execute("SELECT * FROM generated_items WHERE subject_id=? ORDER BY created_at DESC LIMIT 12",
                             (subject_id,)).fetchall()
    return render_template("offline_subject.html", subject=subject, materials=materials, items=items)

@app.route("/subject/<int:subject_id>/upload", methods=["POST"])
@login_required
def upload_pdf(subject_id):
    owned_subject(subject_id)
    file = request.files.get("pdf")
    if not file or not file.filename or not file.filename.lower().endswith(".pdf"):
        flash("Choose a PDF file.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id))
    filename = secure_filename(file.filename)
    unique = datetime.now().strftime("%Y%m%d%H%M%S%f") + "_" + filename
    path = os.path.join(UPLOAD_DIR, unique)
    file.save(path)
    try:
        with fitz.open(path) as document:
            extracted = clean_text("\n".join(page.get_text("text") for page in document))
        if len(extracted) < 40:
            os.remove(path)
            flash("Very little text found. This may be a scanned PDF; OCR is not included yet.", "error")
        else:
            with db() as conn:
                conn.execute("INSERT INTO materials(subject_id,title,filename,extracted_text) VALUES(?,?,?,?)",
                             (subject_id, filename, unique, extracted))
            flash("PDF uploaded and text extracted.", "success")
    except Exception as exc:
        if os.path.exists(path):
            os.remove(path)
        flash(f"Could not process PDF: {exc}", "error")
    return redirect(url_for("subject_detail", subject_id=subject_id))

def get_material(material_id):
    with db() as conn:
        row = conn.execute("""SELECT m.*,s.id AS subject_id,s.name AS subject_name
          FROM materials m JOIN subjects s ON s.id=m.subject_id
          WHERE m.id=? AND s.user_id=?""", (material_id, session["user_id"])).fetchone()
    if row is None:
        abort(404)
    return row

@app.route("/material/<int:material_id>/generate/<kind>", methods=["POST"])
@login_required
def generate(material_id, kind):
    if kind not in ("notes", "questions", "paper"):
        abort(404)
    material = get_material(material_id)
    source = material["extracted_text"]
    if kind == "notes":
        fallback, title, task = fallback_notes(source), "Smart Notes", "Create comprehensive study notes with headings, definitions, key points and examples."
    elif kind == "questions":
        fallback, title, task = fallback_questions(source), "Practice Questions", "Create 2-mark, 3-mark and detailed 5-mark questions with accurate answers."
    else:
        fallback, title, task = fallback_paper(source, material["subject_name"]), "Practice Exam Paper", "Create a four-unit practice exam paper. For each unit include two 2-mark, two 3-mark and two 5-mark questions with answers. Make 5-mark answers detailed."
    content, mode = ai_or_fallback(task, source, fallback)
    content = f"AI ENGINE: {mode.upper()} | MODEL: {OLLAMA_MODEL if mode == 'ollama' else 'Python lightweight'}\n\n" + content
    save_generated(material["subject_id"], material_id, kind, content)
    return redirect(url_for("download_generated", material_id=material_id, kind=kind))

@app.route("/material/<int:material_id>/download/<kind>")
@login_required
def download_generated(material_id, kind):
    material = get_material(material_id)
    with db() as conn:
        row = conn.execute("""SELECT content FROM generated_items WHERE material_id=? AND item_type=?
          ORDER BY created_at DESC LIMIT 1""", (material_id, kind)).fetchone()
    if not row:
        flash("Generate this document first.", "error")
        return redirect(url_for("subject_detail", subject_id=material["subject_id"]))
    labels = {"notes": "Smart Notes", "questions": "Practice Questions", "paper": "Practice Exam Paper"}
    buffer = pdf_buffer("NoteGenius - " + labels.get(kind, "Study Material"), row["content"])
    return send_file(buffer, as_attachment=True, download_name=f"{secure_filename(material['subject_name'])}_{kind}.pdf", mimetype="application/pdf")

@app.route("/material/<int:material_id>/ask", methods=["POST"])
@login_required
def ask_pdf(material_id):
    material = get_material(material_id)
    question = request.form.get("question", "").strip()
    if not question:
        flash("Enter a question first.", "error")
        return redirect(url_for("subject_detail", subject_id=material["subject_id"]))
    # Retrieve the most relevant excerpts from the entire PDF instead of using
    # only its first 14,000 characters.
    source_chunks = split_source_chunks(material["extracted_text"])
    question_terms = set(re.findall(r"[a-zA-Z0-9]{3,}", question.lower())) - STOP
    ranked_chunks = sorted(
        source_chunks,
        key=lambda chunk: sum(1 for term in question_terms if term in chunk.lower()),
        reverse=True
    )
    relevant = ranked_chunks[:4]
    prompt = f"""Answer the student's question using ONLY the PDF excerpts below.
If the excerpts do not contain enough information, clearly say that the uploaded PDF
does not provide enough information. Do not use outside knowledge or guess.
Give a direct answer first, then explain it in simple student-friendly points.
Student question: {question}

PDF EXCERPTS:
{chr(10).join(relevant)}"""
    answer = call_ollama(prompt, "You are a PDF-grounded college tutor. Accuracy is more important than completeness. Never invent an answer.")
    if not answer:
        answer = "The local AI model is unavailable. Start Ollama and make sure the configured model is installed. Lightweight mode can generate notes and practice questions, but PDF chat requires the language model."
    save_generated(material["subject_id"], material_id, "chat", f"QUESTION: {question}\n\nANSWER:\n{answer}")
    flash("Answer generated and saved in recent activity.", "success")
    return redirect(url_for("subject_detail", subject_id=material["subject_id"]))

@app.route("/status")
@login_required
def status():
    try:
        response = requests.get("http://127.0.0.1:11434/api/tags", timeout=2)
        names = [m.get("name") for m in response.json().get("models", [])]
        available = OLLAMA_MODEL in names
    except requests.RequestException:
        available = False
    return {"model": OLLAMA_MODEL, "ollama_model_available": available,
            "mode": "ollama" if available else "lightweight"}

@app.errorhandler(413)
def too_large(_error):
    flash("This PDF exceeds the 25 MB local upload limit.", "error")
    return redirect(request.referrer or url_for("dashboard"))

if __name__ == "__main__":
    init_db()
    print("NoteGenius Offline database ready.")
    print("Open http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)
