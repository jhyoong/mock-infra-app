FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt
COPY *.py ./
ENV PYTHONUNBUFFERED=1
CMD ["python", "launcher.py"]
