"""Vercel serverless entry point for the NoteGenius Flask application."""
import os
import sys

# Make the repository root importable when Vercel executes this function.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app

# Vercel invokes this WSGI application for incoming requests.
