"""WSGI entry point for hosts that ask for one (PythonAnywhere, Passenger, gunicorn):  gunicorn wsgi:application"""
from server import create_app

application = create_app()
