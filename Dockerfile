FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml ./
COPY itc itc
COPY eval eval
RUN pip install --no-cache-dir -e .
COPY web web
COPY demo demo
RUN useradd -m app && mkdir -p var && chown app var
USER app
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/api/health')"
CMD ["python", "-m", "itc"]
