release: flask --app app init-db
web: gunicorn app:app --workers ${WEB_CONCURRENCY:-2} --threads 4 --timeout 60 --access-logfile -
