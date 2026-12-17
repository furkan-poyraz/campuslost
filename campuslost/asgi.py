"""ASGI entry point for the Flask API."""

from asgiref.wsgi import WsgiToAsgi

from campuslost.wsgi import application as wsgi_application

application = WsgiToAsgi(wsgi_application)
