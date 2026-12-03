FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY pyproject.toml ./
RUN --mount=type=cache,target=/root/.cache/pip python - <<'PY'
import subprocess
import sys
import tomllib

with open("pyproject.toml", "rb") as file:
    project = tomllib.load(file)["project"]
dependencies = project["dependencies"].copy()
for group in ("server", "research", "dev"):
    dependencies.extend(project["optional-dependencies"][group])
subprocess.run([sys.executable, "-m", "pip", "install", "setuptools>=69", "wheel", *dependencies], check=True)
PY
COPY backend backend
RUN pip install --no-build-isolation --no-deps .
COPY alembic.ini ./
COPY config config
COPY scripts scripts
COPY tests tests
COPY evals evals
COPY examples examples
CMD ["uvicorn", "runreview.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
