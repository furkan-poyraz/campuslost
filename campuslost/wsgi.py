"""WSGI entry point for the Flask API."""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "campuslost.settings")

from campuslost.flask_app import application
