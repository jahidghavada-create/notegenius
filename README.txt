NOTEGENIUS - LOCAL SETUP (WINDOWS)

IMPORTANT
This version does NOT use a real AI model or an AI API. It uses Python text-processing algorithms:
- extracts text from selectable-text PDFs
- ranks sentences using keyword frequency
- creates template-based 2/3/5-mark questions and draft answers
- creates a four-unit practice paper
The generated content is a study aid, not guaranteed to be factually complete. Review it against your textbook.
Scanned/image-only PDFs are not supported by this starter version (OCR is not included).

1. INSTALL SOFTWARE
- Install Python 3.10 or newer. During installation, tick "Add Python to PATH".
- Install MySQL Server (or XAMPP and start MySQL).
- Remember your MySQL username and password. For XAMPP default is often user root with a blank password.

2. EXTRACT PROJECT
- Extract NoteGenius.zip to a simple path, e.g. C:\NoteGenius
- Open Command Prompt in that folder.

3. CREATE VIRTUAL ENVIRONMENT (recommended)
    py -m venv venv
    venv\Scripts\activate

4. INSTALL PYTHON PACKAGES
    py -m pip install -r requirements.txt

5. CONFIGURE MYSQL
- Start MySQL in MySQL Workbench or XAMPP.
- Open app.py and check DB_CONFIG near the top.
- If your MySQL root password is not blank, set DB_PASSWORD in Windows CMD before running:
    set DB_PASSWORD=your_mysql_password
- Optional:
    set DB_HOST=localhost
    set DB_PORT=3306
    set DB_USER=root
    set DB_NAME=notegenius
The app creates the notegenius database and tables automatically on first run.
You can also run schema.sql in phpMyAdmin / MySQL Workbench manually.

6. START THE WEBSITE
    py app.py

You should see:
    MySQL database and tables are ready.
    Running on http://127.0.0.1:5000

7. OPEN IN BROWSER
    http://127.0.0.1:5000
Create an account, sign in, add a subject, upload a selectable-text PDF, then click:
- Smart notes
- Questions + answers
- Generate paper

Each action downloads a PDF.

TROUBLESHOOTING
- "No module named flask": activate venv and run py -m pip install -r requirements.txt
- MySQL connection error: start MySQL; check port/user/password in app.py or environment variables.
- Access denied for user root: set the correct DB_PASSWORD.
- Port 3306 already in use: another MySQL service may be running; check XAMPP/MySQL service configuration.
- Very little text found: PDF may be scanned. Use a PDF where you can select and copy text.
- Browser page not loading: keep the Command Prompt window open while py app.py runs; visit http://127.0.0.1:5000.

SECURITY / DEMO NOTES
- This is designed for local college demonstration, not public internet deployment.
- Change SECRET_KEY before any deployment.
- Keep uploads private and do not upload sensitive documents.
- Debug mode is enabled for local development only. Turn it off before any public deployment.
