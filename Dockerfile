FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m -u 10001 app
COPY account.py worker.py notify.py dashboard.py dashboard.html discovery.py monitor.py modes.py allowance.py payment.py capacity.py ./
USER app
ENV OCI_DATA_DIR=/data DASHBOARD_BIND=0.0.0.0
EXPOSE 8080
CMD ["python","-u","dashboard.py"]
