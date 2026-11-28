"""WSGI entry point: `gunicorn app:app` (or `flask --app app run` for local development)."""
import os

from clearyx import create_app

app = create_app()

if __name__ == '__main__':
    app.run(debug=os.environ.get('FLASK_DEBUG', 'false').lower() in ('true', '1', 'yes'))
