FROM python:3.12-slim

# Install system dependencies (ffmpeg is useful for yt-dlp)
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*

# Install uv for professional dependency management
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Create a non-root user for security (required by HF Spaces)
RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/.local/bin:$PATH

WORKDIR $HOME/app

# Synchronize dependencies using pyproject.toml (No pip used)
COPY --chown=user pyproject.toml .
# No requirements.txt needed anymore
RUN uv sync --no-install-project --no-dev

# Copy the server code
COPY --chown=user . .

# HF Spaces uses port 7860
EXPOSE 7860

# Run the application via 'uv run' to ensure the locked environment is used
CMD ["uv", "run", "uvicorn", "server:app", "--app-dir", "src/engine", "--host", "0.0.0.0", "--port", "7860"]
