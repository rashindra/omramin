FROM python:3.12-slim
RUN pip install --no-cache-dir "garmin-connect-personal-api-python==1.1.0"
COPY garmin_export.py /app/garmin_export.py
# Never run as root; the scheduled task passes your own uid:gid with --user.
USER 65534:65534
ENTRYPOINT ["python", "/app/garmin_export.py"]
