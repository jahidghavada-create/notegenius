import os
import re
import random
from datetime import datetime
from functools import wraps

import fitz
import mysql.connector
from mysql.connector import Error
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_file, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from io import BytesIO
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet

APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Vercel functions have a read-only project directory; /tmp is writable.
UPLOAD_DIR = (
    os.path.join("/tmp", "notegenius_uploads")
    if os.environ.get("VERCEL")
    else os.path.join(APP_DIR, "uploads")
)
os.makedirs(UPLOAD_DIR, exist_ok=True)
ALLOWED_EXTENSIONS = {"pdf"}

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "replace-this-secret-before-deployment")
# Vercel rejects function request bodies above roughly 4.5 MB before Flask runs.
MAX_PDF_UPLOAD_BYTES = 3 * 1024 * 1024
app.config["MAX_CONTENT_LENGTH"] = MAX_PDF_UPLOAD_BYTES
app.config["UPLOAD_FOLDER"] = UPLOAD_DIR

# TiDB Cloud Starter requires TLS. Use the Linux system CA bundle when available.
# DB_SSL_CA can optionally override this with a certificate-file path.
_SYSTEM_CA = "/etc/ssl/certs/ca-certificates.crt"
_DB_CA = os.environ.get("DB_SSL_CA") or (_SYSTEM_CA if os.path.exists(_SYSTEM_CA) else None)

DB_CONFIG = {
    "host": os.environ.get("DB_HOST", "localhost"),
    "port": int(os.environ.get("DB_PORT", "3306")),
    "user": os.environ.get("DB_USER", "root"),
    "password": os.environ.get("DB_PASSWORD", ""),
    "database": os.environ.get("DB_NAME", "notegenius"),
    "autocommit": False,
    "connection_timeout": 10,
    "ssl_disabled": False,
    "use_pure": True,
}
if _DB_CA:
    DB_CONFIG.update({
        "ssl_ca": _DB_CA,
        "ssl_verify_cert": True,
        "ssl_verify_identity": True,
    })

_SCHEMA_READY = False

def get_db():
    """Connect to MySQL and create application tables on the first connection.

    On Vercel, configure DB_HOST/DB_PORT/DB_USER/DB_PASSWORD/DB_NAME for
    an already-created MySQL database. Local startup still creates the DB
    through init_db() below.
    """
    global _SCHEMA_READY
    conn = mysql.connector.connect(**DB_CONFIG)
    if not _SCHEMA_READY:
        cur = conn.cursor()
        statements = [
            """CREATE TABLE IF NOT EXISTS users (
                id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(100) NOT NULL,
                email VARCHAR(190) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
            """CREATE TABLE IF NOT EXISTS subjects (
                id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, name VARCHAR(150) NOT NULL,
                description TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
            """CREATE TABLE IF NOT EXISTS materials (
                id INT AUTO_INCREMENT PRIMARY KEY, subject_id INT NOT NULL, title VARCHAR(255) NOT NULL,
                filename VARCHAR(255) NOT NULL, extracted_text LONGTEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE)""",
            """CREATE TABLE IF NOT EXISTS generated_items (
                id INT AUTO_INCREMENT PRIMARY KEY, subject_id INT NOT NULL, material_id INT NULL,
                item_type ENUM('notes','questions','paper') NOT NULL, unit_no TINYINT NULL, content LONGTEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE,
                FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE SET NULL)"""
        ]
        try:
            for statement in statements:
                cur.execute(statement)
            conn.commit()
            _SCHEMA_READY = True
        except Exception:
            conn.close()
            raise
        finally:
            cur.close()
    return conn

def init_db():
    """Create the database and tables if they do not already exist."""
    cfg = DB_CONFIG.copy()
    db_name = cfg.pop("database")
    conn = mysql.connector.connect(host=cfg["host"], port=cfg["port"], user=cfg["user"], password=cfg["password"])
    cur = conn.cursor()
    cur.execute(f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    cur.close()
    conn.close()

    conn = get_db()
    cur = conn.cursor()
    statements = [
        """CREATE TABLE IF NOT EXISTS users (
            id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(100) NOT NULL,
            email VARCHAR(190) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
        """CREATE TABLE IF NOT EXISTS subjects (
            id INT AUTO_INCREMENT PRIMARY KEY, user_id INT NOT NULL, name VARCHAR(150) NOT NULL,
            description TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS materials (
            id INT AUTO_INCREMENT PRIMARY KEY, subject_id INT NOT NULL, title VARCHAR(255) NOT NULL,
            filename VARCHAR(255) NOT NULL, extracted_text LONGTEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE)""",
        """CREATE TABLE IF NOT EXISTS generated_items (
            id INT AUTO_INCREMENT PRIMARY KEY, subject_id INT NOT NULL, material_id INT NULL,
            item_type ENUM('notes','questions','paper') NOT NULL, unit_no TINYINT NULL, content LONGTEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (subject_id) REFERENCES subjects(id) ON DELETE CASCADE,
            FOREIGN KEY (material_id) REFERENCES materials(id) ON DELETE SET NULL)"""
    ]
    for statement in statements:
        cur.execute(statement)
    conn.commit()
    cur.close()
    conn.close()

def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper

def owned_subject(subject_id):
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM subjects WHERE id=%s AND user_id=%s", (subject_id, session["user_id"]))
    subject = cur.fetchone()
    cur.close()
    conn.close()
    if not subject:
        abort(404)
    return subject

def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS

STOPWORDS = set("""a an the and or but if then than of to in on for from by with is are was were be been being it this that these those as at into about over under after before between through during can could should would will may might not no yes we you they he she them their our your i me my his her its also very more most such each any all some many much""".split())

def clean_text(text):
    text = text.replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()

def sentences_from(text):
    raw = re.split(r"(?<=[.!?])\s+|\n+", clean_text(text))
    return [re.sub(r"\s+", " ", s).strip(" •-\t") for s in raw if len(s.strip()) >= 35]

def keywords_from(text, limit=18):
    words = re.findall(r"\b[A-Za-z][A-Za-z0-9-]{3,}\b", text.lower())
    freq = {}
    for word in words:
        if word not in STOPWORDS and not word.isdigit():
            freq[word] = freq.get(word, 0) + 1
    return [w for w, _ in sorted(freq.items(), key=lambda x: (-x[1], x[0]))[:limit]]

def make_notes(text):
    sentences = sentences_from(text)
    if not sentences:
        return "Not enough readable text was found. Try a text-based PDF instead of a scanned image PDF."
    keys = set(keywords_from(text, 25))
    ranked = sorted(sentences, key=lambda s: sum(1 for w in re.findall(r"\w+", s.lower()) if w in keys), reverse=True)
    chosen = []
    seen = set()
    for sentence in ranked:
        norm = sentence.lower()
        if norm not in seen:
            chosen.append(sentence)
            seen.add(norm)
        if len(chosen) >= min(15, max(6, len(sentences)//4)):
            break
    return "SMART SHORT NOTES\n\n" + "\n\n".join("• " + s for s in chosen)

def make_questions(text):
    sentences = sentences_from(text)
    keys = keywords_from(text, 30)
    result = []
    # Questions are generated from extracted sentence structure and keyword patterns.
    for i, sentence in enumerate(sentences[:30]):
        key = next((k for k in keys if k.lower() in sentence.lower()), None)
        if not key:
            continue
        short = sentence.rstrip(".!?")
        result.append(f"2 MARKS\nQ{i+1}. Define or explain {key}.\nAnswer: {short}.")
        result.append(f"3 MARKS\nQ{i+1}. Write a short note on {key}.\nAnswer: {short}.")
        result.append(f"5 MARKS\nQ{i+1}. Explain {key} in detail with its important points.\nAnswer: {short}. Add the related explanation and examples from your study material.")
        if len(result) >= 18:
            break
    if not result:
        return "No suitable question could be generated. Upload a PDF with selectable text and clear explanations."
    return "PRACTICE QUESTIONS AND ANSWERS\n\n" + "\n\n".join(result)

def split_units(text):
    # Detect common unit/chapter headings. If no headings exist, split text into four roughly equal sections.
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    buckets = {1: [], 2: [], 3: [], 4: []}
    current = 1
    found = False
    for line in lines:
        match = re.search(r"\b(?:unit|chapter)\s*[-:]?\s*([1-4])\b", line, re.I)
        if match:
            current = int(match.group(1))
            found = True
        buckets[current].append(line)
    if found and sum(bool(v) for v in buckets.values()) >= 2:
        return {k: "\n".join(v) for k, v in buckets.items()}
    # Even split fallback: clearly label as estimated units.
    chunks = [x for x in re.split(r"(?<=[.!?])\s+|\n+", clean_text(text)) if x.strip()]
    size = max(1, (len(chunks) + 3)//4)
    return {i+1: "\n".join(chunks[i*size:(i+1)*size]) for i in range(4)}

def make_paper(text, subject_name):
    units = split_units(text)
    lines = [f"NOTEGENIUS PRACTICE EXAMINATION", f"Subject: {subject_name}", "Generated from uploaded study material", ""]
    for unit_no in range(1, 5):
        unit_text = units.get(unit_no, "")
        qs = sentences_from(unit_text)
        keys = keywords_from(unit_text, 10)
        lines.append(f"UNIT {unit_no}")
        for marks, count in [(2, 2), (3, 2), (5, 2)]:
            lines.append(f"\nAttempt the following ({marks} marks each):")
            for n in range(count):
                sentence = qs[n % len(qs)] if qs else "Review the important concepts from this unit."
                key = keys[n % len(keys)] if keys else "the main concept"
                if marks == 2:
                    question = f"Define {key}."
                    answer = sentence
                elif marks == 3:
                    question = f"Write a short note on {key}."
                    answer = sentence
                else:
                    question = f"Explain {key} in detail with suitable points."
                    answer = sentence + " Expand the answer using the supporting details and examples from this unit."
                lines.append(f"{n+1}. {question}\n   Answer: {answer}")
        lines.append("")
    return "\n".join(lines)

def save_item(subject_id, material_id, item_type, content):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO generated_items (subject_id, material_id, item_type, content) VALUES (%s,%s,%s,%s)",
                (subject_id, material_id, item_type, content))
    conn.commit()
    cur.close()
    conn.close()

def pdf_bytes(title, content):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=45, leftMargin=45, topMargin=45, bottomMargin=45)
    styles = getSampleStyleSheet()
    story = [Paragraph(title.replace("&", "&amp;"), styles["Title"]), Spacer(1, 14)]
    for paragraph in content.splitlines():
        safe = (paragraph.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") or " ")
        story.append(Paragraph(safe, styles["BodyText"]))
        story.append(Spacer(1, 6))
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
            flash("Enter your name, a valid email and a password of at least 6 characters.", "error")
            return render_template("register.html")
        try:
            conn = get_db()
            cur = conn.cursor()
            cur.execute("INSERT INTO users (name,email,password_hash) VALUES (%s,%s,%s)",
                        (name, email, generate_password_hash(password)))
            conn.commit()
            cur.close()
            conn.close()
            flash("Account created. Please log in.", "success")
            return redirect(url_for("login"))
        except Error as e:
            flash("Could not create account. This email may already be registered or MySQL is not configured.", "error")
    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        conn = None
        cur = None
        try:
            conn = get_db()
            cur = conn.cursor(dictionary=True)
            cur.execute("SELECT * FROM users WHERE email=%s", (email,))
            user = cur.fetchone()
        except Error:
            app.logger.exception("Database error while processing login")
            flash("Login is temporarily unavailable because the database connection failed. Please check the database settings and try again.", "error")
            return render_template("login.html"), 503
        finally:
            if cur is not None:
                cur.close()
            if conn is not None and conn.is_connected():
                conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            return redirect(url_for("dashboard"))
        flash("Incorrect email or password.", "error")
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT s.*, COUNT(DISTINCT m.id) AS material_count
                   FROM subjects s LEFT JOIN materials m ON m.subject_id=s.id
                   WHERE s.user_id=%s GROUP BY s.id ORDER BY s.created_at DESC""", (session["user_id"],))
    subjects = cur.fetchall()
    cur.execute("""SELECT COUNT(*) AS total FROM generated_items gi
                   JOIN subjects s ON s.id=gi.subject_id WHERE s.user_id=%s""", (session["user_id"],))
    generated = cur.fetchone()["total"]
    cur.close()
    conn.close()
    return render_template("dashboard.html", subjects=subjects, generated=generated)

@app.route("/subjects/add", methods=["POST"])
@login_required
def add_subject():
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()
    if name:
        conn = get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO subjects (user_id,name,description) VALUES (%s,%s,%s)",
                    (session["user_id"], name, description))
        conn.commit()
        cur.close()
        conn.close()
        flash("Subject added successfully.", "success")
    return redirect(url_for("dashboard"))

@app.route("/subject/<int:subject_id>")
@login_required
def subject_detail(subject_id):
    subject = owned_subject(subject_id)
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("SELECT * FROM materials WHERE subject_id=%s ORDER BY created_at DESC", (subject_id,))
    materials = cur.fetchall()
    cur.execute("SELECT * FROM generated_items WHERE subject_id=%s ORDER BY created_at DESC LIMIT 10", (subject_id,))
    items = cur.fetchall()
    cur.close()
    conn.close()
    return render_template("subject.html", subject=subject, materials=materials, items=items)

@app.route("/subject/<int:subject_id>/upload", methods=["POST"])
@login_required
def upload_pdf(subject_id):
    owned_subject(subject_id)
    file = request.files.get("pdf")
    if not file or not file.filename or not allowed_file(file.filename):
        flash("Please choose a PDF file.", "error")
        return redirect(url_for("subject_detail", subject_id=subject_id))
    filename = secure_filename(file.filename)
    unique_name = f"{session['user_id']}_{datetime.now().strftime('%Y%m%d%H%M%S%f')}_{filename}"
    path = os.path.join(UPLOAD_DIR, unique_name)
    file.save(path)
    try:
        doc = fitz.open(path)
        extracted = "\n".join(page.get_text("text") for page in doc)
        doc.close()
        extracted = clean_text(extracted)
        if len(extracted) < 40:
            os.remove(path)
            flash("Very little text was found. This may be a scanned PDF; use a selectable-text PDF.", "error")
            return redirect(url_for("subject_detail", subject_id=subject_id))
        conn = get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO materials (subject_id,title,filename,extracted_text) VALUES (%s,%s,%s,%s)",
                    (subject_id, filename, unique_name, extracted))
        conn.commit()
        cur.close()
        conn.close()
        flash("PDF uploaded and text extracted successfully.", "success")
    except Exception as e:
        if os.path.exists(path):
            os.remove(path)
        flash(f"Could not read this PDF: {e}", "error")
    return redirect(url_for("subject_detail", subject_id=subject_id))

@app.route("/material/<int:material_id>/generate/<kind>", methods=["POST"])
@login_required
def generate(material_id, kind):
    if kind not in ("notes", "questions", "paper"):
        abort(404)
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT m.*, s.id AS subject_id, s.name AS subject_name, s.user_id
                   FROM materials m JOIN subjects s ON s.id=m.subject_id
                   WHERE m.id=%s AND s.user_id=%s""", (material_id, session["user_id"]))
    material = cur.fetchone()
    cur.close()
    conn.close()
    if not material:
        abort(404)
    if kind == "notes":
        content = make_notes(material["extracted_text"])
        title = "Smart Short Notes"
    elif kind == "questions":
        content = make_questions(material["extracted_text"])
        title = "Practice Questions and Answers"
    else:
        content = make_paper(material["extracted_text"], material["subject_name"])
        title = "Generated Practice Exam Paper"
    save_item(material["subject_id"], material_id, kind, content)
    return redirect(url_for("download_generated", material_id=material_id, kind=kind))

@app.route("/material/<int:material_id>/download/<kind>")
@login_required
def download_generated(material_id, kind):
    if kind not in ("notes", "questions", "paper"):
        abort(404)
    conn = get_db()
    cur = conn.cursor(dictionary=True)
    cur.execute("""SELECT gi.content, s.name AS subject_name, s.user_id
                   FROM generated_items gi JOIN subjects s ON s.id=gi.subject_id
                   WHERE gi.material_id=%s AND gi.item_type=%s AND s.user_id=%s
                   ORDER BY gi.created_at DESC LIMIT 1""", (material_id, kind, session["user_id"]))
    row = cur.fetchone()
    cur.close()
    conn.close()
    if not row:
        flash("Generate this document first.", "error")
        return redirect(url_for("dashboard"))
    labels = {"notes": "Smart Notes", "questions": "Practice Questions", "paper": "Practice Exam Paper"}
    buffer = pdf_bytes(f"NoteGenius - {labels[kind]}", row["content"])
    return send_file(buffer, as_attachment=True, download_name=f"{secure_filename(row['subject_name'])}_{kind}.pdf", mimetype="application/pdf")

@app.errorhandler(Error)
def database_error(e):
    app.logger.exception("Database operation failed")
    return (
        "NoteGenius could not reach its database. Check DB_HOST, DB_PORT, DB_USER, "
        "DB_PASSWORD, DB_NAME, TiDB network access, and TLS settings in Vercel.",
        503,
    )

@app.errorhandler(413)
def too_large(e):
    flash("PDF is too large for the online version. Please upload a PDF smaller than 3 MB.", "error")
    return redirect(request.referrer or url_for("dashboard"))

if __name__ == "__main__":
    try:
        init_db()
        print("MySQL database and tables are ready.")
    except Error as e:
        print("\\nMYSQL CONNECTION ERROR:", e)
        print("Check that MySQL is running and DB_HOST / DB_USER / DB_PASSWORD are correct.\\n")
    app.run(host="127.0.0.1", port=5000, debug=True)
